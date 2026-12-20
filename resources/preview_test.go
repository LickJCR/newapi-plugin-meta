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
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func testPreviews(t *testing.T, enc encoder) (*playTest, *previews) {
	t.Helper()
	f := playbackFixture(t, defaultPlayLimits(), false)
	ctx, cancel := context.WithCancel(f.playback.ctx)
	f.playback.ctx = ctx
	v, err := newPreviews(f.playback, f.db, filepath.Join(t.TempDir(), "previews"), enc)
	if err != nil {
		cancel()
		t.Fatal(err)
	}
	f.playback.preview = v
	t.Cleanup(func() { cancel(); <-v.done })
	// Exercise strict, unhinted reads by default. Individual cases explicitly
	// opt into the new-site preset or change one option at a time.
	cfg := v.cfg
	if cfg.Tuning.CheckSeconds != 1 || !cfg.Tuning.ReadyLinks || cfg.Tuning.Flow != "flush" {
		t.Fatal("new installation defaults", cfg)
	}
	cfg.Tuning = seekTuning{}
	if err := v.save(1, 0, cfg); err != nil {
		t.Fatal(err)
	}
	return f, v
}
func pvReq(f *playTest, path, key, span, method, tag string, browser bool) *httptest.ResponseRecorder {
	r := httptest.NewRequest(method, path, nil)
	r.Host = "main.test"
	r.Header.Set("Authorization", "Bearer sk-"+strings.Repeat(key, 48))
	r.Header.Set("User-Agent", "Chrome/140")
	if browser {
		r.Header.Set("Sec-Fetch-Dest", "video")
	}
	if span != "" {
		r.Header.Set("Range", "bytes="+span)
	}
	if tag != "" {
		r.Header.Set("If-Range", tag)
	}
	w := httptest.NewRecorder()
	f.ServeHTTP(w, r)
	return w
}
func TestPreviewVersionAndIsolation(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	key := playKey{user: 1, token: 7, task: "task_clip", kind: "video"}
	p := filepath.Join(v.dir, "part-work-fixture")
	b := bytes.Repeat([]byte("test rendition"), 30000)
	if err := os.WriteFile(p, b, 0600); err != nil {
		t.Fatal(err)
	}
	sig := mediaSignature(map[string][]string{"Etag": {`"v0"`}}, int64(len(f.data)), [32]byte{})
	version := strings.Repeat("f", 64)
	v.Lock()
	v.entries[key] = &previewEntry{path: p, version: version, source: sig, size: int64(len(b)), created: time.Now(), used: time.Now()}
	v.bytes = int64(len(b))
	v.Unlock()
	open := pvReq(f, playURL, "a", "0-", "GET", "", true)
	at := open.Header().Get("Location")
	if open.Code != 307 || at != playURL+"?mvplay="+version {
		t.Fatalf("open %d %s", open.Code, at)
	}
	if w := pvReq(f, playURL, "a", "0-", "GET", "", false); w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data) {
		t.Fatal("original changed")
	}
	if w := pvReq(f, playURL, "a", "0-1", "GET", "", true); w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[:2]) {
		t.Fatal("probe changed")
	}
	for _, k := range []string{"b", "c"} {
		if w := pvReq(f, at, k, "0-", "GET", "", true); w.Code < 400 {
			t.Fatal("unowned rendition")
		}
	}
	w := pvReq(f, at, "a", "", "HEAD", "", true)
	if w.Code != 200 || w.Body.Len() != 0 || w.Header().Get("Content-Length") != fmt.Sprint(len(b)) {
		t.Fatal("HEAD", w.Code)
	}
	et := w.Header().Get("ETag")
	for _, tc := range []struct {
		span, tag string
		code, n   int
	}{{"0-10", et, 206, 11}, {"-99", et, 206, 99}, {"20-30", `"old"`, 200, len(b)}, {"999999999-", et, 416, 0}} {
		w = pvReq(f, at, "a", tc.span, "GET", tc.tag, true)
		if w.Code != tc.code || w.Body.Len() != tc.n {
			t.Fatal(tc, w.Code, w.Body.Len())
		}
	}
	f.revoked.Store(1)
	if pvReq(f, at, "a", "1-", "GET", "", true).Code != 401 {
		t.Fatal("revocation")
	}
	f.revoked.Store(0)
	f.rev.Add(1)
	if pvReq(f, at, "a", "1-", "GET", "", true).Code != 410 || v.summary(1)["entries"] != 0 {
		t.Fatal("origin changed")
	}
}
func TestPreviewSettingsCacheAndSkips(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	if v.policy(1) != "demand" || v.save(1, 0, previewConfig{"early", 200, 0, 0, seekTuning{}}) == nil {
		t.Fatal("policy")
	}
	if err := v.save(1, 1, previewConfig{Mode: "off"}); err != nil || v.policy(1) != "off" || v.policy(2) != "demand" {
		t.Fatal("overrides", err)
	}
	if err := v.save(1, 1, previewConfig{Mode: "inherit"}); err != nil || v.policy(1) != "demand" {
		t.Fatal("override reset")
	}
	if err := v.save(1, 0, previewConfig{"demand", 540, 1, 128, seekTuning{}}); err != nil {
		t.Fatal(err)
	}
	k := playKey{user: 1, token: 7}
	v.enqueue(k, []byte("bad"), "ok")
	if v.summary(1)["queue"] != 0 {
		t.Fatal("invalid file")
	}
	e := &previewEntry{created: time.Now().Add(-2 * time.Hour), size: 1024, path: filepath.Join(v.dir, "part-work-old"), refs: 1}
	v.Lock()
	v.entries[k] = e
	v.bytes = e.size
	v.Unlock()
	if v.take(k, "") != nil || v.summary(1)["entries"] != 1 {
		t.Fatal("expiry/read protection")
	}
	v.release(k, e, false)
	if v.summary(1)["entries"] != 0 {
		t.Fatal("pinned deletion")
	}
	r := pvReq(f, "/muse/v1/videos/task_clip", "a", "", "GET", "", false)
	if r.Code != 200 || f.gets.Load() != 0 {
		t.Fatal("demand fetched proactively")
	}
}
func TestPreviewRealCodec(t *testing.T) {
	src := os.Getenv("PREVIEW_FIXTURE")
	if src == "" {
		t.Skip("use an authorized local H264/AAC fixture larger than 128 KiB")
	}
	a, e := exec.LookPath("ffmpeg")
	if e != nil {
		t.Fatal(e)
	}
	b, e := exec.LookPath("ffprobe")
	if e != nil {
		t.Fatal(e)
	}
	f, v := testPreviews(t, encoder{ffmpeg: a, ffprobe: b})
	f.data, e = os.ReadFile(src)
	if e != nil || len(f.data) <= 128<<10 {
		t.Fatal(e)
	}
	f.disposition.Store(`attachment; filename="video_fixture.mp4"`)
	for _, md := range []string{"off", "demand", "early"} {
		q := 720
		if md == "early" {
			q = 540
		}
		if err := v.save(1, 0, previewConfig{md, q, 24, 128, seekTuning{}}); err != nil {
			t.Fatal(err)
		}
		before := f.gets.Load()
		w := pvReq(f, "/muse/v1/videos/task_clip", "a", "", "GET", "", false)
		if w.Code != 200 {
			t.Fatal(w.Code)
		}
		if md != "early" {
			if f.gets.Load() != before {
				t.Fatal("early unexpected")
			}
			w = pvReq(f, playURL, "a", "", "GET", "", false)
			if w.Code != 200 || !bytes.Equal(w.Body.Bytes(), f.data) {
				t.Fatal("download mismatch", w.Code)
			}
		}
		if md == "off" {
			if v.summary(1)["entries"] != 0 {
				t.Fatal("off")
			}
			continue
		}
		until := time.Now().Add(70 * time.Second)
		for v.summary(1)["entries"] == 0 && time.Now().Before(until) && v.summary(1)["errors"] == nil {
			time.Sleep(80 * time.Millisecond)
		}
		t.Log(md, v.summary(1))
		if v.summary(1)["entries"] != 1 {
			t.Fatal("no rendition")
		}
		w = pvReq(f, playURL, "a", "0-", "GET", "", true)
		if w.Code != 307 {
			t.Fatal(w.Code)
		}
		w = pvReq(f, w.Header().Get("Location"), "a", "", "GET", "", true)
		if w.Code != 200 || w.Body.Len() < 1024 || bytes.Equal(w.Body.Bytes(), f.data) {
			t.Fatal("playback", w.Code)
		}
		if f.gets.Load() != before+1 {
			t.Fatal("duplicate origin")
		}
		v.clear(1)
		f.playback.Lock()
		for _, s := range f.playback.sessions {
			s.retireLocked(false)
		}
		f.playback.Unlock()
	}
}

func TestPreviewHeadRetryBudget(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	var first, second, n atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "HEAD" || r.URL.RawQuery != "" || r.Header.Get("Range") != "" || r.Header.Get("Authorization") != "Bearer fixture" {
			t.Error("unexpected metadata request")
		}
		code := first.Load()
		if n.Add(1) > 1 {
			code = second.Load()
		}
		if code == -503 {
			code = 503
			w.Header().Set("Retry-After", "60")
		}
		w.WriteHeader(int(code))
	}))
	defer server.Close()
	f.base, _ = url.Parse(server.URL)
	req := httptest.NewRequest("GET", playURL, nil)
	req.Header.Set("Authorization", "Bearer fixture")
	req.Header.Set("Range", "bytes=0-")
	for _, row := range [][4]int32{{502, 200, 200, 2}, {503, 403, 403, 2}, {504, 502, 502, 2}, {-503, 200, 503, 1}, {401, 200, 401, 1}, {403, 200, 403, 1}, {404, 200, 404, 1}, {410, 200, 410, 1}, {429, 200, 429, 1}, {200, 200, 200, 1}} {
		n.Store(0)
		first.Store(row[0])
		second.Store(row[1])
		got := f.previewHead(req.Context(), req, v)
		if got.err != nil || int32(got.res.StatusCode) != row[2] || n.Load() != row[3] {
			t.Fatalf("bad attempts or result for %v, %v", row, got.err)
		}
	}
	if v.summary(1)["head_recoveries"] != int64(1) || v.summary(1)["head_retries"] != int64(3) {
		t.Fatal("attempt counts")
	}
}

func TestPreviewBoundedQueueAndLRU(t *testing.T) {
	v := &previews{ctx: context.Background(), dir: t.TempDir(), cfg: previewConfig{"demand", 720, 24, 128, seekTuning{}}, entries: map[playKey]*previewEntry{}, pending: map[playKey]bool{}, queue: make(chan previewJob, 2), stats: map[string]int64{}}
	a, b, c := playKey{user: 1}, playKey{user: 2}, playKey{user: 3}
	buf := make([]byte, 1024)
	copy(buf[4:], "ftyp")
	for _, k := range []playKey{a, a, b, c} {
		v.enqueue(k, buf, "src")
	}
	if len(v.queue) != 2 || v.stats["queue_full"] != 1 {
		t.Fatal("expected bounded coalescing")
	}
	v.clear(1)
	if v.pending[a] || !v.pending[b] {
		t.Fatal("cross-user clear")
	}
	for i, k := range []playKey{a, b, c} {
		v.entries[k] = &previewEntry{path: filepath.Join(v.dir, fmt.Sprint(i)), size: 40 << 20, created: time.Now(), used: time.Now().Add(time.Duration(i-4) * time.Second)}
		v.bytes += 40 << 20
	}
	v.entries[a].refs = 1
	if !v.sweepLocked(30<<20, false) || v.entries[b] != nil || v.entries[c] == nil || v.entries[a] == nil {
		t.Fatal("LRU must protect readers")
	}
	v.entries[c].refs = 1
	if v.sweepLocked(60<<20, false) {
		t.Fatal("over budget")
	}
}

func TestPreviewAbandonedHead(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var n atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n.Add(1)
		cancel()
		select {
		case <-r.Context().Done():
			t.Error("client cancellation propagated to an in-flight metadata check")
		case <-time.After(30 * time.Millisecond):
			w.WriteHeader(502)
		}
	}))
	defer server.Close()
	f.base, _ = url.Parse(server.URL)
	req := httptest.NewRequestWithContext(ctx, "GET", playURL, nil)
	r := f.previewHead(ctx, req, v)
	if r.err != nil || r.res.StatusCode != 502 || n.Load() != 1 {
		t.Fatal("retried cancelled client")
	}
	f.previewHead(ctx, req, v)
	if n.Load() != 1 {
		t.Fatal("new check after cancellation")
	}
}

func TestPreviewSlowOrigin(t *testing.T) {
	if os.Getenv("PREVIEW_SLOW") != "1" {
		t.Skip("set PREVIEW_SLOW=1 for the 31s origin check")
	}
	f, v := testPreviews(t, encoder{})
	var requests atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		select {
		case <-time.After(31 * time.Second):
			w.WriteHeader(200)
		case <-r.Context().Done():
			t.Error("metadata check interrupted")
		}
	}))
	defer server.Close()
	f.base, _ = url.Parse(server.URL)
	ctx, cancel := context.WithTimeout(context.Background(), 44*time.Second)
	defer cancel()
	got := f.previewHead(ctx, httptest.NewRequest("GET", playURL, nil), v)
	if got.err != nil || got.res.StatusCode != 200 || requests.Load() != 1 || v.summary(1)["slow_heads"] != int64(1) {
		t.Fatal("unexpected check failure or retry")
	}
}
