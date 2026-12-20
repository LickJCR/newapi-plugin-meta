// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
)

func readNumber(file string) int64 {
	b, _ := os.ReadFile(file)
	n, _ := strconv.ParseInt(strings.TrimSpace(string(b)), 10, 64)
	return n
}
func underPressure(dir string, need int64) bool {
	var st syscall.Statfs_t
	if syscall.Statfs(dir, &st) != nil || int64(st.Bavail)*int64(st.Bsize) < need+(128<<20) {
		return true
	}
	for _, path := range [][2]string{{"/sys/fs/cgroup/memory.current", "/sys/fs/cgroup/memory.max"}, {"/sys/fs/cgroup/memory/memory.usage_in_bytes", "/sys/fs/cgroup/memory/memory.limit_in_bytes"}} {
		if used := readNumber(path[0]); used > 0 {
			ceiling := readNumber(path[1])
			if ceiling <= 0 || ceiling > 1<<30 {
				ceiling = 1 << 30
			}
			// File cache is reclaimable, but never discount anonymous resident memory.
			if used*10 >= ceiling*7 {
				b, _ := os.ReadFile(filepath.Join(filepath.Dir(path[0]), "memory.stat"))
				for _, l := range strings.Split(string(b), "\n") {
					if v, ok := strings.CutPrefix(l, "inactive_file "); ok {
						n, _ := strconv.ParseInt(v, 10, 64)
						used -= n
						break
					}
				}
			}
			return used*10 >= ceiling*7
		}
	}
	return false
}

func (a *app) variants() *previews {
	if a.playback == nil {
		return nil
	}
	return a.playback.preview
}
func (v *previews) add(name string, n int64) { v.Lock(); v.stats[name] += n; v.Unlock() }

// A successful, explicit status read is the only prewarming trigger. Reuse
// the authenticated native content endpoint and its original channel/proxy.
// The one short-lived HTTP request is never queued with user credentials.
func (a *app) warm(r *http.Request, c caller, id string, b []byte) {
	v := a.variants()
	if v == nil || v.policy(c.uid) != "early" || r.Method != "GET" || !fullPlayback(r) || r.Header.Get("Range") != "" {
		return
	}
	var j record
	if json.Unmarshal(b, &j) != nil || j.Model != model || j.ID != id || j.Status != "completed" || j.Object != "video" {
		return
	}
	k, ok := a.playIdentity(r, c, id)
	if !ok {
		return
	}
	if e := v.take(k, ""); e != nil {
		v.release(k, e, false)
		return
	}
	v.Lock()
	if _, exists := v.pending[k]; exists || len(v.warming) > 0 {
		v.Unlock()
		return
	}
	v.warming[k] = true
	v.Unlock()
	u := *r.URL
	u.Path = "/v1/videos/" + id + "/content"
	u.RawQuery = ""
	u.RawPath = ""
	req := &http.Request{Host: r.Host, URL: &u, Header: make(http.Header), Method: "GET"}
	req.Header.Set("Authorization", r.Header.Get("Authorization"))
	req.Header.Set("X-Edge-IP", r.Header.Get("X-Edge-IP"))
	go func() {
		defer func() { v.Lock(); delete(v.warming, k); v.Unlock() }()
		p := a.playback
		if v.policy(k.user) != "early" || underPressure(v.dir, 2*maxReplica) {
			return
		}
		if p.routes != nil {
			channel := k.channel
			if channel == 0 {
				channel = a.resolveRoute(v.ctx, k)
			}
			if _, ok := p.routes.state(channel); !ok {
				return
			}
		}
		if a.owns(v.ctx, c, id) != 0 {
			return
		}
		s, leader := p.acquire(k)
		if s == nil {
			return
		}
		defer s.release()
		if !leader {
			p.Lock()
			if s.headers != nil && !s.retired && s.loading {
				s.want = s.size
				s.notifyLocked()
			}
			if !s.retired && !s.loading && s.size > 0 && int64(len(s.data)) == s.size {
				v.enqueue(k, s.data, mediaSignature(s.headers, s.size, s.originTag))
			}
			p.Unlock()
			return
		}
		v.add("warm_fetches", 1)
		res, err := a.playOrigin(s.ctx, req, "GET", "")
		req.Header.Del("Authorization")
		if err != nil {
			s.finish(false)
			v.add("warm_failures", 1)
			return
		}
		if !videoRepresentation(res) || res.ContentLength < 1024 || res.ContentLength > maxReplica || mediaSignature(res.Header, res.ContentLength, [32]byte{}) == "" || !s.start(res.ContentLength, safeHeaders(res.Header), res.ContentLength) {
			res.Body.Close()
			s.finish(false)
			v.add("warm_failures", 1)
			return
		}
		s.fill(res.Body)
		v.add("warm_body_bytes", s.available)
	}()
}

type warmCaller struct{}
type readyHint struct{}
type previewWriter struct {
	http.ResponseWriter
	sent                 int64
	ctx                  context.Context
	stopped              bool
	burst                int64
	flushed              bool
	pool                 *playPool
	began                time.Time
	firstUS              int64
	gate, tail, expected int64
	paced                bool
	waited               time.Duration
}

// A delayed HEAD can transiently fail even though the completed media is
// available. Let a cold 30 s origin response finish. Never retry a denial, throttle,
// change of representation, Retry-After or client cancellation.
func (a *app) previewHead(ctx context.Context, r *http.Request, v *previews) headResult {
	for attempt := 0; ; attempt++ {
		budget := 36 * time.Second
		if attempt != 0 {
			budget = 8 * time.Second
		}
		if ctx.Err() != nil {
			return headResult{nil, ctx.Err()}
		}
		// Chrome can replace a speculative range while its HEAD is in flight.
		// Finish just this bounded metadata check. Never continue a body or
		// start another attempt on behalf of a disconnected browser.
		if deadline, ok := ctx.Deadline(); ok {
			budget = min(budget, time.Until(deadline))
		}
		call, cancel := context.WithTimeout(context.WithoutCancel(ctx), budget)
		// Give a replaced request a short grace period, without keeping
		// a stalled connection for the full origin budget.
		stopGrace := context.AfterFunc(ctx, func() { time.AfterFunc(time.Second, cancel) })
		v.add("head_checks", 1)
		began := time.Now()
		res, err := a.playOrigin(call, r, "HEAD", "")
		a.playback.elapsed("preview_head", began)
		v.add("head_ms", time.Since(began).Milliseconds())
		stopGrace()
		if time.Since(began) > 3*time.Second {
			v.add("slow_heads", 1)
		}
		retry := err != nil
		if res != nil {
			res.Body.Close()
			retry = (res.StatusCode == 502 || res.StatusCode == 503 || res.StatusCode == 504) && res.Header.Get("Retry-After") == ""
		}
		cancel()
		if !retry || attempt != 0 || ctx.Err() != nil {
			if attempt == 1 && err == nil && res != nil && res.StatusCode == 200 {
				v.add("head_recoveries", 1)
			}
			if err != nil || res == nil || res.StatusCode != 200 {
				v.add("head_failures", 1)
			}
			return headResult{res, err}
		}
		select {
		case <-ctx.Done():
			return headResult{nil, ctx.Err()}
		case <-time.After(100 * time.Millisecond):
			v.add("head_retries", 1)
		}
	}
}

// Pin the representation in a same-origin URL. No task IDs from other
// providers, credentials or bearer grants are ever included in the query.
// Each hop is reauthenticated and the content request also checks the origin.
func (a *app) previewContent(w http.ResponseWriter, r *http.Request, c caller, id, ver string) bool {
	v := a.variants()
	browser := r.Header.Get("Sec-Fetch-Dest") == "video"
	if ver != "" && (!browser || len(ver) != 64 || v == nil) {
		fail(w, 404)
		return true
	}
	if v == nil || !browser {
		return false
	}
	if ver == "" && (!fullPlayback(r) || (r.Header.Get("Range") != "" && rangeSpec(r, false) != "0-")) {
		return false
	}
	k, ok := a.playIdentity(r, c, id)
	if !ok {
		if ver != "" {
			fail(w, 404)
			return true
		}
		return false
	}
	e := v.take(k, ver)
	if e == nil {
		if ver != "" {
			fail(w, 410)
			return true
		}
		return false
	}
	drop := false
	defer func() { v.release(k, e, drop) }()
	if ver == "" {
		v.add("redirects", 1)
		w.Header().Set("Location", "/v1/videos/"+id+"/content?mvplay="+e.version)
		w.Header().Set("Cache-Control", "private, no-store")
		w.Header().Add("Vary", "Sec-Fetch-Dest")
		w.WriteHeader(http.StatusTemporaryRedirect)
		return true
	}
	if r.Context().Value(readyHint{}) == true {
		v.add("direct_reads", 1)
	}
	start := time.Now()
	trace := v.traceRead(w, start)
	if trace != nil {
		w = trace
		defer trace.finish(v, r, start)
		if offset, _, ok := videoInterval(rangeSpec(r, true), e.size); ok {
			trace.entry.Offset = offset
		}
	}
	ctx, cancel := context.WithTimeout(r.Context(), 44*time.Second)
	defer cancel()
	scope := previewScope(r)
	v.add("requests", 1)
	if rangeSpec(r, true) != "" {
		v.add("range_requests", 1)
	}
	verify := func() headResult {
		began := time.Now()
		res := a.joinPreviewHead(ctx, r, v, e, scope)
		if trace != nil {
			trace.entry.Origin = time.Since(began).Microseconds()
		}
		return res
	}
	ch := make(chan headResult, 1)
	guard := v.guardContinuation(r, e, scope)
	if guard > 0 {
		if trace != nil {
			trace.entry.Kind = "resume"
			trace.entry.Wait = guard.Microseconds()
		}
		if ctx.Err() != nil {
			return true
		}
	}
	until, epoch := v.recent(e, scope, r)
	reuse := !until.IsZero()
	if reuse {
		ch <- headResult{}
	} else {
		go func() { ch <- verify() }()
	}
	_, done, st := a.readVideo(r.Clone(ctx), id)
	a.playback.elapsed("preview_task", start)
	if trace != nil {
		trace.entry.Task = time.Since(start).Microseconds()
	}
	if st != 200 || !done {
		cancel()
	}
	check := <-ch
	if r.Context().Err() != nil {
		v.add("check_stops", 1)
		return true
	}
	if st != 200 || !done {
		v.forgetChecks(e)
		drop = st == 404 || st == 410 || st == 200
		if st == 200 {
			st = 404
		}
		fail(w, st)
		return true
	}
	if reuse && !time.Now().Before(until) {
		// A slow task read must not extend a stamp.
		reuse = false
		check = verify()
	}
	if !reuse {
		h := check.res
		if check.err != nil || h == nil {
			v.forgetChecks(e)
			fail(w, 503)
			return true
		}
		if h.StatusCode != 200 {
			v.forgetChecks(e)
			switch h.StatusCode {
			case 401, 403, 429:
				fail(w, h.StatusCode)
			case 404, 410:
				drop = true
				fail(w, h.StatusCode)
			default:
				fail(w, 503)
			}
			return true
		}
		if !videoRepresentation(h) || mediaSignature(h.Header, h.ContentLength, [32]byte{}) != e.source {
			drop = true
			fail(w, 410)
			return true
		}
	}
	// After a slow origin check, revalidate the authenticated task immediately
	// before serving local data. Never use cached authorization.
	if time.Since(start) > 3*time.Second {
		if _, done, st := a.readVideo(r.Clone(ctx), id); st != 200 || !done {
			v.forgetChecks(e)
			if st == 200 {
				st = 404
			}
			fail(w, st)
			return true
		}
	}
	if status := a.owns(ctx, c, id); status != 0 {
		v.forgetChecks(e)
		fail(w, status)
		return true
	}
	file, err := os.Open(e.path)
	if err != nil {
		drop = true
		fail(w, 410)
		return true
	}
	defer file.Close()
	w.Header().Set("ETag", `"mv-`+ver+`"`)
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Type", "video/mp4")
	w.Header().Set("Content-Disposition", "inline")
	w.Header().Add("Vary", "Sec-Fetch-Dest")
	w.Header().Set("X-Meta-Playback", "preview")
	a.playback.elapsed("preview_check", start)
	v.Lock()
	invalid := e.drop || v.policyLocked(k.user) == "off" || time.Since(e.created) >= time.Duration(v.cfg.Hours)*time.Hour
	if reuse {
		if e.epoch != epoch || !time.Now().Before(until) {
			invalid = true
		} else if !invalid {
			v.stats["head_reused"]++
		}
	}
	if !invalid && !reuse && e.epoch == epoch && ctx.Err() == nil {
		v.rememberLocked(e, scope, start)
	}
	v.Unlock()
	if invalid {
		fail(w, 410)
		return true
	}
	if trace != nil {
		trace.entry.Reused = reuse
		trace.entry.Check = time.Since(start).Microseconds()
	}
	r, cursor := v.planRange(r, e, scope)
	if val := r.Header.Get("Range"); val != "" {
		if len(r.Header.Values("Range")) > 1 || strings.Contains(val, ",") || r.Method == "HEAD" {
			r = r.Clone(r.Context())
			r.Header.Del("Range")
		} else if spec, ok := strings.CutPrefix(val, "bytes="); ok && matchesVideoValidator(w.Header(), r.Header.Get("If-Range")) {
			if _, _, valid := videoInterval(spec, e.size); !valid {
				w.Header().Set("Content-Range", "bytes */"+strconv.FormatInt(e.size, 10))
				w.Header().Set("Content-Length", "0")
				w.WriteHeader(416)
				return true
			}
		}
	}
	rw := &previewWriter{
		ResponseWriter: w, ctx: r.Context(), burst: cursor.burst, pool: a.playback,
		began: time.Now(), paced: cursor.paced, tail: cursor.tail,
	}
	if cursor.next > 0 {
		off, _, _ := videoInterval(rangeSpec(r, true), e.size)
		rw.expected = cursor.next - off
	}
	http.ServeContent(rw, r, "video.mp4", time.Time{}, file)
	v.finishRange(e, cursor, rw)
	if trace != nil {
		trace.entry.Kind = cursor.kind
		if guard > 0 && cursor.kind == "stream" {
			trace.entry.Kind = "resume"
		}
		if cursor.kind == "" {
			trace.entry.Kind = "exact"
		}
		trace.entry.Wait += rw.waited.Microseconds()
		trace.entry.Bytes = rw.sent
		if rw.sent > 0 {
			trace.entry.First = rw.began.Sub(start).Microseconds() + rw.firstUS
		}
		trace.entry.Stopped = rw.stopped
	}
	return true
}
