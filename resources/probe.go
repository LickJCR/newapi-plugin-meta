// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/sha256"
	"fmt"
	"net/http"
	"strings"
	"time"
)

type probeResult int

const (
	probeFallback probeResult = iota
	probeStarted
	probeSent
)

func fullPlayback(r *http.Request) bool {
	for _, name := range []string{"If-Range", "If-Match", "If-None-Match", "If-Modified-Since", "If-Unmodified-Since"} {
		if len(r.Header.Values(name)) != 0 {
			return false
		}
	}
	for _, v := range r.Header.Values("Cache-Control") {
		if strings.Contains(strings.ToLower(v), "no-store") {
			return false
		}
	}
	return true
}

func (s *play) matchesOrigin(h http.Header) bool {
	return !s.probe || s.originTag == sha256.Sum256([]byte(videoName(h)))
}

func (s *play) failedOnce() bool {
	s.pool.Lock()
	defer s.pool.Unlock()
	return s.failed
}

// Channel zero is assigned by capture before management sync. No probing
// other accounts to find a matching credential on a multi-channel site.
func (a *app) probeChannel(ctx context.Context, k playKey) int64 {
	if k.channel > 0 {
		return k.channel
	}
	var n int64
	if a.db.QueryRowContext(ctx, `select s.channel_id from sites s join sites zero
      on zero.channel_id=0 and s.main=zero.main and s.compat=zero.compat
      where s.channel_id>0 and (select count(*) from sites where channel_id>0)=1`).Scan(&n) != nil {
		return 0
	}
	return n
}

func safeHeaders(src http.Header) http.Header {
	h := make(http.Header)
	for _, k := range []string{"Content-Type", "ETag", "Last-Modified", "Content-Disposition", "Content-Security-Policy", "Cross-Origin-Resource-Policy", "Referrer-Policy", "X-Content-Type-Options"} {
		if val := src.Get(k); val != "" {
			h.Set(k, val)
		}
	}
	return h
}

func (a *app) openProbe(w http.ResponseWriter, r *http.Request, c caller, s *play, task []byte) probeResult {
	p := s.pool
	reject := func(code int) probeResult {
		switch code {
		case 401, 403, 404, 410, 429:
			p.count("probe_denied", 1)
		default:
			p.count("probe_errors", 1)
			code = 503
		}
		s.invalidate("errors")
		s.finish(false)
		fail(w, code)
		return probeSent
	}
	channel := s.key.channel
	if p.routes == nil && p.resolver == nil {
		channel = a.probeChannel(s.ctx, s.key)
	}
	if channel == 0 {
		p.count("probe_unknown_channel", 1)
		return probeFallback
	}
	// A sealed credential stays unavailable to general route selection.
	var history grant
	if a.vault != nil {
		if g, ok := a.vault.snapshot().Channels[channel]; ok && g.Blocked {
			stamp := completionOf(task)
			if a.reuseRetired(w, r, c, s, stamp) {
				return probeSent
			}
			if !a.validHistory(s.key, stamp, g) {
				return probeFallback
			}
			history = g
		}
	}
	origin := p.origin
	if p.routes != nil {
		var ok bool
		origin, ok = p.routes.state(channel)
		if !ok {
			return reject(503)
		}
		if origin == nil {
			p.count("probe_no_origin", 1)
			return probeFallback
		}
	}
	credential := origin.credential(channel)
	historical := history.HistoryAt > 0
	if historical {
		credential = history.Key
	}
	allowed := func() bool {
		return !origin.retired.Load() && (!historical || a.validHistory(s.key, completionOf(task), history))
	}
	if credential == "" {
		p.count("probe_key_missing", 1)
		return probeFallback
	}
	// Use only the server-supplied filename of the authenticated original
	// artifact. Never take a provider ID or link from a caller or SQLite.
	ctx, cancel := context.WithTimeout(s.ctx, 12*time.Second)
	defer cancel()
	p.count("head_checks", 1)
	p.count("probe_heads", 1)
	before := time.Now()
	head, err := a.playOrigin(ctx, r, "HEAD", "")
	p.elapsed("head", before)
	if err != nil {
		return reject(503)
	}
	head.Body.Close()
	if head.StatusCode == 405 || head.StatusCode == 501 {
		p.count("probe_head_unsupported", 1)
		return probeFallback
	}
	if head.StatusCode != 200 {
		return reject(head.StatusCode)
	}
	id := videoName(head.Header)
	if id == "" || !videoRepresentation(head) || head.ContentLength < 2 {
		p.count("probe_unknown_media", 1)
		return probeFallback
	}
	before = time.Now()
	if !allowed() {
		return reject(403)
	}
	cdn, status := origin.metadata(s.ctx, id, credential, p)
	p.elapsed("metadata", before)
	if status == 0 && origin.viaProxy {
		return reject(503)
	}
	if status == 0 || status == 405 || status == 501 {
		p.count("probe_metadata_unavailable", 1)
		return probeFallback
	}
	if status != 200 {
		return reject(status)
	}
	if r.Context().Err() != nil && !s.hasFollowers() {
		p.count("client_stops", 1)
		p.count("probe_client_stops", 1)
		s.finish(false)
		return probeSent
	}
	if historical {
		if status != 200 || !allowed() {
			return reject(403)
		}
		cdn = ""
		p.count("history_probes", 1)
	}
	path := "official"
	if historical {
		path = "history"
	}
	f := linkReader(w, s, path)
	res, err := origin.media(s.ctx, p, id, credential, cdn)
	if err != nil {
		trackSource(w, 0, err)
		return reject(503)
	}
	if res.ProtoMajor == 2 {
		p.count("probe_http2", 1)
	} else {
		p.count("probe_http1", 1)
	}
	trackSource(w, res.StatusCode, nil)
	if !validProbeBody(res, head) {
		res.Body.Close()
		return reject(res.StatusCode)
	}
	// The public response deliberately strips the provider filename. Bind
	// remembered bytes to the revision of the authenticated original HEAD.
	if d, ok := w.(*downloadWriter); ok && d.capture != nil {
		if rev, valid := originalRevision(head.Header, head.ContentLength, d.capture.stamp); valid {
			d.capture.revision = &rev
		} else {
			d.capture = nil
		}
	}
	s.noStore = noPrefix(res.Header) || noPrefix(head.Header)
	if s.noStore {
		if d, ok := w.(*downloadWriter); ok {
			d.capture = nil
		}
	}
	res.Body = &countedSource{ReadCloser: res.Body, flow: f, size: res.ContentLength}
	prefix, err := readPrefix(res.Body)
	if err != nil {
		trackSource(w, res.StatusCode, err)
		res.Body.Close()
		return reject(503)
	}
	p.count("origin_bytes", 2)
	p.count("probe_body_bytes", 2)
	if historical {
		if d, ok := w.(*downloadWriter); ok {
			d.cut = true
		}
	}
	// The authorized HEAD defines the representation. Never forward CDN
	// response headers, Set-Cookie or a provider task identifier.
	h := safeHeaders(head.Header)
	h.Del("Content-Disposition")
	s.originTag = sha256.Sum256([]byte(id))
	// Only HTTP/2 can keep the stream open with a small per-stream receive
	// window. Do not reserve a full allocation for the two-byte response.
	if !historical && res.StatusCode == 200 && res.ProtoMajor == 2 && head.ContentLength > 2 && s.key.private == nil &&
		s.begin(head.ContentLength, h, 2, prefix) {
		var boost upgradeStream
		if cdn == "" && head.ContentLength > 1<<20 && !p.noBoost {
			boost = origin.upgrade(channel, id, sha256.Sum256([]byte(credential)), safeHeaders(head.Header), head.ContentLength)
		}
		go s.readStream(res.Body, boost)
		return probeStarted
	}
	res.Body.Close()
	if res.StatusCode == 206 {
		p.count("native_206", 1)
		p.count("probe_native", 1)
	} else {
		p.count("probe_stops", 1)
		p.count("probe_unread_bytes", head.ContentLength-2)
	}
	if status := a.owns(r.Context(), c, s.key.task); status != 0 {
		return reject(status)
	}
	if s.ctx.Err() != nil || !allowed() {
		return reject(503)
	}
	s.prefix = &probePrefix{body: prefix, h: h, size: head.ContentLength, origin: origin, historyAt: history.HistoryAt}
	s.handoff()
	s.cancel()
	p.count("probe_oneshot", 1)
	s.prefix.write(w, p)
	return probeSent
}

type probePrefix struct {
	body      []byte
	h         http.Header
	size      int64
	origin    *probeOrigin
	retired   *retiredPrefix
	historyAt int64
}

// Followers still need independent task, owner and original media validation.
// Only an already attached request can see the prefix, never another Key.
func (a *app) sharePrefix(w http.ResponseWriter, r *http.Request, c caller, s *play, task []byte) {
	q := s.prefix
	if q.historyAt > 0 {
		g := a.vault.snapshot().Channels[s.key.channel]
		if g.HistoryAt != q.historyAt || !a.validHistory(s.key, completionOf(task), g) {
			fail(w, 403)
			return
		}
	}
	head := a.playbackHead(r, s)
	if head.err != nil || head.res == nil {
		fail(w, 503)
		return
	}
	if n := head.res.StatusCode; n == 401 || n == 403 || n == 404 || n == 410 || n == 429 {
		fail(w, n)
		return
	}
	if !videoRepresentation(head.res) || head.res.ContentLength != q.size || sha256.Sum256([]byte(videoName(head.res.Header))) != s.originTag || (q.origin != nil && q.origin.retired.Load()) {
		fail(w, 503)
		return
	}
	if q.retired != nil {
		rev, ok := originalRevision(head.res.Header, head.res.ContentLength, completionOf(task))
		if !ok || rev != q.retired.revision || !time.Now().Before(q.retired.expires) {
			fail(w, 503)
			return
		}
		if d, ok := w.(*downloadWriter); ok {
			d.cached = true
			d.receipt.Source = 200
		}
	}
	for _, k := range []string{"Content-Type", "ETag", "Last-Modified"} {
		if head.res.Header.Get(k) != q.h.Get(k) {
			fail(w, 503)
			return
		}
	}
	if status := a.owns(r.Context(), c, s.key.task); status != 0 {
		fail(w, status)
		return
	}
	if d, ok := w.(*downloadWriter); ok && d.capture != nil {
		if rev, valid := originalRevision(head.res.Header, head.res.ContentLength, d.capture.stamp); valid {
			d.capture.revision = &rev
		} else {
			d.capture = nil
		}
	}
	if s.noStore || noPrefix(head.res.Header) {
		if d, ok := w.(*downloadWriter); ok {
			d.capture = nil
		}
	}
	q.write(w, s.pool)
}

func (q *probePrefix) write(w http.ResponseWriter, p *playPool) {
	h, prefix := q.h, q.body
	for k := range h {
		w.Header().Set(k, h.Get(k))
	}
	w.Header().Set("Cache-Control", "private, no-store")
	w.Header().Set("Content-Length", "2")
	w.Header().Set("Accept-Ranges", "bytes")
	w.Header().Set("Content-Range", fmt.Sprintf("bytes 0-1/%d", q.size))
	w.WriteHeader(206)
	n, e := w.Write(prefix)
	p.count("served_bytes", int64(n))
	if e == nil && n == 2 {
		p.count("old_prefix_bytes", 2)
	} else {
		p.count("client_stops", 1)
		p.count("probe_client_stops", 1)
	}
}

func (s *play) hasFollowers() bool {
	s.pool.Lock()
	defer s.pool.Unlock()
	return s.refs > 1
}
