// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"io"
	"net/http"
	"sync"
	"time"
)

// This is a short-lived playback session, never a shared HTTP response cache.
// Only IDs and selected representation metadata survive the origin request.
type playKey struct {
	user, token, channel int64
	task, kind           string
}

type playLimits struct {
	clip, total                    int64
	streams, entries               int
	probe                          int64
	grace, idle, lifetime, timeout time.Duration
}

func defaultPlayLimits() playLimits {
	return playLimits{clip: 32 << 20, total: 128 << 20, streams: 2, entries: 64,
		probe: 128 << 10, grace: 2 * time.Second, idle: 30 * time.Second,
		lifetime: 2 * time.Minute, timeout: 90 * time.Second}
}

// All session/bookkeeping fields are guarded by the pool lock. No origin or
// client I/O under the lock. A published byte prefix is immutable.
type playPool struct {
	sync.Mutex
	ctx            context.Context
	limits         playLimits
	sessions       map[playKey]*play
	fetching       map[int64]bool
	reserved, peak int64
	stats          map[string]int64
}

type play struct {
	pool                               *playPool
	key                                playKey
	ctx                                context.Context
	cancel                             context.CancelFunc
	ready, changed                     chan struct{}
	headers                            http.Header
	data                               []byte
	available, want                    int64
	refs                               int
	loading, retired, failed           bool
	idleTimer, hardTimer, timeoutTimer *time.Timer
	idleUntil                          time.Time
}

func newPlayPool(ctx context.Context, l playLimits) *playPool {
	p := &playPool{ctx: ctx, limits: l, sessions: make(map[playKey]*play), fetching: make(map[int64]bool), stats: make(map[string]int64)}
	context.AfterFunc(ctx, func() {
		p.Lock()
		defer p.Unlock()
		for _, s := range p.sessions {
			s.retireLocked(true)
		}
	})
	return p
}

func (p *playPool) count(name string, n int64) {
	p.Lock()
	p.stats[name] += n
	p.Unlock()
}

func (p *playPool) snapshot() dict {
	if p == nil {
		return dict{"enabled": false}
	}
	p.Lock()
	defer p.Unlock()
	out := dict{"enabled": true, "entries": len(p.sessions), "loading": len(p.fetching), "reserved_bytes": p.reserved, "peak_bytes": p.peak}
	// Old slicer read through the last requested byte of each successful
	// interval. The difference can be negative after a probe or early exit.
	out["estimated_saved_bytes"] = p.stats["old_prefix_bytes"] - p.stats["origin_bytes"]
	for _, k := range []string{
		"media_gets", "starts", "joins", "hits", "probe_pauses", "abandoned", "expired",
		"invalidated", "errors", "timeouts", "denied", "bypass", "native_206",
		"head_checks", "task_checks", "origin_bytes", "served_bytes", "client_stops",
		"direct_bytes", "direct_early_closes",
	} {
		out[k] = p.stats[k]
	}
	return out
}

// Reserve one fetch before opening the connection, including the interval
// before we know whether the server honors Range. A waiter cannot read data
// until its own authenticated origin checks have succeeded.
func (p *playPool) acquire(k playKey) (*play, bool) {
	p.Lock()
	defer p.Unlock()
	if p.ctx.Err() != nil {
		return nil, false
	}
	if s := p.sessions[k]; s != nil {
		s.refs++
		if s.idleTimer != nil {
			s.idleTimer.Stop()
			s.idleTimer = nil
		}
		return s, false
	}
	if len(p.sessions) >= p.limits.entries || len(p.fetching) >= p.limits.streams || p.fetching[k.user] || p.reserved >= p.limits.total {
		return nil, false
	}
	ctx, cancel := context.WithCancel(p.ctx)
	s := &play{pool: p, key: k, refs: 1, loading: true, ctx: ctx, cancel: cancel, ready: make(chan struct{}), changed: make(chan struct{})}
	p.sessions[k], p.fetching[k.user] = s, true
	s.timeoutTimer = time.AfterFunc(p.limits.timeout, func() {
		p.Lock()
		defer p.Unlock()
		if !s.retired && s.loading {
			p.stats["timeouts"]++
			s.retireLocked(true)
		}
	})
	s.hardTimer = time.AfterFunc(p.limits.lifetime, func() {
		p.Lock()
		defer p.Unlock()
		if !s.retired {
			p.stats["expired"]++
			s.retireLocked(s.loading)
		}
	})
	return s, true
}

func (s *play) notifyLocked() {
	close(s.changed)
	s.changed = make(chan struct{})
}

func (s *play) freeLocked() {
	if s.retired && s.refs == 0 && !s.loading && s.data != nil {
		s.pool.reserved -= int64(len(s.data))
		s.data = nil
	}
}

func (s *play) retireLocked(failed bool) {
	if failed {
		s.failed = true
	}
	if !s.retired {
		s.retired = true
		delete(s.pool.sessions, s.key)
		s.hardTimer.Stop()
		s.timeoutTimer.Stop()
		if s.idleTimer != nil {
			s.idleTimer.Stop()
			s.idleTimer = nil
		}
		s.cancel()
		s.notifyLocked()
	}
	s.freeLocked()
}

func (s *play) invalidate(reason string) {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	if !s.retired {
		p.stats[reason]++
		s.retireLocked(true)
	}
}

// A request leaving is not necessarily the end of a playback. A short grace
// period lets a seek reattach without keeping an abandoned transfer alive.
func (s *play) release() {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	s.refs--
	if s.refs != 0 {
		return
	}
	if s.retired {
		s.freeLocked()
		return
	}
	s.scheduleLocked()
}

func (s *play) scheduleLocked() {
	p := s.pool
	delay := p.limits.idle
	if s.loading {
		delay = p.limits.grace
	}
	if s.idleTimer != nil {
		s.idleTimer.Stop()
	}
	deadline := time.Now().Add(delay)
	s.idleUntil = deadline
	s.idleTimer = time.AfterFunc(delay, func() {
		p.Lock()
		defer p.Unlock()
		if s.refs != 0 || s.retired || s.idleUntil != deadline {
			return
		}
		if s.loading {
			p.stats["abandoned"]++
		} else {
			p.stats["expired"]++
		}
		s.retireLocked(s.loading)
	})
}

// A non-bufferable response belongs to the original reader. Followers will
// take the normal proxy path, including native partial responses and errors.
func (s *play) start(size int64, h http.Header, end int64) bool {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	if s.retired || size <= 0 || size > p.limits.clip || size > p.limits.total-p.reserved {
		return false
	}
	s.data = make([]byte, size)
	p.reserved += size
	p.peak = max(p.peak, p.reserved)
	s.headers = h
	s.want = end
	p.stats["starts"]++
	close(s.ready)
	return true
}

// Stop coordinating immediately on native 206 or a response that cannot
// be buffered. Do not serialize unrelated native ranges behind a slow body.
// The proxy takes ownership of the live transport and its cancellation.
func (s *play) handoff() {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	s.hardTimer.Stop()
	s.timeoutTimer.Stop()
	s.loading = false
	s.retired = true
	delete(p.sessions, s.key)
	delete(p.fetching, s.key.user)
	close(s.ready)
}

func (s *play) finish(ok bool) {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	delete(p.fetching, s.key.user)
	s.timeoutTimer.Stop()
	s.loading = false
	if s.data == nil {
		close(s.ready)
		s.retireLocked(false)
	} else if !ok || s.retired {
		if !s.retired {
			p.stats["errors"]++
		}
		s.retireLocked(true)
	} else {
		s.cancel()
		s.notifyLocked()
		if s.refs == 0 {
			s.scheduleLocked()
		}
	}
	s.freeLocked()
}

func (s *play) fill(body io.ReadCloser) {
	p := s.pool
	var offset int64
	ok := false
	defer func() { body.Close(); s.finish(ok) }()
	for offset < int64(len(s.data)) {
		p.Lock()
		limit := min(int64(len(s.data)), offset+(32<<10))
		if s.want <= p.limits.probe {
			limit = min(limit, p.limits.probe)
			if offset >= limit {
				ch := s.changed
				p.stats["probe_pauses"]++
				p.Unlock()
				select {
				case <-s.ctx.Done():
					return
				case <-ch:
					continue
				}
			}
		}
		p.Unlock()
		if s.ctx.Err() != nil {
			return
		}
		n, err := body.Read(s.data[offset:limit])
		offset += int64(n)
		p.Lock()
		p.stats["origin_bytes"] += int64(n)
		s.available = offset
		s.notifyLocked()
		p.Unlock()
		if err != nil && (err != io.EOF || offset != int64(len(s.data))) {
			return
		}
	}
	ok = true
}

// Serve only the prefix actually obtained. Do not publish the last byte of
// the representation until the fetch has completed without a read error.
func (s *play) write(ctx context.Context, w http.ResponseWriter, start, end int64) error {
	p := s.pool
	p.Lock()
	if end > s.want {
		s.want = end
		s.notifyLocked()
	}
	p.Unlock()
	var written int64
	defer func() { p.count("served_bytes", written) }()
	for start < end {
		p.Lock()
		if s.failed {
			p.Unlock()
			return io.ErrUnexpectedEOF
		}
		until := min(s.available, end, start+(32<<10))
		if s.loading {
			until = min(until, int64(len(s.data))-1)
		}
		ch := s.changed
		p.Unlock()
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if start >= until {
			select {
			case <-ch:
				continue
			case <-ctx.Done():
				return ctx.Err()
			}
		}
		n, err := w.Write(s.data[start:until])
		written += int64(n)
		if err != nil {
			return err
		}
		if n != int(until-start) {
			return io.ErrShortWrite
		}
		start = until
	}
	return nil
}
