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
	full := p != nil && (p.origin != nil || p.preview.policy(c.uid) != "off") && r.Method == "GET" && r.ContentLength == 0 && len(r.Header.Values("Range")) == 0 && fullPlayback(r)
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
	tiny := spec == "0-1" && p.origin != nil
	if spec == "0-1" {
		p.count("probe_requests", 1)
		if key.channel > 0 {
			p.count("probe_cached_channel", 1)
		} else if p.resolver != nil {
			key.channel = a.resolveRoute(r.Context(), key)
			if key.channel > 0 {
				p.count("probe_resolved_channel", 1)
			}
		}
		if r.Context().Err() != nil {
			p.count("probe_client_stops", 1)
			return
		}
	}
	s, leader := p.attach(key, full && p.preview.policy(c.uid) == "off", tiny)
	if s == nil {
		if full && key.channel > 0 {
			if b, done, status := a.readVideo(r, id); status == 200 && done {
				armPrefix(w, p, key, completionOf(b))
			}
		}
		if tiny {
			// Never amplify a saturated two-byte request into a full stock GET.
			p.count("probe_capacity", 1)
			w.Header().Set("Retry-After", "1")
			fail(w, 503)
			return
		}
		p.count("bypass", 1)
		a.videoContent(w, r)
		return
	}
	defer s.release()
	if tiny {
		if leader {
			p.count("probe_new", 1)
		} else {
			p.count("probe_reused", 1)
		}
	}
	if leader && full {
		// Reuse a cold download for encoding, but keep ordinary API reads
		// independent. In particular, do not mask native 206 on the next GET.
		defer func() {
			p.Lock()
			defer p.Unlock()
			if !s.loading && !s.retired && s.refs == 1 {
				s.retireLocked(false)
			}
		}()
	}
	// Only collapse concurrent checks under the *same* authenticated
	// identity. No access decision survives the check or replaces ownership.
	// A previously admitted session has an immutable representation. Start
	// the independent HEAD in parallel without authorizing any bytes early.
	var pending chan headResult
	if !leader && !p.noBoost {
		select {
		case <-s.ready:
			if s.headers != nil {
				pending = make(chan headResult, 1)
				headReq := r.Clone(r.Context())
				go func() { pending <- a.playbackHead(headReq, s) }()
			}
		default:
		}
	}
	before := time.Now()
	type outcome struct {
		task   []byte
		done   bool
		status int
	}
	performed := false
	check := func() (any, error) {
		performed = true
		p.count("task_checks", 1)
		ctx, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), 10*time.Second)
		defer cancel()
		task, ok, status := a.readVideo(r.Clone(ctx), id)
		return outcome{task, ok, status}, nil
	}
	value, _, shared := p.checks.Do(fmt.Sprintf("%d/%d/%d/%s", key.user, key.token, key.channel, id), check)
	if shared && !performed {
		p.count("task_joins", 1)
	}
	p.elapsed("task_check", before)
	done, status := value.(outcome).done, value.(outcome).status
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
	if key.channel > 0 && key.private == nil && (spec == "" || strings.HasPrefix(spec, "0-")) {
		armPrefix(w, p, key, completionOf(value.(outcome).task))
	}
	if leader {
		if spec == "0-1" && p.origin != nil {
			switch a.openProbe(w, r, c, s, value.(outcome).task) {
			case probeSent:
				return
			case probeStarted: // The bounded origin reader is ready.
			default:
				p.count("probe_fallbacks", 1)
				p.count("probe_stock_fallbacks", 1)
				if private || s.brief {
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
		if s.flow != nil {
			linkReader(w, s, "")
		}
		if s.headers == nil {
			if tiny && s.prefix != nil {
				a.sharePrefix(w, r, c, s, value.(outcome).task)
				return
			}
			if s.failedOnce() {
				fail(w, 503)
				return
			}
			if tiny {
				p.count("probe_stock_fallbacks", 1)
			}
			p.count("bypass", 1)
			a.videoContent(w, r)
			return
		}
		if !a.confirmPlayback(w, r, s, pending) {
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

// Chromium often opens the entire file to read a small header, then asks
// for the tail and a second near-full range. Avoid queueing a whole video
// behind a reverse proxy before the player has decided what it needs.
// Only the first unbounded browser video range is shortened (RFC 9110 §15.3.7).
// A resumed range, explicit end, native 206, HEAD or API download is unchanged.
func (s *play) browserIntro(r *http.Request, spec string, size int64) bool {
	return !s.pool.noBoost && spec == "0-" && size > 1<<20 && size > s.pool.limits.probe &&
		r.Header.Get("Sec-Fetch-Dest") == "video" && strings.Contains(r.UserAgent(), "Chrome/")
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
	f := linkReader(w, s, "host")
	before := time.Now()
	res, err := a.playOrigin(s.ctx, r, "GET", spec)
	p.elapsed("stock_media_headers", before)
	stopWatch()
	if res != nil {
		trackSource(w, res.StatusCode, nil)
	}
	if err != nil {
		trackSource(w, 0, err)
		s.invalidate("errors")
		s.finish(false)
		fail(w, 503)
		return false
	}
	_, last, valid := videoInterval(spec, res.ContentLength)
	if spec == "" && res.ContentLength > 0 {
		valid = true
		last = res.ContentLength - 1
	}
	if valid && videoRepresentation(res) && res.ContentLength <= p.limits.clip {
		// Do not retain the request, cookies, delegated URLs or origin IDs.
		h := safeHeaders(res.Header)
		end := last + 1
		if s.browserIntro(r, spec, res.ContentLength) {
			end = p.limits.probe
		}
		s.noStore = noPrefix(res.Header)
		if s.start(res.ContentLength, h, end) {
			go s.fill(&countedSource{ReadCloser: res.Body, flow: f, size: res.ContentLength})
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

type headResult struct {
	res *http.Response
	err error
}

func (a *app) playbackHead(r *http.Request, s *play) headResult {
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	s.pool.count("head_checks", 1)
	before := time.Now()
	res, err := a.playOrigin(ctx, r, "HEAD", "")
	s.pool.elapsed("head", before)
	if res != nil {
		res.Body.Close()
	}
	return headResult{res, err}
}
func (a *app) confirmPlayback(w http.ResponseWriter, r *http.Request, s *play, pending <-chan headResult) bool {
	var checked headResult
	if pending != nil {
		select {
		case checked = <-pending:
		case <-r.Context().Done():
			return false
		}
	} else {
		checked = a.playbackHead(r, s)
	}
	res, err := checked.res, checked.err
	if err != nil {
		if r.Context().Err() == nil {
			s.invalidate("errors")
			fail(w, 503)
		}
		return false
	}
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
	if d, ok := w.(*downloadWriter); ok && noPrefix(res.Header) {
		d.capture = nil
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
	if leader && ok && s.browserIntro(r, spec, size) {
		last = p.limits.probe - 1
		p.count("browser_intros", 1)
	}
	if !ok {
		h.Set("Content-Range", fmt.Sprintf("bytes */%d", size))
		h.Set("Content-Length", "0")
		w.WriteHeader(416)
		return
	}
	h.Set("Content-Length", strconv.FormatInt(last-first+1, 10))
	if spec == "0-1" {
		if d, ok := w.(*downloadWriter); ok && d.capture != nil && d.capture.revision == nil {
			if rev, valid := originalRevision(h, size, d.capture.stamp); valid {
				d.capture.revision = &rev
			} else {
				d.capture = nil
			}
		}
		h.Del("Content-Disposition")
	}
	if spec == "" {
		w.WriteHeader(200)
	} else {
		h.Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", first, last, size))
		w.WriteHeader(206)
	}
	if err := s.write(r.Context(), w, first, last+1); err != nil {
		trackSource(w, 200, err)
		if r.Context().Err() != nil {
			p.count("client_stops", 1)
		}
		// Do not turn a truncated origin or a disconnected player into a
		// successful complete response. Other attached clients remain valid.
		panic(http.ErrAbortHandler)
	}
	if spec == "0-1" && size > 2 && !s.probe {
		if d, ok := w.(*downloadWriter); ok {
			d.cut = true
		}
	}
	p.count("old_prefix_bytes", last+1)
}
