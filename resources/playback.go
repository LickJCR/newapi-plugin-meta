// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"io"
	"net/http"
	"sync"
	"time"

	"golang.org/x/sync/singleflight"
)

// This is a short-lived playback session, never a shared HTTP response cache.
// Only IDs and selected representation metadata survive the origin request.
type playKey struct {
	user, token, channel int64
	task, kind           string
	private              *byte // One-shot no-store requests cannot join or be joined.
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
	prefixes map[playKey]retiredPrefix
	vault    *vault
	resolver *taskResolver
	brief    map[int64]bool
	preview  *previews
	sync.Mutex
	ctx            context.Context
	limits         playLimits
	sessions       map[playKey]*play
	fetching       map[int64]bool
	reserved, peak int64
	origin         *probeOrigin
	routes         *routeTable
	timings        map[string]*stageSamples
	checks         singleflight.Group
	noBoost        bool
	stats          map[string]int64
}

type play struct {
	flow                               *readFlow
	noStore                            bool
	brief                              bool         // owns one bounded prefix slot, never the full-stream slot
	prefix                             *probePrefix // immutable after ready closes, no TTL cache
	originTag                          [32]byte     // identity check for an authenticated HEAD, without keeping the filename
	pool                               *playPool
	key                                playKey
	ctx                                context.Context
	cancel                             context.CancelFunc
	ready, changed                     chan struct{}
	headers                            http.Header
	data                               []byte
	available, want, size              int64
	probe                              bool
	refs                               int
	loading, retired, failed           bool
	idleTimer, hardTimer, timeoutTimer *time.Timer
	idleUntil                          time.Time
}

func newPlayPool(ctx context.Context, l playLimits) *playPool {
	p := &playPool{ctx: ctx, limits: l, sessions: make(map[playKey]*play), fetching: make(map[int64]bool), brief: make(map[int64]bool), stats: make(map[string]int64)}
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
		"history_probes", "media_gets", "starts", "joins", "hits", "probe_pauses", "abandoned", "expired",
		"invalidated", "errors", "timeouts", "denied", "bypass", "native_206",
		"head_checks", "task_checks", "origin_bytes", "served_bytes", "client_stops",
		"direct_bytes", "direct_early_closes", "archived_prefix_saved", "archived_prefix_invalid", "archived_prefix_hits",
		"probe_requests", "probe_fallbacks", "probe_denied", "probe_errors", "probe_heads",
		"probe_metadata", "probe_cdn", "probe_content", "probe_native", "probe_http2", "probe_http1",
		"probe_resumes", "probe_stops", "probe_body_bytes", "probe_transport_bytes", "probe_unread_bytes",
		"probe_cdn_skipped", "probe_key_missing", "probe_unknown_channel", "probe_unknown_media",
	} {
		out[k] = p.stats[k]
	}
	for _, k := range []string{"route_failed_channels", "route_ready", "proxy_retries", "proxy_requests", "proxy_errors", "proxy_channels", "route_channels", "route_syncs", "route_sync_errors", "route_changes", "task_joins", "prefetch", "boosts", "boost_errors", "boost_replayed_bytes", "prefetch_continuations", "origin_reuse", "browser_intros"} {
		out[k] = p.stats[k]
	}
	out["task_lookup"] = p.resolver != nil
	out["probe_brief_active"] = len(p.brief)
	for _, k := range []string{"lookup_queue_full", "lookup_backoff", "lookup_busy", "lookup_shared", "lookup_no_auth", "lookup_requests", "lookup_errors", "lookup_not_unique", "lookup_mismatch", "lookup_pending", "lookup_bound",
		"probe_new", "probe_reused", "probe_brief", "probe_capacity", "probe_no_origin", "probe_head_unsupported", "probe_metadata_unavailable", "probe_oneshot", "probe_stock_fallbacks", "probe_client_stops", "probe_cached_channel", "probe_resolved_channel"} {
		out[k] = p.stats[k]
	}
	timings := dict{}
	for name, samples := range p.timings {
		timings[name] = samples.summary()
	}
	out["timing_ms"] = timings
	out["probe_enabled"] = p.origin != nil
	out["adaptive"] = !p.noBoost
	if p.routes != nil {
		out["proxy_mode"] = p.routes.mode
	}
	return out
}

// Reserve one fetch before opening the connection, including the interval
// before we know whether the server honors Range. A waiter cannot read data
// until its own authenticated origin checks have succeeded.
func (p *playPool) acquire(k playKey) (*play, bool) {
	return p.attach(k, false, false)
}

func (p *playPool) attach(k playKey, existingOnly, probe bool) (*play, bool) {
	p.Lock()
	defer p.Unlock()
	if p.ctx.Err() != nil {
		return nil, false
	}
	if s := p.sessions[k]; s != nil {
		if existingOnly && !s.probe || s.brief && !probe {
			return nil, false
		}
		s.refs++
		if s.idleTimer != nil {
			s.idleTimer.Stop()
			s.idleTimer = nil
		}
		return s, false
	}
	if existingOnly {
		return nil, false
	}
	brief := len(p.sessions) >= p.limits.entries || len(p.fetching) >= p.limits.streams || p.fetching[k.user] || p.reserved >= p.limits.total
	if brief {
		if !probe || len(p.brief) >= 4 || p.brief[k.user] {
			return nil, false
		}
		p.brief[k.user] = true
		p.stats["probe_brief"]++
	} else {
		p.fetching[k.user] = true
	}
	ctx, cancel := context.WithCancel(p.ctx)
	s := &play{pool: p, key: k, refs: 1, loading: true, ctx: ctx, cancel: cancel, ready: make(chan struct{}), changed: make(chan struct{})}
	p.sessions[k], s.brief = s, brief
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
		s.pool.reserved -= s.size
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
			if s.probe && s.available == 2 && s.want == 2 {
				p.stats["probe_stops"]++
				p.stats["probe_unread_bytes"] += s.size - 2
			} else {
				p.stats["abandoned"]++
			}
		} else {
			p.stats["expired"]++
		}
		s.retireLocked(s.loading)
	})
}

// A non-bufferable response belongs to the original reader. Followers will
// take the normal proxy path, including native partial responses and errors.
func (s *play) start(size int64, h http.Header, end int64) bool {
	return s.begin(size, h, end, nil)
}

// Reserve room for a subsequent seek, but keep only two bytes until it happens.
func (s *play) begin(size int64, h http.Header, end int64, prefix []byte) bool {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	if s.brief || s.retired || size <= 0 || size > p.limits.clip || size > p.limits.total-p.reserved {
		return false
	}
	s.size = size
	if prefix != nil {
		s.probe = true
		s.data = prefix
		s.available = int64(len(prefix))
	} else {
		s.data = make([]byte, size)
	}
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
func (s *play) releaseSlotLocked() {
	if s.brief {
		delete(s.pool.brief, s.key.user)
	} else {
		delete(s.pool.fetching, s.key.user)
	}
}

func (s *play) handoff() {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	s.hardTimer.Stop()
	s.timeoutTimer.Stop()
	s.loading = false
	s.retired = true
	if p.sessions[s.key] == s {
		delete(p.sessions, s.key)
	}
	s.releaseSlotLocked()
	close(s.ready)
}

func (s *play) finish(ok bool) {
	p := s.pool
	p.Lock()
	defer p.Unlock()
	s.releaseSlotLocked()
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
		if p.preview != nil && s.size == int64(len(s.data)) && s.want > p.limits.probe {
			p.preview.enqueue(s.key, s.data, mediaSignature(s.headers, s.size, s.originTag))
		}
		s.notifyLocked()
		if s.refs == 0 {
			s.scheduleLocked()
		}
	}
	s.freeLocked()
}

func (s *play) fill(body io.ReadCloser) { s.readStream(body, nil) }
func (s *play) readStream(body io.ReadCloser, boost upgradeStream) {
	p := s.pool
	offset := s.available
	ok := false
	var active time.Time
	defer func() {
		if body != nil {
			body.Close()
		}
		s.finish(ok)
	}()
	for offset < s.size {
		p.Lock()
		limit := min(s.size, offset+(32<<10))
		pauseAt := p.limits.probe
		if s.probe {
			pauseAt = 2
			if !p.noBoost && s.want <= p.limits.probe {
				pauseAt = s.want
			}
			if s.want > 2 && len(s.data) == 2 && !s.retired {
				expanded := make([]byte, s.size)
				copy(expanded, s.data)
				s.data = expanded
				p.stats["probe_resumes"]++
			}
		}
		if s.retired {
			p.Unlock()
			return
		}
		if active.IsZero() && s.want > pauseAt {
			active = time.Now()
			p.stats["prefetch"]++
		}
		if s.want <= pauseAt {
			limit = min(limit, pauseAt)
			if offset >= limit {
				ch := s.changed
				p.stats["probe_pauses"]++
				s.flow.pausedAt(time.Now())
				p.Unlock()
				select {
				case <-s.ctx.Done():
					s.flow.pausedAt(time.Time{})
					return
				case <-ch:
					s.flow.pausedAt(time.Time{})
					continue
				}
			}
		}
		p.Unlock()
		if s.ctx.Err() != nil {
			return
		}
		// Only replace a measured slow small-window stream. No overlapping
		// downloads and at most one switch. Fast, short and probe-only reads
		// keep the original stream and cost no extra GET.
		if boost != nil && !active.IsZero() && !p.noBoost && offset >= 32768 && offset <= 262144 &&
			s.size-offset >= 1<<20 && time.Since(active) >= 45*time.Millisecond &&
			time.Since(active).Seconds()*float64(s.size-offset)/float64(offset) > 1 {
			p.Lock()
			need := s.want > 256<<10 && s.refs > 0 && !s.retired
			p.Unlock()
			if need {
				body.Close()
				switched := time.Now()
				body = boost(s.ctx, s.data[:offset])
				s.flow.add(switched, 0, false)
				boost = nil
				if body == nil {
					p.count("boost_errors", 1)
					return
				}
				body = &countedSource{ReadCloser: body, flow: s.flow, size: s.size, read: offset}
				p.count("boosts", 1)
			}
		}
		n, err := body.Read(s.data[offset:limit])
		offset += int64(n)
		p.Lock()
		p.stats["origin_bytes"] += int64(n)
		if s.probe {
			p.stats["probe_body_bytes"] += int64(n)
		}
		s.available = offset
		s.notifyLocked()
		p.Unlock()
		if err != nil && (err != io.EOF || offset != s.size) {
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
	d, _ := w.(*downloadWriter)
	if d != nil {
		d.offset = start
		d.receipt.Buffered = max(int64(0), s.available-start)
		if s.noStore {
			d.capture = nil
		}
	}
	if end > s.want {
		// A contiguous follow-up of at least 32 KiB proves actual playback.
		// Never turn a lone HEAD, metadata request or two-byte probe into a download.
		if !p.noBoost && start == s.want && start >= 2 && end-start >= 32<<10 && end <= p.limits.probe {
			p.stats["prefetch_continuations"]++
			s.want = s.size
		} else {
			s.want = end
		}
		s.notifyLocked()
	}
	p.Unlock()
	before := time.Now()
	first := true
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
			until = min(until, s.size-1)
		}
		ch := s.changed
		data := s.data
		p.Unlock()
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if start >= until {
			waiting := time.Now()
			select {
			case <-ch:
				if d != nil {
					d.waitTime += time.Since(waiting)
				}
				continue
			case <-ctx.Done():
				return ctx.Err()
			}
		}
		if first {
			p.elapsed("seek_wait", before)
			first = false
		}
		writeAt := time.Now()
		n, err := w.Write(data[start:until])
		if written == 0 && err == nil && end-start > 128<<10 {
			if f, ok := w.(http.Flusher); ok {
				f.Flush()
			}
		}
		p.elapsed("client_write", writeAt)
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
