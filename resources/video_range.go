// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"fmt"
	"io"
	"net/http"
	"net/http/httputil"
	"strconv"
	"strings"
	"sync"
)

// Only called for an authenticated, owned Meta video. Keep using the original
// task endpoint, including its expiry, availability and permission checks.
func (a *app) videoContent(w http.ResponseWriter, r *http.Request) {
	a.forwardVideo(w, r, nil)
}

type openedResponse struct{ res *http.Response }

func (o openedResponse) RoundTrip(*http.Request) (*http.Response, error) { return o.res, nil }

// Count the bytes actually read by the unbuffered path as well. An early
// close can simply mean that the requested interval ended before EOF.
type directVideoBody struct {
	io.ReadCloser
	pool       *playPool
	writer     http.ResponseWriter
	size, read int64
	once       sync.Once
}

func (b *directVideoBody) Read(v []byte) (int, error) {
	n, err := b.ReadCloser.Read(v)
	b.read += int64(n)
	if err != nil && (err != io.EOF || b.size >= 0 && b.read < b.size) {
		if err == io.EOF {
			err = io.ErrUnexpectedEOF
		}
		if d, ok := b.writer.(*downloadWriter); ok {
			trackSource(d, d.receipt.Source, err)
		}
	}
	return n, err
}

func (b *directVideoBody) Close() error {
	b.once.Do(func() {
		b.pool.count("direct_bytes", b.read)
		if b.read < b.size {
			b.pool.count("direct_early_closes", 1)
		}
	})
	return b.ReadCloser.Close()
}

func (a *app) forwardVideo(w http.ResponseWriter, r *http.Request, opened *http.Response) {
	rp := a.reverseProxy()
	if opened != nil {
		rp.Transport = openedResponse{opened}
	} else if a.playback != nil && r.Method == "GET" {
		a.playback.count("media_gets", 1)
	}
	onError := rp.ErrorHandler
	rp.ErrorHandler = func(dst http.ResponseWriter, req *http.Request, e error) { trackSource(w, 0, e); onError(dst, req, e) }
	rewrite := rp.Rewrite
	var spec, validator string
	var buffered bool
	defer func() {
		if buffered {
			<-chunkedSlots
		}
	}()
	rp.Rewrite = func(p *httputil.ProxyRequest) {
		rewrite(p)
		h := p.Out.Header
		ranges, checks := h.Values("Range"), h.Values("If-Range")
		h.Del("Range")
		h.Del("If-Range")
		if p.Out.Method != "GET" || len(ranges) != 1 || len(checks) > 1 {
			return
		}
		unit, value, ok := strings.Cut(ranges[0], "=")
		if !ok || !strings.EqualFold(unit, "bytes") || strings.Contains(value, ",") || value == "" {
			return // Ignore unsupported units and multi-range requests.
		}
		spec = strings.TrimSpace(value)
		if len(checks) == 0 {
			h.Set("Range", "bytes="+spec)
		} else {
			// Some origins ignore If-Range but honor Range. Decide against
			// the current full representation, never splice two revisions.
			validator = checks[0]
			if validator == "" {
				spec = ""
			}
		}
	}
	var f *readFlow
	if r.Method == "GET" {
		if d, ok := w.(*downloadWriter); ok && opened != nil && d.flow != nil {
			f = d.flow
			f.mu.Lock()
			f.path = "forward"
			f.mu.Unlock()
		} else {
			f = linkReader(w, nil, "forward")
		}
	}
	rp.ModifyResponse = func(resp *http.Response) error {
		h := resp.Header
		// Do not expose the original artifact name or upstream cookies on the
		// private early-close path. Capture the authenticated revision before stripping.
		h.Del("Set-Cookie")
		if spec == "0-1" && validator == "" {
			if d, ok := w.(*downloadWriter); ok && d.capture != nil {
				if rev, valid := originalRevision(h, resp.ContentLength, d.capture.stamp); valid && resp.StatusCode == 200 {
					d.capture.revision = &rev
				} else {
					d.capture = nil
				}
			}
			h.Del("Content-Disposition")
		}
		trackSource(w, resp.StatusCode, nil)
		if resp.StatusCode == 206 && !validPartial(resp, spec) {
			if d, ok := w.(*downloadWriter); ok {
				d.invalid = true
			}
			return fmt.Errorf("invalid native video interval")
		}
		if a.playback != nil && r.Method == "GET" && (resp.StatusCode == 200 || resp.StatusCode == 206) {
			if d, ok := w.(*downloadWriter); ok && noPrefix(h) {
				d.capture = nil
			}
			resp.Body = &countedSource{ReadCloser: resp.Body, flow: f, size: resp.ContentLength}
			resp.Body = &directVideoBody{ReadCloser: resp.Body, writer: w, pool: a.playback, size: resp.ContentLength}
			if resp.StatusCode == 206 {
				a.playback.count("native_206", 1)
			}
		}
		h.Set("Cache-Control", "private, no-store")
		if resp.StatusCode == http.StatusPartialContent {
			h.Set("Accept-Ranges", "bytes")
		}
		if !videoRepresentation(resp) {
			return nil
		}
		if resp.ContentLength >= 0 {
			h.Set("Accept-Ranges", "bytes")
		}
		if spec == "" || !matchesVideoValidator(h, validator) {
			return nil
		}
		if resp.ContentLength < 0 {
			select {
			case chunkedSlots <- struct{}{}:
				buffered = true
			default:
				return nil // Full 200. Never queue behind another user's download.
			}
		}
		if spec == "0-1" && resp.ContentLength > 2 {
			if d, ok := w.(*downloadWriter); ok {
				d.cut = true
			}
		}
		return sliceVideo(resp, spec)
	}
	w.Header().Del("Cache-Control") // The proxy adds the private policy once.
	rp.ServeHTTP(w, r)
}

func matchesVideoValidator(h http.Header, v string) bool {
	if v == "" {
		return true
	}
	if len(v) >= 2 && v[0] == '"' && v[len(v)-1] == '"' {
		return v == h.Get("ETag")
	}
	_, err := http.ParseTime(v)
	return err == nil && v == h.Get("Last-Modified")
}

// An inclusive interval. Saturate overflowing decimal values before clamping
// so a huge end or suffix is safe and a huge starting offset is unsatisfiable.
func videoInterval(spec string, size int64) (int64, int64, bool) {
	start, end, ok := strings.Cut(spec, "-")
	if !ok || size <= 0 {
		return 0, 0, false
	}
	number := func(s string) int64 {
		if s == "" || strings.Trim(s, "0123456789") != "" {
			return -1
		}
		n, _ := strconv.ParseInt(s, 10, 64) // decimal overflow returns MaxInt64
		return n
	}
	if start == "" {
		n := number(end)
		if n <= 0 {
			return 0, 0, false
		}
		return max(0, size-n), size - 1, true
	}
	first, last := number(start), size-1
	if end != "" {
		last = min(number(end), last)
	}
	return first, last, first >= 0 && first <= last
}

type videoBody struct {
	io.Reader
	io.Closer
}

// A chunked 200 without length cannot be sliced safely until its size is
// known. Limit this exceptional path independently of uploads. No disk cache.
const maxChunkedVideo = 32 << 20

var chunkedSlots = make(chan struct{}, 2)

func sliceVideo(resp *http.Response, spec string) error {
	h := resp.Header
	size := resp.ContentLength
	if size < 0 {
		src := resp.Body
		b, err := io.ReadAll(io.LimitReader(src, maxChunkedVideo+1))
		if err != nil {
			return err
		}
		if len(b) > maxChunkedVideo {
			resp.Body = &videoBody{io.MultiReader(bytes.NewReader(b), src), src}
			return nil
		}
		resp.Body = &videoBody{bytes.NewReader(b), src}
		size = int64(len(b))
	}
	h.Set("Accept-Ranges", "bytes")
	resp.TransferEncoding = nil
	h.Del("Transfer-Encoding")
	first, last, ok := videoInterval(spec, size)
	if !ok {
		resp.StatusCode = http.StatusRequestedRangeNotSatisfiable
		h.Set("Content-Range", fmt.Sprintf("bytes */%d", size))
		resp.ContentLength = 0
	} else {
		// For normal responses discard the prefix as it arrives. Stop reading
		// at the end of this interval and let ReverseProxy close the origin.
		if _, err := io.CopyN(io.Discard, resp.Body, first); err != nil {
			return err
		}
		resp.StatusCode = http.StatusPartialContent
		h.Set("Content-Range", fmt.Sprintf("bytes %d-%d/%d", first, last, size))
		resp.ContentLength = last - first + 1
	}
	h.Set("Content-Length", strconv.FormatInt(resp.ContentLength, 10))
	resp.Body = &videoBody{io.LimitReader(resp.Body, resp.ContentLength), resp.Body}
	return nil
}
