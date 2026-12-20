// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"fmt"
	"mime"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// Only a single, unconditional byte range can start or join a playback.
// Everything else retains the existing proxy semantics (including If-Range).
func playSpec(r *http.Request) string { return rangeSpec(r, false) }
func rangeSpec(r *http.Request, allowNoStore bool) string {
	if r.Method != "GET" || r.ContentLength != 0 || len(r.Header.Values("Range")) != 1 {
		return ""
	}
	for _, h := range []string{"If-Range", "If-None-Match", "If-Match", "If-Modified-Since", "If-Unmodified-Since"} {
		if len(r.Header.Values(h)) != 0 {
			return ""
		}
	}
	for _, v := range r.Header.Values("Cache-Control") {
		if !allowNoStore && strings.Contains(strings.ToLower(v), "no-store") {
			return ""
		}
	}
	unit, value, ok := strings.Cut(r.Header.Get("Range"), "=")
	if !ok || !strings.EqualFold(unit, "bytes") || strings.Contains(value, ",") {
		return ""
	}
	return strings.TrimSpace(value)
}

func videoRepresentation(res *http.Response) bool {
	h := res.Header
	media, _, _ := mime.ParseMediaType(h.Get("Content-Type"))
	enc := h.Get("Content-Encoding")
	return res.StatusCode == 200 && h.Get("Content-Range") == "" &&
		(enc == "" || strings.EqualFold(enc, "identity")) &&
		(media == "video/mp4" || media == "application/octet-stream")
}

func (a *app) playOrigin(ctx context.Context, r *http.Request, method, spec string) (*http.Response, error) {
	u := *a.base
	u.Path = r.URL.Path
	req, err := http.NewRequestWithContext(ctx, method, u.String(), nil)
	if err != nil {
		return nil, err
	}
	downstream(r, req)
	if spec != "" {
		req.Header.Set("Range", "bytes="+spec)
	}
	return a.transport.RoundTrip(req)
}

func (a *app) playIdentity(r *http.Request, c caller, id string) (playKey, bool) {
	k := playKey{user: c.uid, token: c.tid, task: id, kind: "video"}
	var main, compat string
	err := a.db.QueryRowContext(r.Context(), `select v.channel_id,s.main,s.compat from video v
        join sites s on s.channel_id=v.channel_id where v.id=? and v.owner_id=? and v.kind='video'`, id, c.uid).Scan(&k.channel, &main, &compat)
	return k, err == nil && c.uid > 0 && c.tid > 0 && publicLink(r.Host, main, compat, id) != ""
}

func (a *app) playContent(w http.ResponseWriter, r *http.Request, c caller, id string) {
	p := a.playback
	spec := playSpec(r)
	// An unconditional full GET immediately following the probe may consume
	// the same authorized stream. A cold full download remains a normal GET.
	full := p != nil && p.origin != nil && r.Method == "GET" && r.ContentLength == 0 && len(r.Header.Values("Range")) == 0 && fullPlayback(r)
	private := p != nil && p.origin != nil && spec == "" && rangeSpec(r, true) == "0-1"
	if private {
		spec = "0-1"
	}
	if p == nil || (spec == "" && !full) {
		a.videoContent(w, r)
		return
	}
	key, ok := a.playIdentity(r, c, id)
	if !ok {
		p.count("bypass", 1)
		a.videoContent(w, r)
		return
	}
	// Recheck the task every time. Reserve the reader first so origin
	// validation can finish even during a short pause between requests.
	if private {
		key.private = new(byte)
	}
	if spec == "0-1" {
		p.count("probe_requests", 1)
	}
	s, leader := p.attach(key, full)
	if s == nil {
		if spec == "0-1" && p.origin != nil {
			p.count("probe_fallbacks", 1)
		}
		p.count("bypass", 1)
		a.videoContent(w, r)
		return
	}
	defer s.release()
	p.count("task_checks", 1)
	_, done, status := a.readVideo(r, id)
	if status != 200 || !done {
		if status == 200 {
			status = 404
		}
		if leader {
			s.finish(false)
		} else if r.Context().Err() == nil {
			s.invalidate("denied")
		}
		fail(w, status)
		return
	}
	if leader {
		if spec == "0-1" && p.origin != nil {
			switch a.openProbe(w, r, c, s) {
			case probeSent:
				return
			case probeStarted: // The bounded origin reader is ready.
			default:
				p.count("probe_fallbacks", 1)
				if private {
					s.finish(false)
					a.videoContent(w, r)
					return
				}
				if !a.openPlayback(w, r, s, spec) {
					return
				}
			}
		} else if !a.openPlayback(w, r, s, spec) {
			return
		}
	} else {
		select {
		case <-s.ready:
		case <-r.Context().Done():
			return
		}
		if s.headers == nil {
			if s.failedOnce() {
				fail(w, 503)
				return
			}
			p.count("bypass", 1)
			a.videoContent(w, r)
			return
		}
		if !a.confirmPlayback(w, r, s) {
			return
		}
	}
	if status = a.owns(r.Context(), c, id); status != 0 {
		s.invalidate("denied")
		fail(w, status)
		return
	}
	s.serve(w, r, spec, leader)
}

func (a *app) openPlayback(w http.ResponseWriter, r *http.Request, s *play, spec string) bool {
	p := s.pool
	// The initiating player may disappear before response headers arrive.
	// Give another authorized reader a chance to take over this fetch.
	stopWatch := context.AfterFunc(r.Context(), func() {
		time.AfterFunc(p.limits.grace, func() {
			p.Lock()
			defer p.Unlock()
			if !s.retired && s.headers == nil && s.refs == 1 {
				p.stats["abandoned"]++
				s.retireLocked(true)
			}
		})
	})
	p.count("media_gets", 1)
	res, err := a.playOrigin(s.ctx, r, "GET", spec)
	stopWatch()
	if err != nil {
		s.invalidate("errors")
		s.finish(false)
		fail(w, 503)
		return false
	}
	_, last, valid := videoInterval(spec, res.ContentLength)
	if valid && videoRepresentation(res) && res.ContentLength <= p.limits.clip {
		// Do not retain the request, cookies, delegated URLs or origin IDs.
		h := safeHeaders(res.Header)
		if s.start(res.ContentLength, h, last+1) {
			go s.fill(res.Body)
			return true
		}
	}
	if res.StatusCode != 206 {
		p.count("bypass", 1)
	}
	// Reuse this very response, including errors and native 206. Once outside
	// playback the origin belongs to the requesting client again.
	s.handoff()
	stop := context.AfterFunc(r.Context(), s.cancel)
	defer stop()
	defer s.cancel()
	a.forwardVideo(w, r, res)
	return false
}

func (a *app) confirmPlayback(w http.ResponseWriter, r *http.Request, s *play) bool {
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	s.pool.count("head_checks", 1)
	res, err := a.playOrigin(ctx, r, "HEAD", "")
	if err != nil {
		if r.Context().Err() == nil {
			s.invalidate("errors")
			fail(w, 503)
		}
		return false
	}
	res.Body.Close()
	if res.StatusCode != 200 {
		s.invalidate("denied")
		switch res.StatusCode {
		case 401, 403, 404, 410, 429:
			fail(w, res.StatusCode)
		case 405, 501:
			a.videoContent(w, r)
		default:
			fail(w, 503)
		}
		return false
	}
	same := videoRepresentation(res) && res.ContentLength == s.size && s.matchesOrigin(res.Header)
	for _, name := range []string{"Content-Type", "Last-Modified", "ETag"} {
		same = same && res.Header.Get(name) == s.headers.Get(name)
	}
	if !same {
		s.invalidate("invalidated")
		a.videoContent(w, r)
		return false
	}
	return true
}

func (s *play) serve(w http.ResponseWriter, r *http.Request, spec string, leader bool) {
	p := s.pool
	p.Lock()
	invalid := s.retired || s.failed
	if !invalid && !leader {
		if s.loading {
			p.stats["joins"]++
		} else {
			p.stats["hits"]++
		}
	}
	p.Unlock()
	if invalid {
		fail(w, 503)
		return
	}
	h := w.Header()
	for k := range s.headers {
		h.Set(k, s.headers.Get(k))
	}
	h.Set("Cache-Control", "private, no-store")
	h.Set("Accept-Ranges", "bytes")
	size := s.size
	first, last, ok := videoInterval(spec, size)
	if spec == "" {
		first, last, ok = 0, size-1, true
	}
	if !ok {
		h.Set("Content-Range", fmt.Sprintf("bytes */%d", size))
		h.Set("Content-Length", "0")
		w.WriteHeader(416)
		return
	}
	h.Set("Content-Length", strconv.FormatInt(last-first+1, 10))
	if spec == "" {
		w.WriteHeader(200)
	} else {
		h.Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", first, last, size))
		w.WriteHeader(206)
	}
	if err := s.write(r.Context(), w, first, last+1); err != nil {
		if r.Context().Err() != nil {
			p.count("client_stops", 1)
		}
		// Do not turn a truncated origin or a disconnected player into a
		// successful complete response. Other attached clients remain valid.
		panic(http.ErrAbortHandler)
	}
	p.count("old_prefix_bytes", last+1)
}
