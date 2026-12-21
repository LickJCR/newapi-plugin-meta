// SPDX-License-Identifier: MIT
package main

import (
	"crypto/sha256"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// Only the first two bytes of a previously authorized, archived original.
// No bearer, URL, task metadata or full media survives the playback session.
type retiredPrefix struct {
	bytes    [2]byte
	revision [32]byte
	expires  time.Time
}

func originalRevision(h http.Header, size int64) ([32]byte, bool) {
	etag := h.Get("ETag")
	name, modified := videoName(h), h.Get("Last-Modified")
	_, dateErr := http.ParseTime(modified)
	strong := len(etag) > 2 && etag[0] == '"' && etag[len(etag)-1] == '"' && !strings.Contains(etag[1:len(etag)-1], "\"")
	if size < 2 || len(h.Values("ETag")) > 1 || len(h.Values("Last-Modified")) > 1 ||
		(!strong && (name == "" || dateErr != nil)) {
		return [32]byte{}, false
	}
	return sha256.Sum256([]byte(strings.Join([]string{name, etag, modified, h.Get("Content-Type"), strconv.FormatInt(size, 10)}, "\x00"))), true
}
func (p *playPool) rememberRetired(s *play) {
	rev, ok := originalRevision(s.headers, s.size)
	if !ok || s.key.private != nil || s.key.channel <= 0 {
		return
	}
	p.Lock()
	defer p.Unlock()
	if s.failed || s.retired || s.available < 2 || len(s.data) < 2 {
		return
	}
	now := time.Now()
	if p.prefixes == nil {
		p.prefixes = make(map[playKey]retiredPrefix)
	}
	for k, v := range p.prefixes {
		if !now.Before(v.expires) {
			delete(p.prefixes, k)
		}
	}
	if len(p.prefixes) >= 128 {
		return
	}
	p.prefixes[s.key] = retiredPrefix{[2]byte{s.data[0], s.data[1]}, rev, now.Add(20 * time.Second)}
	p.stats["archived_prefix_saved"]++
}

// Only reached after identify, owns, a fresh readVideo and a blocked-channel
// decision. Recheck the native artifact for every hit, including its expiry.
func (a *app) reuseRetired(w http.ResponseWriter, r *http.Request, c caller, s *play) bool {
	p := s.pool
	if s.key.private != nil || s.key.channel <= 0 || s.brief {
		return false
	}
	p.Lock()
	memo, ok := p.prefixes[s.key]
	if ok && !time.Now().Before(memo.expires) {
		delete(p.prefixes, s.key)
		ok = false
	}
	p.Unlock()
	if !ok {
		return false
	}
	head := a.playbackHead(r, s)
	if head.err != nil || head.res == nil {
		trackSource(w, 0, head.err)
		s.finish(false)
		fail(w, 503)
		return true
	}
	res := head.res
	if res.StatusCode != 200 && res.StatusCode != 405 && res.StatusCode != 501 {
		code := res.StatusCode
		switch code {
		case 401, 403, 404, 410, 429:
		default:
			code = 503
		}
		s.finish(false)
		fail(w, code)
		return true
	}
	rev, valid := originalRevision(res.Header, res.ContentLength)
	if !valid || !videoRepresentation(res) || rev != memo.revision || !time.Now().Before(memo.expires) {
		p.Lock()
		delete(p.prefixes, s.key)
		p.stats["archived_prefix_invalid"]++
		p.Unlock()
		return false
	}
	if code := a.owns(r.Context(), c, s.key.task); code != 0 {
		s.finish(false)
		fail(w, code)
		return true
	}
	if r.Context().Err() != nil || s.ctx.Err() != nil {
		s.finish(false)
		fail(w, 503)
		return true
	}
	h := safeHeaders(res.Header)
	h.Del("Content-Disposition")
	s.prefix = &probePrefix{body: memo.bytes[:], h: h, size: res.ContentLength}
	s.originTag = sha256.Sum256([]byte(videoName(res.Header)))
	s.handoff()
	s.cancel()
	p.count("archived_prefix_hits", 1)
	if d, ok := w.(*downloadWriter); ok {
		d.receipt.Source = 200
		d.cached = true
	}
	s.prefix.write(w, p)
	return true
}
