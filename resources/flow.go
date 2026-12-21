// SPDX-License-Identifier: MIT
package main

import (
	"crypto/rand"
	"encoding/hex"
	"io"
	"net/http"
	"sync"
	"time"
)

// One bounded, anonymous set of counters per physical media reader. No headers,
// user or task identifiers. Reads, playback pauses and client writes can overlap.
type readFlow struct {
	mu                        sync.Mutex
	id, opener, path          string
	start, first, done, pause time.Time
	read, paused, gap         time.Duration
	bytes                     int64
}
type flowSample struct {
	Origin    string `json:"origin_id,omitempty"`
	Opener    string `json:"opened_by,omitempty"`
	Path      string `json:"source_path,omitempty"`
	First     int64  `json:"origin_first_byte_ms,omitempty"`
	Done      int64  `json:"origin_complete_ms,omitempty"`
	Bytes     int64  `json:"origin_bytes"`
	Read      int64  `json:"origin_read_ms"`
	Gap       int64  `json:"origin_max_gap_ms"`
	Pause     int64  `json:"origin_pause_ms"`
	Wait      int64  `json:"wait_data_ms"`
	Write     int64  `json:"client_write_ms"`
	Block     int64  `json:"max_write_ms"`
	Buffered  int64  `json:"buffer_at_start"`
	Remaining int64  `json:"buffer_at_end"`
	Diagnosis string `json:"diagnosis"`
}

func linkReader(w http.ResponseWriter, s *play, path string) *readFlow {
	d, _ := w.(*downloadWriter)
	if s != nil && s.flow != nil {
		if d != nil {
			d.flow = s.flow
			d.play = s
		}
		return s.flow
	}
	var id [16]byte
	rand.Read(id[:])
	f := &readFlow{id: hex.EncodeToString(id[:]), start: time.Now(), path: path}
	if d != nil {
		d.flow = f
		f.opener = d.receipt.ID
		d.play = s
	}
	if s != nil {
		s.flow = f
	}
	return f
}
func (f *readFlow) add(start time.Time, n int, done bool) {
	if f == nil {
		return
	}
	now := time.Now()
	f.mu.Lock()
	defer f.mu.Unlock()
	f.read += now.Sub(start)
	f.gap = max(f.gap, now.Sub(start))
	f.bytes += int64(n)
	if n > 0 && f.first.IsZero() {
		f.first = now
	}
	if done {
		f.done = now
	}
}
func (f *readFlow) pausedAt(t time.Time) {
	if f == nil {
		return
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if !f.pause.IsZero() {
		f.paused += time.Since(f.pause)
	}
	f.pause = t
}
func (f *readFlow) snapshot(x *flowSample) {
	if f == nil {
		return
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	x.Origin, x.Opener, x.Path = f.id, f.opener, f.path
	x.Bytes, x.Read, x.Gap, x.Pause = f.bytes, f.read.Milliseconds(), f.gap.Milliseconds(), f.paused.Milliseconds()
	if !f.pause.IsZero() {
		x.Pause += time.Since(f.pause).Milliseconds()
	}
	if !f.first.IsZero() {
		x.First = f.first.Sub(f.start).Milliseconds()
	}
	if !f.done.IsZero() {
		x.Done = max(int64(1), f.done.Sub(f.start).Milliseconds())
	}
}
func (d *downloadWriter) sent(start time.Time) {
	dur := time.Since(start)
	d.writeTime += dur
	d.maxWrite = max(d.maxWrite, dur)
}
func (d *downloadWriter) measure(x *transferReceipt) {
	d.flow.snapshot(&x.flowSample)
	x.Write = d.writeTime.Milliseconds()
	x.Block = d.maxWrite.Milliseconds()
	x.Wait = d.waitTime.Milliseconds()
	if d.play != nil {
		d.play.pool.Lock()
		x.Remaining = max(int64(0), d.play.available-d.offset-x.Written)
		d.play.pool.Unlock()
	}
	x.Diagnosis = diagnose(*x)
}

// Lifetime origin counters are shared. Attribution must only use this consumer's
// wait and write time, never an earlier request's pause or slow first byte.
func diagnose(x transferReceipt) string {
	switch x.Result {
	case "verified_prefix", "probe_range_satisfied":
		return "short_read"
	case "complete", "metadata":
	default:
		return x.Result
	}
	if x.Elapsed < 1000 {
		return "normal"
	}
	waited := x.Wait
	if (x.Path == "forward" || x.Path == "official" || x.Path == "history") && x.Opener == x.ID {
		waited = max(waited, x.Read, x.First)
	}
	up := waited >= 500
	down := x.Write >= 500
	switch {
	case up && down:
		return "mixed"
	case up:
		return "origin_wait"
	case down:
		return "downstream_wait"
	default:
		return "unknown"
	}
}

type countedSource struct {
	io.ReadCloser
	flow       *readFlow
	size, read int64
}

func (b *countedSource) Read(p []byte) (int, error) {
	t := time.Now()
	n, e := b.ReadCloser.Read(p)
	b.read += int64(n)
	b.flow.add(t, n, b.read == b.size && (e == nil || e == io.EOF))
	return n, e
}
