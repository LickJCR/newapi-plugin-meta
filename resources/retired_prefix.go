// SPDX-License-Identifier: MIT
package main

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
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

// The stock rc.53 content route can omit both HTTP validators. The host has
// already verified the task ID, model and terminal status. Never use a size,
// a user-provided filename, or a date on its own as an object identifier.
type completion struct {
	Created   int64 `json:"created_at"`
	Completed int64 `json:"completed_at"`
}

func completionOf(task []byte) completion {
	var t completion
	if json.Unmarshal(task, &t) != nil || t.Created <= 0 || t.Completed < t.Created {
		return completion{}
	}
	return t
}

func originalRevision(h http.Header, size int64, t completion) ([32]byte, bool) {
	etag := h.Get("ETag")
	name, modified := videoName(h), h.Get("Last-Modified")
	_, dateErr := http.ParseTime(modified)
	strong := len(etag) > 2 && etag[0] == '"' && etag[len(etag)-1] == '"' && !strings.Contains(etag[1:len(etag)-1], "\"")
	// Validator-free fallback is limited to completed named MP4 artifacts.
	named := len(h.Values("ETag")) == 0 && len(h.Values("Last-Modified")) == 0 &&
		len(name) >= len("video_")+16 && h.Get("Content-Type") == "video/mp4" && t.Created > 0 && t.Completed >= t.Created
	if size < 2 || len(h.Values("ETag")) > 1 || len(h.Values("Last-Modified")) > 1 ||
		len(h.Values("Content-Type")) > 1 || len(h.Values("Content-Disposition")) > 1 ||
		(!strong && !named && (name == "" || dateErr != nil)) {
		return [32]byte{}, false
	}
	return sha256.Sum256([]byte(strings.Join([]string{name, etag, modified, h.Get("Content-Type"),
		strconv.FormatInt(size, 10), strconv.FormatInt(t.Created, 10), strconv.FormatInt(t.Completed, 10)}, "\x00"))), true
}

// Only the first authorized response can seed a prefix. Capture the bytes
// actually written, also when the normal playback slot is already occupied.
type retiredWrite struct {
	pool     *playPool
	key      playKey
	stamp    completion
	bytes    [2]byte
	revision *[32]byte
}

func noPrefix(h http.Header) bool {
	for _, v := range h.Values("Cache-Control") {
		if strings.Contains(strings.ToLower(v), "no-store") {
			return true
		}
	}
	return false
}
func armPrefix(w http.ResponseWriter, p *playPool, key playKey, stamp completion) {
	if d, ok := w.(*downloadWriter); ok && key.channel > 0 && key.private == nil {
		d.capture = &retiredWrite{pool: p, key: key, stamp: stamp}
	}
}
func (m *retiredWrite) save(h http.Header) {
	var size int64
	if len(h.Values("Content-Range")) == 0 {
		n, e := strconv.ParseInt(h.Get("Content-Length"), 10, 64)
		if e != nil || n <= 2 {
			return
		}
		size = n
	} else {
		var last int64
		raw := h.Get("Content-Range")
		if n, e := fmt.Sscanf(raw, "bytes 0-%d/%d", &last, &size); n != 2 || e != nil || last < 1 || size <= last || size <= 2 || len(h.Values("Content-Range")) != 1 ||
			raw != fmt.Sprintf("bytes 0-%d/%d", last, size) || h.Get("Content-Length") != strconv.FormatInt(last+1, 10) {
			return
		}
	}
	rev, ok := originalRevision(h, size, m.stamp)
	if m.revision != nil {
		rev, ok = *m.revision, true
	}
	if !ok || m.key.private != nil || m.key.channel <= 0 {
		return
	}
	p := m.pool
	p.Lock()
	defer p.Unlock()
	now := time.Now()
	if p.prefixes == nil {
		p.prefixes = make(map[playKey]retiredPrefix)
	}
	for k, v := range p.prefixes {
		if !now.Before(v.expires) {
			delete(p.prefixes, k)
		}
	}
	if _, exists := p.prefixes[m.key]; !exists && len(p.prefixes) >= 128 {
		return
	}
	p.prefixes[m.key] = retiredPrefix{m.bytes, rev, now.Add(20 * time.Second)}
	p.stats["archived_prefix_saved"]++
}

// Only reached after identify, owns, a fresh readVideo and a blocked-channel
// decision. Recheck the native artifact for every hit, including its expiry.
func (a *app) reuseRetired(w http.ResponseWriter, r *http.Request, c caller, s *play, stamp completion) bool {
	p := s.pool
	if s.key.private != nil || s.key.channel <= 0 {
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
	rev, valid := originalRevision(res.Header, res.ContentLength, stamp)
	if noPrefix(res.Header) || !valid || !videoRepresentation(res) || rev != memo.revision || !time.Now().Before(memo.expires) {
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
	s.prefix = &probePrefix{body: memo.bytes[:], h: h, size: res.ContentLength, retired: &memo}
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

// A separate operator decision is required for every retired channel. The
// public key accessor remains closed. Call only after owner + native task checks.
func (a *app) validHistory(k playKey, t completion, g grant) bool {
	return a.vault != nil && k.channel > 0 && k.user > 0 && k.token > 0 && k.kind == "video" &&
		g.Blocked && g.HistoryAt > 0 && g.Created > 0 && t.Created >= g.Created &&
		t.Completed >= t.Created && t.Completed <= g.HistoryAt && validStaticKey(g.Key) &&
		a.vault.snapshot().Channels[k.channel] == g
}
func (a *app) stopChannelReads(id int64) {
	p := a.playback
	if p == nil {
		return
	}
	p.Lock()
	defer p.Unlock()
	for k, s := range p.sessions {
		if k.channel == id {
			s.retireLocked(true)
		}
	}
}
