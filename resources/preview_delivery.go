// SPDX-License-Identifier: MIT
package main

import (
	"crypto/rand"
	"encoding/hex"
	"io"
	"net/http"
	"time"
)

// The request is the sole cancellation authority. The first window is written
// immediately. The remaining deadlines are absolute, so a slow write consumes
// the budget instead of adding a sleep after backpressure.
func (w *previewWriter) waitTail() error {
	if !w.paced || w.sent < w.tail || w.sent < w.gate {
		return nil
	}
	phase := (w.sent - w.tail) / (64 << 10)
	if phase >= 3 {
		return nil
	}
	w.gate = w.tail + (phase+1)*(64<<10)
	at := w.began.Add(time.Duration(phase+1) * 100 * time.Millisecond)
	left := time.Until(at)
	if left <= 0 {
		return nil
	}
	t := time.NewTimer(left)
	defer t.Stop()
	start := time.Now()
	defer func() { w.waited += time.Since(start) }()
	select {
	case <-w.ctx.Done():
		return w.ctx.Err()
	case <-t.C:
		return w.ctx.Err()
	}
}

func (w *previewWriter) Write(b []byte) (int, error) {
	total := 0
	for len(b) > 0 {
		if err := w.ctx.Err(); err != nil {
			w.stopped = true
			return total, err
		}
		if err := w.waitTail(); err != nil {
			w.stopped = true
			return total, err
		}
		part := b
		if w.tail > 0 {
			part = b[:min(len(b), 16<<10)]
		}
		n, err := w.ResponseWriter.Write(part)
		total += n
		w.sent += int64(n)
		if err == nil && n < len(part) {
			err = io.ErrShortWrite
		}
		if err != nil {
			w.stopped = true
			return total, err
		}
		if w.sent == int64(n) {
			w.firstUS = time.Since(w.began).Microseconds()
		}
		b = b[n:]
		// Flush both the configured burst and the end of the immediate window.
		first := w.burst > 0 && !w.flushed && w.sent >= w.burst
		ready := w.tail > 0 && w.sent >= w.tail && w.sent-int64(n) < w.tail
		// Keep batches in the same 206 even when pacing is disabled.
		batch := w.tail > 0 && w.sent > w.tail && (w.sent-w.tail)%(64<<10) == 0 && w.sent < w.expected
		if (first || ready || batch) && w.ctx.Err() == nil {
			err := http.NewResponseController(w.ResponseWriter).Flush()
			if err == nil && first {
				w.flushed = true
				w.pool.elapsed("first_flush", w.began)
			} else if err != nil && err != http.ErrNotSupported {
				w.stopped = true
				return total, err
			}
		}
	}
	return total, nil
}

// No identity, address, URL, authorization data, request body or upstream
// identifiers. Exposed only through the administrator and loopback diagnostics.
type playReceipt struct {
	ID      string `json:"id"`
	At      int64  `json:"at_ms"`
	Kind    string `json:"kind"`
	Offset  int64  `json:"offset"`
	Check   int64  `json:"check_us"`
	Task    int64  `json:"task_us"`
	Origin  int64  `json:"origin_us"`
	First   int64  `json:"first_us"`
	Elapsed int64  `json:"elapsed_us"`
	Wait    int64  `json:"wait_us"`
	Bytes   int64  `json:"bytes"`
	Reused  bool   `json:"reused"`
	Stopped bool   `json:"stopped"`
	Status  int    `json:"status"`
}

type receiptWriter struct {
	http.ResponseWriter
	entry playReceipt
	epoch uint64
}

func (w *receiptWriter) Unwrap() http.ResponseWriter { return w.ResponseWriter }
func (w *receiptWriter) WriteHeader(status int) {
	if w.entry.Status == 0 {
		w.entry.Status = status
	}
	w.ResponseWriter.WriteHeader(status)
}
func (w *receiptWriter) Write(b []byte) (int, error) {
	if w.entry.Status == 0 {
		w.entry.Status = 200
	}
	return w.ResponseWriter.Write(b)
}

func (v *previews) traceRead(w http.ResponseWriter, start time.Time) *receiptWriter {
	v.Lock()
	on, epoch := v.cfg.Tuning.Trace, v.receiptEpoch
	v.Unlock()
	if !on {
		return nil
	}
	var id [8]byte
	if _, err := rand.Read(id[:]); err != nil {
		return nil
	}
	entry := playReceipt{ID: hex.EncodeToString(id[:]), At: start.UnixMilli(), Kind: "check", Offset: -1}
	w.Header().Set("X-Meta-Trace", entry.ID)
	return &receiptWriter{w, entry, epoch}
}
func (w *receiptWriter) finish(v *previews, r *http.Request, start time.Time) {
	w.entry.Elapsed = time.Since(start).Microseconds()
	w.entry.Stopped = w.entry.Stopped || r.Context().Err() != nil
	v.Lock()
	defer v.Unlock()
	if v.cfg.Tuning.Trace && w.epoch == v.receiptEpoch {
		v.receipts[v.receiptNext%uint64(len(v.receipts))] = w.entry
		v.receiptNext++
	}
}

// Called with v locked. Return copies in reverse completion order.
func (v *previews) recentReceipts() []playReceipt {
	n := min(v.receiptNext, uint64(len(v.receipts)))
	out := make([]playReceipt, 0, n)
	for i := uint64(0); i < n; i++ {
		out = append(out, v.receipts[(v.receiptNext-i-1)%uint64(len(v.receipts))])
	}
	return out
}
