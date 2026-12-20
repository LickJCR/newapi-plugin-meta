// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func fixtureReplica(t *testing.T, f *playTest, v *previews) (string, []byte) {
	t.Helper()
	data := bytes.Repeat([]byte("0123456789abcdef"), 400000)
	p := filepath.Join(v.dir, "part-work-range")
	if err := os.WriteFile(p, data, 0600); err != nil {
		t.Fatal(err)
	}
	e := &previewEntry{path: p, version: strings.Repeat("b", 64), size: int64(len(data)), duration: 20, created: time.Now(),
		source: mediaSignature(http.Header{"Etag": {`"v0"`}}, int64(len(f.data)), [32]byte{})}
	v.Lock()
	v.entries[playKey{user: 1, token: 7, task: "task_clip", kind: "video"}] = e
	v.bytes = e.size
	v.Unlock()
	return playURL + "?mvplay=" + e.version, data
}
func TestPreviewAdaptiveRead(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, data := fixtureReplica(t, f, v)
	get := func(first, n int) {
		t.Helper()
		w := pvReq(f, path, "a", fmt.Sprint(first, "-"), "GET", "", true)
		expected := fmt.Sprintf("bytes %d-%d/%d", first, first+n-1, len(data))
		if w.Code != 206 || w.Header().Get("Content-Range") != expected || w.Header().Get("Content-Length") != strconv.Itoa(n) || !bytes.Equal(w.Body.Bytes(), data[first:first+n]) {
			t.Fatalf("range at %d expected %s got %d %v", first, expected, w.Code, w.Header().Get("Content-Range"))
		}
	}
	get(0, 128<<10)
	first := 1234567
	get(first, 512<<10)
	get(first+512<<10, 1<<20)
	get(first+512<<10+1<<20, 2<<20)
	get(300001, 416<<10)
	get(len(data)-100, 100)
	if v.summary(1)["continuous_ranges"] != int64(2) || v.summary(1)["rapid_ranges"] != int64(2) {
		t.Fatal(v.summary(1))
	}
	et := pvReq(f, path, "a", "0-1", "GET", "", true).Header().Get("ETag")
	for _, tc := range []struct {
		rng, tag string
		code, n  int
	}{
		{"0-", et, 206, len(data)}, {"5000-", et, 206, len(data) - 5000}, {"5000-", `"stale"`, 200, len(data)},
		{"0-1200000", "", 206, 1200001}, {"-1500000", "", 206, 1500000}, {"99999999-", "", 416, 0},
	} {
		w := pvReq(f, path, "a", tc.rng, "GET", tc.tag, true)
		if w.Code != tc.code || w.Body.Len() != tc.n {
			t.Fatal(tc, w.Code, w.Body.Len())
		}
	}
	f.taskStatus.Store(403)
	if w := pvReq(f, path, "a", "400000-", "GET", "", true); w.Code != 403 {
		t.Fatal(w.Code)
	}
	f.taskStatus.Store(0)
	f.headStatus.Store(429)
	if w := pvReq(f, path, "a", "400000-", "GET", "", true); w.Code != 429 {
		t.Fatal(w.Code)
	}
	if f.gets.Load() != 0 {
		t.Fatal("downloaded original")
	}
}

func TestSeekScopeAndCancellation(t *testing.T) {
	_, v := testPreviews(t, encoder{})
	e := &previewEntry{size: 3 << 20, duration: 15}
	req := httptest.NewRequest("GET", playURL, nil)
	req.Header.Set("User-Agent", "Chrome/140")
	req.Header.Set("Range", "bytes=150000-")
	scope := previewScope(req)
	first, c := v.planRange(req, e, scope)
	if c.next != 150000+384<<10 || first == req {
		t.Fatal(c)
	}
	ctx, cancel := context.WithCancel(req.Context())
	out := httptest.NewRecorder()
	rw := &previewWriter{ResponseWriter: out, ctx: ctx}
	cancel()
	if n, err := rw.Write([]byte("stop")); n != 0 || err == nil || out.Body.Len() != 0 {
		t.Fatal("wrote after cancellation")
	}
	v.finishRange(e, c, rw)
	if e.index != 0 || v.summary(1)["body_stops"] != int64(1) {
		t.Fatal("advanced after cancellation")
	}
	v.finishRange(e, c, &previewWriter{ctx: req.Context()})
	req.Header.Set("Range", fmt.Sprint("bytes=", c.next, "-"))
	for _, name := range []string{"Host", "X-Edge-IP", "Authorization", "Path"} {
		r := req.Clone(req.Context())
		switch name {
		case "Host":
			r.Host = "other.example"
		case "Path":
			r.URL.Path = playAlt
		default:
			r.Header.Set(name, "different")
		}
		if _, other := v.planRange(r, e, previewScope(r)); other.sequential != 0 || other.scope == scope {
			t.Fatal(name)
		}
	}
	req.Header.Set("User-Agent", "Other")
	if got, _ := v.planRange(req, e, scope); got != req {
		t.Fatal("unexpected range rewrite")
	}
}

func TestPreviewConcurrentCheck(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	var n atomic.Int32
	started := make(chan struct{}, 3)
	resume := make(chan struct{})
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "HEAD" || r.Header.Get("Authorization") != "Bearer fixture" {
			t.Error("invalid input")
		}
		n.Add(1)
		started <- struct{}{}
		select {
		case <-resume:
			w.WriteHeader(200)
		case <-time.After(3 * time.Second):
			w.WriteHeader(503)
		}
	}))
	defer upstream.Close()
	f.base, _ = url.Parse(upstream.URL)
	r := httptest.NewRequest("GET", playURL, nil)
	r.Header.Set("Authorization", "Bearer fixture")
	e := &previewEntry{}
	launch := func(ctx context.Context, req *http.Request, entry *previewEntry) chan headResult {
		done := make(chan headResult, 1)
		go func() { done <- f.joinPreviewHead(ctx, req, v, entry, previewScope(req)) }()
		return done
	}
	ctx, stop := context.WithCancel(r.Context())
	defer stop()
	first := launch(ctx, r, e)
	select {
	case <-started:
	case <-time.After(time.Second):
		t.Fatal("HEAD missing")
	}
	second := launch(r.Context(), r, e)
	deadline := time.Now().Add(time.Second)
	for v.summary(1)["head_joins"] != int64(1) && time.Now().Before(deadline) {
		time.Sleep(time.Millisecond)
	}
	if v.summary(1)["head_joins"] != int64(1) {
		t.Fatal("no join")
	}
	stop()
	if got := <-first; got.err != context.Canceled {
		t.Fatal("wrong cancellation")
	}
	other := r.Clone(r.Context())
	other.Host = "independent.example"
	third := launch(r.Context(), other, e)
	fourth := launch(r.Context(), r, &previewEntry{})
	close(resume)
	for _, ch := range []chan headResult{second, third, fourth} {
		if got := <-ch; got.err != nil || got.res.StatusCode != 200 {
			t.Fatal("sibling interrupted")
		}
	}
	if n.Load() != 3 {
		t.Fatal("did not isolate concurrent checks", n.Load())
	}
	if got := <-launch(r.Context(), r, e); got.err != nil || n.Load() != 4 || len(e.checks) != 0 {
		t.Fatal("reused completed authorization")
	}
}
