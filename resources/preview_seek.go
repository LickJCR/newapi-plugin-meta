// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/sha256"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// previewEntry is already pinned to one (user, token, channel, task,
// representation). Separate aliases, credential rotation, and IP policies.
// No request, address, or bearer is stored in the seek history.
type seekScope [32]byte

func previewScope(r *http.Request) seekScope {
	return sha256.Sum256([]byte(r.Host + "\x00" + r.URL.Path + "\x00" + r.Header.Get("X-Edge-IP") + "\x00" + r.Header.Get("Authorization")))
}

type verifyFlight struct {
	result  headResult
	done    chan struct{}
	cancel  context.CancelFunc
	readers int
}

// Share only an in-flight origin HEAD. Each waiter still verifies its own
// token, native task and local ownership. No completed check grants access.
func (a *app) joinPreviewHead(ctx context.Context, r *http.Request, v *previews, e *previewEntry, scope seekScope) headResult {
	v.Lock()
	if ctx.Err() != nil {
		v.Unlock()
		return headResult{err: ctx.Err()}
	}
	f := e.checks[scope]
	if f == nil {
		if len(e.checks) >= 16 {
			v.Unlock()
			return a.previewHead(ctx, r, v)
		}
		if e.checks == nil {
			e.checks = make(map[seekScope]*verifyFlight)
		}
		shared, cancel := context.WithTimeout(v.ctx, 44*time.Second)
		f = &verifyFlight{done: make(chan struct{}), cancel: cancel}
		e.checks[scope] = f
		// Only the attributes consumed by playOrigin. Never keep the
		// request body or other credentials while another tab is waiting.
		url := *r.URL
		sub := &http.Request{Host: r.Host, URL: &url, Header: make(http.Header)}
		for _, k := range []string{"Authorization", "X-Edge-IP"} {
			sub.Header.Set(k, r.Header.Get(k))
		}
		go func() {
			defer cancel()
			result := a.previewHead(shared, sub, v)
			v.Lock()
			if e.checks[scope] == f {
				delete(e.checks, scope)
			}
			f.result = result
			close(f.done)
			v.Unlock()
		}()
	} else {
		v.stats["head_joins"]++
	}
	f.readers++
	v.Unlock()
	select {
	case <-f.done:
		return f.result
	case <-ctx.Done():
		v.Lock()
		f.readers--
		if f.readers == 0 && e.checks[scope] == f {
			delete(e.checks, scope)
			f.cancel() // previewHead permits one bounded in-flight HEAD to drain.
		}
		v.Unlock()
		return headResult{err: ctx.Err()}
	}
}

type seekCursor struct {
	scope      seekScope
	next       int64
	end        time.Time
	sequential int
	burst      int64
}

// Limit only unconditional, open-ended Chromium video reads of a pinned
// replica. Closed intervals, range validators, suffixes and API downloads
// preserve their exact semantics. No cursor can stop another request.
func (v *previews) planRange(r *http.Request, e *previewEntry, scope seekScope) (*http.Request, seekCursor) {
	spec := rangeSpec(r, true)
	if r.Method != "GET" || !strings.Contains(r.UserAgent(), "Chrome/") || !strings.HasSuffix(spec, "-") || e.size <= 1<<20 {
		return r, seekCursor{}
	}
	start, _, ok := videoInterval(spec, e.size)
	if !ok {
		return r, seekCursor{}
	}
	// Fallback for missing or ambiguous index points. Allow 1.7 seconds for audio and VBR.
	size := int64(512 << 10)
	if e.duration > 0 {
		size = min(size, max(int64(384<<10), int64(float64(e.size)*1.7/e.duration)))
	}
	now := time.Now()
	c := seekCursor{scope: scope}
	v.Lock()
	if start == 0 {
		size = 128 << 10
		v.stats["intro_ranges"]++
	} else {
		var last time.Time
		for _, p := range e.cursors {
			if p.scope != scope || now.Sub(p.end) > 6*time.Second {
				continue
			}
			if p.end.After(last) {
				// A seek can land on a much earlier range's end. Grow
				// only after the most recent successful contiguous read.
				last = p.end
				c.sequential = 0
				if start == p.next {
					c.sequential = p.sequential + 1
				}
			}
		}
		switch {
		case c.sequential != 0:
			size = 1 << 20 << min(2, c.sequential-1)
			v.stats["continuous_ranges"]++
		case now.Sub(last) < 2*time.Second:
			size = max(int64(384<<10), size*4/5)
			v.stats["rapid_ranges"]++
		default:
			v.stats["jump_ranges"]++
		}
	}
	if c.sequential == 0 {
		size, c.burst = e.window(start, size)
		if c.burst > 0 {
			v.stats["indexed_ranges"]++
		}
		if kb := v.cfg.Tuning.BurstKiB; kb > 0 {
			c.burst = int64(kb) << 10
		} else if c.burst == 0 {
			c.burst = 64 << 10
		}
	}
	if start > 0 {
		size = (size + 32767) &^ 32767
		if e.size-start <= size+128<<10 {
			size = e.size - start
		}
		c.next = start + size
	}
	v.stats["planned_bytes"] += size
	v.Unlock()
	req := r.Clone(r.Context())
	req.Header.Set("Range", "bytes="+strconv.FormatInt(start, 10)+"-"+strconv.FormatInt(start+size-1, 10))
	return req, c
}

func (v *previews) finishRange(e *previewEntry, c seekCursor, rw *previewWriter) {
	v.Lock()
	defer v.Unlock()
	v.stats["hits"]++
	v.stats["served_bytes"] += rw.sent
	if rw.flushed {
		v.stats["first_flushes"]++
		v.stats["first_bytes"] += rw.burst
	}
	if rw.stopped || rw.ctx.Err() != nil {
		v.stats["body_stops"]++
		return
	}
	if c.next > 0 {
		c.end = time.Now()
		e.cursors[e.index] = c
		e.index = (e.index + 1) % len(e.cursors)
	}
}
