// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"strconv"
	"sync"
	"time"
)

// This ID carries no authority. Only Resources creates it. Never use request
// headers, task IDs, user names or provider credentials as correlation keys.
const downloadHeader = "X-Meta-Download-Id"

type downloadContext struct{}
type transferReceipt struct {
	flowSample
	ID       string `json:"id"`
	Time     int64  `json:"unix_ms"`
	Status   int    `json:"status"`
	Source   int    `json:"source_status,omitempty"`
	Kind     string `json:"kind"`
	Result   string `json:"result"`
	Expected int64  `json:"expected"`
	Written  int64  `json:"written"`
	Elapsed  int64  `json:"elapsed_ms"`
}
type transferBook struct {
	sync.Mutex
	next   uint64
	recent [128]transferReceipt
	counts map[string]uint64
}

func (b *transferBook) add(x transferReceipt) {
	b.Lock()
	defer b.Unlock()
	if b.counts == nil {
		b.counts = make(map[string]uint64)
	}
	b.counts[x.Result]++
	b.recent[b.next%128] = x
	b.next++
}
func (b *transferBook) summary() dict {
	b.Lock()
	defer b.Unlock()
	rows := make([]transferReceipt, 0, 128)
	for i := uint64(0); i < 128 && i < b.next; i++ {
		rows = append(rows, b.recent[(b.next-i-1)%128])
	}
	totals := dict{}
	for k, v := range b.counts {
		totals[k] = v
	}
	return dict{"recent": rows, "counts": totals}
}

type downloadWriter struct {
	capture                       *retiredWrite
	flow                          *readFlow
	play                          *play
	offset                        int64
	waitTime, writeTime, maxWrite time.Duration
	http.ResponseWriter
	receipt                              transferReceipt
	start                                time.Time
	head, writeErr, cut, invalid, cached bool
}

func (d *downloadWriter) Unwrap() http.ResponseWriter { return d.ResponseWriter }
func (a *app) observeDownload(w http.ResponseWriter, r *http.Request) (*downloadWriter, *http.Request) {
	var id [16]byte
	rand.Read(id[:])
	now := time.Now()
	d := &downloadWriter{ResponseWriter: w, start: now, head: r.Method == "HEAD", receipt: transferReceipt{ID: hex.EncodeToString(id[:]), Time: now.UnixMilli(), Kind: "full", Expected: -1}}
	if d.head {
		d.receipt.Kind = "head"
	} else if r.Header.Get("Range") != "" {
		d.receipt.Kind = "range"
		if playSpec(r) == "0-1" {
			d.receipt.Kind = "probe"
		}
	}
	return d, r.WithContext(context.WithValue(r.Context(), downloadContext{}, d.receipt.ID))
}
func (d *downloadWriter) Flush() {
	defer d.sent(time.Now())
	if e := http.NewResponseController(d.ResponseWriter).Flush(); e != nil && !errors.Is(e, http.ErrNotSupported) {
		d.writeErr = true
	}
}
func (d *downloadWriter) WriteHeader(code int) {
	if d.receipt.Status == 0 && code >= 200 {
		d.receipt.Status = code
		d.Header().Set(downloadHeader, d.receipt.ID)
		if n, e := strconv.ParseInt(d.Header().Get("Content-Length"), 10, 64); e == nil && n >= 0 {
			d.receipt.Expected = n
		}
	}
	d.ResponseWriter.WriteHeader(code)
}
func (d *downloadWriter) Write(p []byte) (int, error) {
	defer d.sent(time.Now())
	if d.receipt.Status == 0 {
		d.WriteHeader(200)
	}
	n, err := d.ResponseWriter.Write(p)
	if d.capture != nil && n > 0 && n <= len(p) && d.receipt.Written < 2 {
		copy(d.capture.bytes[d.receipt.Written:], p[:n])
	}
	d.receipt.Written += int64(n)
	if err != nil || n != len(p) {
		d.writeErr = true
	}
	return n, err
}

// Also run on http.ErrAbortHandler. Do not swallow a transport panic.
func (d *downloadWriter) finish(r *http.Request, b *transferBook) {
	aborted := recover()
	x := d.receipt
	x.Elapsed = time.Since(d.start).Milliseconds()
	switch {
	case d.writeErr:
		x.Result = "downstream_write"
	case r.Context().Err() != nil:
		x.Result = "downstream_cancel"
	case d.invalid:
		x.Result = "invalid_range"
	case x.Result != "":
	case x.Status >= 500 || x.Status == 0:
		x.Result = "upstream_error"
	case x.Status >= 400:
		x.Result = "rejected"
	case aborted != nil:
		x.Result = "response_interrupted"
	case d.head || x.Status == 307:
		x.Result = "metadata"
	case x.Expected >= 0 && x.Written != x.Expected:
		x.Result = "short_body"
	case d.cached && x.Status == 206 && x.Written == 2:
		x.Result = "verified_prefix"
	case d.cut && x.Kind == "probe" && x.Status == 206 && x.Expected == 2 && x.Written == 2:
		x.Result = "probe_range_satisfied"

	default:
		x.Result = "complete"
	}
	if d.capture != nil && !d.cached && x.Written >= 2 && (x.Result == "complete" || x.Result == "probe_range_satisfied") && (x.Status == 206 || x.Status == 200) {
		d.capture.save(d.Header())
	}
	d.measure(&x)
	b.add(x)
	if aborted != nil {
		panic(aborted)
	}
}
func trackSource(w http.ResponseWriter, code int, err error) {
	d, ok := w.(*downloadWriter)
	if !ok {
		return
	}
	d.receipt.Source = code
	var n net.Error
	switch {
	case errors.Is(err, io.ErrUnexpectedEOF):
		d.receipt.Result = "upstream_short"
	case errors.Is(err, context.DeadlineExceeded) || errors.As(err, &n) && n.Timeout():
		d.receipt.Result = "upstream_timeout"
	case err != nil:
		d.receipt.Result = "upstream_error"
	}
}

// A native partial response is authoritative only for this exact interval.
// Preserve suffix and open-ended requests, including a clipped end at EOF.
func validPartial(res *http.Response, spec string) bool {
	var first, last, total int64
	cr := res.Header.Get("Content-Range")
	if len(res.Header.Values("Content-Range")) != 1 {
		return false
	}
	if n, e := fmt.Sscanf(cr, "bytes %d-%d/%d", &first, &last, &total); e != nil || n != 3 || total <= 0 ||
		cr != fmt.Sprintf("bytes %d-%d/%d", first, last, total) {
		return false
	}
	lo, hi, ok := videoInterval(spec, total)
	return ok && first == lo && last == hi && (res.ContentLength < 0 || res.ContentLength == last-first+1)
}
