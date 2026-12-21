// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const playURL = "/v1/videos/task_clip/content"
const playAlt = "/v1/tasks/task_clip/artifacts/video/content"

type playTest struct {
	untagged       atomic.Bool
	completionTime atomic.Int64
	lookup         http.HandlerFunc
	disposition    atomic.Value
	*app
	data                                                                            []byte
	gets, heads, models, tasks, rev, headStatus, taskStatus, revoked, native, short atomic.Int32
	gate                                                                            chan struct{}
	once                                                                            sync.Once
}

func (f *playTest) unblock() { f.once.Do(func() { close(f.gate) }) }

func playbackFixture(t *testing.T, l playLimits, stall bool) *playTest {
	t.Helper()
	f := &playTest{data: bytes.Repeat([]byte("playback-test-0123456789"), 32768), gate: make(chan struct{})}
	if !stall {
		f.unblock()
	}
	f.app, _ = bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/task" && f.lookup != nil {
			f.lookup(w, r)
			return
		}
		if r.URL.RawQuery != "" || r.Header.Get("Authorization") == "" || r.Header.Get("X-User-ID") != "" || r.Header.Get("Cookie") != "" {
			t.Error("missing credential or untrusted header/grant")
		}
		switch r.URL.Path {
		case "/v1/models":
			f.models.Add(1)
			if f.revoked.Load() != 0 {
				w.WriteHeader(401)
				return
			}
			fmt.Fprint(w, `{"data":[{"id":"muse-video-2.0"}]}`)
		case "/v1/videos/task_clip":
			f.tasks.Add(1)
			if n := f.taskStatus.Load(); n != 0 {
				w.WriteHeader(int(n))
				return
			}
			if n := f.completionTime.Load(); n != 0 {
				fmt.Fprintf(w, `{"id":"task_clip","model":"muse-video-2.0","status":"completed","object":"video","created_at":100,"completed_at":%d}`, n)
				return
			}
			fmt.Fprint(w, `{"id":"task_clip","model":"muse-video-2.0","status":"completed","object":"video","type":"video"}`)
		case playURL, playAlt:
			h := w.Header()
			h.Set("Content-Type", "video/mp4")
			if v := f.disposition.Load(); v != nil {
				h.Set("Content-Disposition", v.(string))
			}
			h.Set("ETag", fmt.Sprintf("\"v%d\"", f.rev.Load()))
			if f.untagged.Load() {
				h.Del("ETag")
			}
			h.Set("Content-Length", strconv.Itoa(len(f.data)))
			h.Set("Set-Cookie", "forbidden")
			if r.Method == "HEAD" {
				f.heads.Add(1)
				if r.Header.Get("Range") != "" {
					t.Error("range leaked into HEAD")
				}
				if n := f.headStatus.Load(); n != 0 {
					h.Del("Content-Length")
					w.WriteHeader(int(n))
				}
				return
			}
			f.gets.Add(1)
			if f.native.Load() != 0 {
				h.Set("Content-Length", "2")
				h.Set("Content-Range", fmt.Sprintf("bytes 0-1/%d", len(f.data)))
				w.WriteHeader(206)
				w.Write(f.data[:2])
				return
			}
			w.Write(f.data[:128<<10])
			w.(http.Flusher).Flush()
			select {
			case <-r.Context().Done():
				return
			case <-f.gate:
			}
			if f.short.Load() == 0 {
				w.Write(f.data[128<<10:])
			}
		case "/v1/tasks/task_clip":
			w.WriteHeader(404)
		default:
			t.Errorf("unexpected route %q", r.URL.Path)
			w.WriteHeader(404)
		}
	})
	ctx, cancel := context.WithCancel(context.Background())
	t.Cleanup(func() { cancel(); f.unblock() })
	f.playback = newPlayPool(ctx, l)
	if err := f.saveBindings(ctx, map[string]identity{
		f.bindings.tag(strings.Repeat("a", 48)): {1, 7},
		f.bindings.tag(strings.Repeat("b", 48)): {1, 8},
		f.bindings.tag(strings.Repeat("c", 48)): {2, 9},
	}, "dashboard"); err != nil {
		t.Fatal(err)
	}
	if err := f.capture(ctx, []byte(`{"id":"task_clip","status":"completed","object":"video"}`), caller{uid: 1, tid: 7}); err != nil {
		t.Fatal(err)
	}
	if _, err := f.db.Exec("insert into sites values(0,'main.test','meta.test')"); err != nil {
		t.Fatal(err)
	}
	return f
}

func (f *playTest) request(ctx context.Context, k, host, path, spec string, extra ...string) *httptest.ResponseRecorder {
	r := httptest.NewRequestWithContext(ctx, "GET", path+"?grant=drop", nil)
	r.Host = host
	r.Header.Set("Authorization", "Bearer sk-"+strings.Repeat(k, 48))
	r.Header.Set("Cookie", "strip")
	r.Header.Set("X-User-ID", "777")
	r.Header.Set("Range", "bytes="+spec)
	for i := 0; i < len(extra); i += 2 {
		r.Header.Set(extra[i], extra[i+1])
	}
	w := httptest.NewRecorder()
	f.ServeHTTP(w, r)
	return w
}
func (f *playTest) get(k, spec string) *httptest.ResponseRecorder {
	return f.request(context.Background(), k, "main.test", playURL, spec)
}
func eventuallyPlay(t *testing.T, check func() bool) {
	t.Helper()
	for until := time.Now().Add(4 * time.Second); time.Now().Before(until); {
		if check() {
			return
		}
		time.Sleep(time.Millisecond * 2)
	}
	t.Fatal("playback state did not converge")
}

func TestPlaybackProbeFanOutAndDisconnect(t *testing.T) {
	f := playbackFixture(t, defaultPlayLimits(), true)
	w := f.get("a", "0-1")
	if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[:2]) || w.Header().Get("Set-Cookie") != "" {
		t.Fatal("bad probe")
	}
	eventuallyPlay(t, func() bool { return f.playback.snapshot()["probe_pauses"] == int64(1) })
	var wg sync.WaitGroup
	for i := range 5 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			offset := 200000 + i*3041
			h, path := "main.test", playURL
			if i%2 != 0 {
				h, path = "meta.test", playAlt
			}
			w := f.request(context.Background(), "a", h, path, fmt.Sprintf("%d-%d", offset, offset+99))
			if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[offset:offset+100]) || w.Header().Get("Cache-Control") != "private, no-store" {
				t.Errorf("fan-out %d status %d", i, w.Code)
			}
		}()
	}
	eventuallyPlay(t, func() bool { return f.playback.snapshot()["joins"] == int64(5) })
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	abandoned := make(chan any, 1)
	go func() {
		defer func() { abandoned <- recover() }()
		f.request(ctx, "a", "meta.test", playURL, "-128")
	}()
	eventuallyPlay(t, func() bool { return f.playback.snapshot()["joins"] == int64(6) })
	cancel()
	if v := <-abandoned; v != http.ErrAbortHandler {
		t.Fatalf("expected aborted follower, got %v", v)
	}
	f.unblock()
	wg.Wait()
	w = f.get("a", "-128")
	if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[len(f.data)-128:]) {
		t.Fatal("tail mismatch")
	}
	w = f.get("a", "999999999-")
	if w.Code != 416 || w.Body.Len() != 0 {
		t.Fatal("unsatisfied range")
	}
	s := f.playback.snapshot()
	if f.gets.Load() != 1 || f.heads.Load() != 8 || f.models.Load() != 9 || int64(f.tasks.Load()) != s["task_checks"].(int64) || s["task_checks"].(int64)+s["task_joins"].(int64) != 9 ||
		s["media_gets"] != int64(1) || s["estimated_saved_bytes"] != int64(2+5*200100+10*3041) ||
		s["origin_bytes"] != int64(len(f.data)) || s["served_bytes"] != int64(630) || s["hits"] != int64(2) {
		t.Fatalf("unexpected origin traffic %v", s)
	}
}

func TestPlaybackScopeRevocationAndValidators(t *testing.T) {
	f := playbackFixture(t, defaultPlayLimits(), false)
	for _, k := range []string{"a", "b", "a"} {
		if f.get(k, "-12").Code != 206 {
			t.Fatal("account mode")
		}
	}
	if f.gets.Load() != 2 || f.get("c", "-12").Code != 404 {
		t.Fatal("keys shared media or crossed accounts")
	}
	if err := setMode(context.Background(), f.db, 1, 1, "token"); err != nil {
		t.Fatal(err)
	}
	if f.get("b", "-12").Code != 404 {
		t.Fatal("isolation changed")
	}
	f.revoked.Store(1)
	if f.get("a", "-12").Code != 401 {
		t.Fatal("revoked")
	}
	f.revoked.Store(0)
	f.rev.Add(1)
	w := f.get("a", "-12")
	if w.Code != 206 || w.Header().Get("ETag") != `"v1"` || f.gets.Load() != 3 {
		t.Fatal("stale validator")
	}
	for _, code := range []int32{403, 404, 410, 429, 503} {
		if f.get("a", "-12").Code != 206 {
			t.Fatal("warmup")
		}
		f.headStatus.Store(code)
		w = f.get("a", "-12")
		if w.Code != int(code) || w.Header().Get("Content-Range") != "" {
			t.Fatalf("authorization %d: %d", code, w.Code)
		}
		f.headStatus.Store(0)
	}
	f.get("a", "-12")
	f.taskStatus.Store(404)
	if f.get("a", "-12").Code != 404 {
		t.Fatal("deleted task")
	}
	if _, err := f.db.Exec("delete from video"); err != nil {
		t.Fatal(err)
	}
	if f.get("a", "-12").Code == 206 {
		t.Fatal("lost local ownership")
	}
}

func TestPlaybackBypass(t *testing.T) {
	l := defaultPlayLimits()
	f := playbackFixture(t, l, false)
	f.native.Store(1)
	if f.get("a", "0-1").Code != 206 || f.gets.Load() != 1 || f.playback.snapshot()["entries"] != 0 {
		t.Fatal("native 206")
	}
	if s := f.playback.snapshot(); s["native_206"] != int64(1) || s["direct_bytes"] != int64(2) || s["media_gets"] != int64(1) {
		t.Fatal(s)
	}
	f.native.Store(0)
	if f.get("a", "-12").Code != 206 {
		t.Fatal("warmup")
	}
	w := f.request(context.Background(), "a", "meta.test", playURL, "-12", "Cache-Control", "private, NO-STORE")
	if w.Code != 206 || f.gets.Load() != 3 {
		t.Fatal("no-store")
	}
	w = f.request(context.Background(), "a", "meta.test", playURL, "0-1", "If-Range", `"changed"`)
	if w.Code != 200 || !bytes.Equal(w.Body.Bytes(), f.data) || f.gets.Load() != 4 {
		t.Fatal("If-Range")
	}
	if f.request(context.Background(), "a", "other.test", playURL, "-12").Code != 206 || f.gets.Load() != 5 {
		t.Fatal("unknown host reused session")
	}
	f.playback = nil
	if f.get("a", "-12").Code != 206 || f.gets.Load() != 6 {
		t.Fatal("switch off")
	}
	l.clip = 2048
	g := playbackFixture(t, l, false)
	if g.get("a", "-12").Code != 206 || g.gets.Load() != 1 || g.playback.snapshot()["reserved_bytes"] != int64(0) {
		t.Fatal("oversized")
	}
}

func TestPlaybackProbeTimeoutAndExpiry(t *testing.T) {
	l := defaultPlayLimits()
	l.grace = 65 * time.Millisecond
	l.idle = 110 * time.Millisecond
	f := playbackFixture(t, l, false)
	f.get("a", "0-1")
	eventuallyPlay(t, func() bool {
		return f.playback.snapshot()["abandoned"] == int64(1) && f.playback.snapshot()["reserved_bytes"] == int64(0)
	})
	if f.playback.snapshot()["origin_bytes"] != l.probe {
		t.Fatal("read past probe limit")
	}
	if f.get("a", "-12").Code != 206 || f.gets.Load() != 2 {
		t.Fatal("probe not released")
	}
	eventuallyPlay(t, func() bool { return f.playback.snapshot()["expired"] == int64(1) })
	if f.playback.snapshot()["reserved_bytes"] != int64(0) {
		t.Fatal("idle buffer leaked")
	}
	l.lifetime = 100 * time.Millisecond
	l.idle = time.Minute
	g := playbackFixture(t, l, false)
	g.get("a", "-12")
	eventuallyPlay(t, func() bool { return g.playback.snapshot()["reserved_bytes"] == int64(0) })
}

func TestPlaybackFailedTransfers(t *testing.T) {
	for _, short := range []bool{true, false} {
		l := defaultPlayLimits()
		l.timeout = 250 * time.Millisecond
		f := playbackFixture(t, l, !short)
		if short {
			f.short.Store(1)
		}
		func() {
			defer func() {
				if e := recover(); e != nil && e != http.ErrAbortHandler {
					panic(e)
				}
			}()
			if w := f.get("a", "-12"); w.Code < 500 {
				t.Error("reported a truncated response as complete")
			}
		}()
		eventuallyPlay(t, func() bool { return f.playback.snapshot()["reserved_bytes"] == int64(0) })
		if s := f.playback.snapshot(); s["timeouts"].(int64)+s["errors"].(int64) != 1 {
			t.Fatalf("failure accounting %v", s)
		}
		f.unblock()
		f.short.Store(0)
		if f.get("a", "-12").Body.Len() != 12 || f.gets.Load() != 2 {
			t.Fatal("reused broken session")
		}
	}
}

func TestPlaybackReservationAndStats(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	l := defaultPlayLimits()
	l.total = 48
	p := newPlayPool(ctx, l)
	key := func(user, id int64) playKey {
		return playKey{user: user, token: id, channel: 5, task: "task_private", kind: "video"}
	}
	a, _ := p.acquire(key(1, 7))
	if s, _ := p.acquire(key(1, 8)); s != nil {
		t.Fatal("user budget")
	}
	b, _ := p.acquire(key(2, 9))
	if s, _ := p.acquire(key(3, 10)); s != nil {
		t.Fatal("global concurrency")
	}
	if !a.start(32, http.Header{}, 32) || b.start(17, http.Header{}, 17) {
		t.Fatal("byte reservation")
	}
	b.finish(false)
	b.release()
	a.finish(true)
	a.invalidate("invalidated")
	if p.snapshot()["reserved_bytes"] != int64(32) {
		t.Fatal("released while referenced")
	}
	a.release()
	if p.snapshot()["reserved_bytes"] != int64(0) {
		t.Fatal("release")
	}
	app := app{playback: p}
	for _, local := range []bool{true, false} {
		r := httptest.NewRequest("GET", "http://127.0.0.1:8080/internal/playback", nil)
		if local {
			r.RemoteAddr = "127.0.0.1:4040"
		}
		w := httptest.NewRecorder()
		app.ServeHTTP(w, r)
		if local {
			var stat dict
			if w.Code != 200 || json.Unmarshal(w.Body.Bytes(), &stat) != nil || stat["peak_bytes"] != float64(32) || strings.Contains(w.Body.String(), "private") {
				t.Fatal("stats")
			}
		} else if w.Code != 404 {
			t.Fatal("public statistics")
		}
	}
}

func TestFirstBrowserOpenRange(t *testing.T) {
	for _, test := range []struct {
		name, agent, dest, spec string
		off, limit              bool
	}{
		{"chrome", "Chrome/140.0", "video", "0-", false, true},
		{"media-fetch", "Chrome/140.0", "empty", "0-", false, false},
		{"download", "external-client", "video", "0-", false, false},
		{"disabled", "Chrome/140.0", "video", "0-", true, false},
		{"explicit", "Chrome/140.0", "video", "0-1572863", false, false},
		{"resume", "Chrome/140.0", "video", "32-", false, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			f := playbackFixture(t, defaultPlayLimits(), false)
			f.data = bytes.Repeat(f.data, 2)
			f.playback.noBoost = test.off
			send := func(spec string) *httptest.ResponseRecorder {
				return f.request(context.Background(), "a", "main.test", playURL, spec, "User-Agent", test.agent, "Sec-Fetch-Dest", test.dest)
			}
			got := send(test.spec)
			start, last, _ := videoInterval(test.spec, int64(len(f.data)))
			if test.limit {
				last = (128 << 10) - 1
			}
			if got.Code != 206 || got.Header().Get("Content-Range") != fmt.Sprintf("bytes %d-%d/%d", start, last, len(f.data)) ||
				got.Header().Get("Content-Length") != strconv.Itoa(got.Body.Len()) || !bytes.Equal(got.Body.Bytes(), f.data[start:last+1]) {
				t.Fatal("invalid first range", got.Code, got.Body.Len())
			}
			if test.limit {
				if v := f.playback.snapshot(); v["browser_intros"] != int64(1) || v["origin_bytes"] != int64(128<<10) {
					t.Fatal(v)
				}
				rest := send("131072-")
				if rest.Code != 206 || !bytes.Equal(append(got.Body.Bytes(), rest.Body.Bytes()...), f.data) {
					t.Fatal("incomplete playback")
				}
				if again := send("0-"); !bytes.Equal(again.Body.Bytes(), f.data) {
					t.Fatal("repeated short response")
				}
				if f.gets.Load() != 1 || f.heads.Load() != 2 {
					t.Fatal("unnecessary second origin or missed check")
				}
			}
		})
	}
}
