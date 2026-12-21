// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func fakeRoute(id int64, address string) siteRow {
	encoded, _ := json.Marshal(dict{"task_plugin_key": pluginKey, "proxy": address})
	return siteRow{ID: id, Type: 61, Status: 1, BaseURL: "https://api.meta.ai", Setting: string(encoded)}
}
func TestProxyPolicy(t *testing.T) {
	for _, raw := range []string{"https://example.org", "socks5://example.org", "socks5h://127.0.0.1:1", "socks5h://[::1]", "socks5h://10.0.0.1", "socks5h://[::ffff:127.0.0.1]", "socks5h://example.org:65536", "socks5h://user%0A:p@example.org", "socks5h://example.org/path", "socks5h://example.org?x", "socks5h://example.org#", "socks5h://:1080"} {
		if _, err := proxyAddress(raw); err == nil {
			t.Fatal("unsafe proxy accepted")
		}
	}
	p := newPlayPool(t.Context(), defaultPlayLimits())
	table := &routeTable{mode: "inherit", pool: p}
	empty := fakeRoute(7, "")
	if o, err := table.client(7, empty); err != nil || o != nil {
		t.Fatal("no direct authorization")
	}
	table.mode = "inherit-ipv6"
	if o, err := table.client(7, empty); err != nil || o == nil || o.viaProxy {
		t.Fatal("explicit IPv6 policy not honored")
	} else {
		o.close()
	}
	empty.Setting = `{"task_plugin_key":"meta-muse-video"}`
	if o, err := table.client(7, empty); err != nil || o != nil {
		t.Fatal("absent field allowed direct access")
	}
	for _, mutate := range []func(*siteRow){
		func(s *siteRow) { s.ID++ }, func(s *siteRow) { s.Status = 2 }, func(s *siteRow) { s.Type = 1 }, func(s *siteRow) { s.BaseURL = "https://api.meta.ai.invalid" }, func(s *siteRow) { s.Setting = `{"task_plugin_key":"other"}` },
	} {
		row := fakeRoute(7, "")
		mutate(&row)
		if _, err := table.client(7, row); err == nil {
			t.Fatal("invalid channel")
		}
	}
}
func TestChannelIsolationRefresh(t *testing.T) {
	folder := t.TempDir()
	auth := filepath.Join(folder, "access.token")
	token := "nap_" + strings.Repeat("a", 43)
	for _, n := range []string{"channel-7.key", "channel-8.key", "access.token"} {
		val := fakeChannelKey
		if n == "access.token" {
			val = token
		}
		if err := os.WriteFile(filepath.Join(folder, n), []byte(val), 0400); err != nil {
			t.Fatal(err)
		}
	}
	var phase atomic.Int32
	a, _ := bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer "+token || r.Method != "GET" || r.Header.Get("Cookie") != "" {
			t.Error("untrusted management credential")
		}
		var record any
		switch r.URL.Path {
		case "/api/channel/7":
			if phase.Load() == 2 {
				w.WriteHeader(401)
				return
			}
			record = fakeRoute(7, fmt.Sprintf("socks5h://test:fixture%d@proxy.example:1080", phase.Load()))
		case "/api/channel/8":
			record = fakeRoute(8, "socks5h://test:other@proxy.example:1080")
		case "/api/task":
			if r.URL.Query().Get("task_id") != "task_clip" || r.URL.Query().Get("platform") != pluginKey {
				t.Error("unscoped job lookup")
			}
			record = dict{"items": []dict{{"task_id": "task_clip", "action": "text_to_video", "status": "SUCCESS", "user_id": 1, "platform": pluginKey, "channel_id": 7}}, "total": 1}
		default:
			t.Error("unrelated route")
		}
		json.NewEncoder(w).Encode(dict{"success": true, "data": record})
	})
	ctx := t.Context()
	p := newPlayPool(ctx, defaultPlayLimits())
	a.playback = p
	rt := &routeTable{mode: "inherit", pool: p, folder: folder, authFile: auth}
	p.routes = rt
	p.resolver = newTaskResolver(auth)
	if err := rt.refresh(ctx, a, "ignored"); err != nil {
		t.Fatal(err)
	}
	x, y := rt.lookup(7), rt.lookup(8)
	if x == nil || y == nil || x == y || x.fingerprint == y.fingerprint {
		t.Fatal("shared proxy")
	}
	if _, err := a.db.Exec("insert into sites values (0,'main.test','meta.test'),(7,'main.test','meta.test'); insert into video(id,owner_id,token_id,created_at,status) values ('task_clip',1,6,1,'SUCCESS')"); err != nil {
		t.Fatal(err)
	}
	if a.resolveRoute(ctx, playKey{user: 2, task: "task_clip"}) != 0 || a.resolveRoute(ctx, playKey{user: 1, task: "task_clip"}) != 7 {
		t.Fatal("incorrect owner")
	}
	if err := rt.refresh(ctx, a, ""); err != nil || x != rt.lookup(7) {
		t.Fatal("unnecessary reconnection")
	}
	clip, _ := p.acquire(playKey{user: 1, task: "task_clip", channel: 7})
	defer clip.release()
	phase.Store(1)
	if err := rt.refresh(ctx, a, ""); err != nil || !x.retired.Load() || y != rt.lookup(8) || x == rt.lookup(7) || !clip.failedOnce() {
		t.Fatal("proxy change not isolated")
	}
	clip.finish(false)
	phase.Store(2)
	if err := rt.refresh(ctx, a, ""); err == nil || rt.lookup(7) != nil || rt.lookup(8) != y {
		t.Fatal("revocation failed")
	}
	rt.publish(map[int64]*probeOrigin{8: y}, time.Now().Add(-3*refreshInterval))
	if _, ready := rt.state(8); ready {
		t.Fatal("stale proxy")
	}
	if err := os.Chmod(auth, 0644); err != nil {
		t.Fatal(err)
	}
	if err := rt.refresh(ctx, a, ""); err == nil || !y.retired.Load() {
		t.Fatal("credential policy")
	}
	phase.Store(0)
	rt.mode = "manual"
	if err := rt.refresh(ctx, a, token); err != nil || !rt.deadline.IsZero() {
		t.Fatal("manual sync")
	}
	rt.publish(nil, time.Time{})
	d, _ := json.Marshal(p.snapshot())
	for _, s := range []string{token, "proxy.example", "fixture", "task_clip"} {
		if bytes.Contains(d, []byte(s)) {
			t.Fatal("sensitive telemetry")
		}
	}
}
func TestSOCKSProxyDNSAndReject(t *testing.T) {
	p := newPlayPool(t.Context(), defaultPlayLimits())
	rt := &routeTable{mode: "inherit", pool: p}
	o, err := rt.client(1, fakeRoute(1, "socks5h://user:p%40ss@proxy.example:1080"))
	if err != nil {
		t.Fatal(err)
	}
	defer o.close()
	var count atomic.Int32
	done := make(chan bool, 1)
	o.transport.DialContext = func(ctx context.Context, network, addr string) (net.Conn, error) {
		count.Add(1)
		if addr != "proxy.example:1080" {
			t.Error("direct request")
			return nil, invalidRoute
		}
		a, b := net.Pipe()
		go func() {
			defer b.Close()
			b.SetDeadline(time.Now().Add(3 * time.Second))
			want := func(s string) bool {
				v := make([]byte, len(s))
				_, e := io.ReadFull(b, v)
				return e == nil && string(v) == s
			}
			ok := want("\x05\x02\x00\x02")
			b.Write([]byte{5, 2})
			ok = want("\x01\x04user\x04p@ss") && ok
			b.Write([]byte{1, 0})
			ok = want("\x05\x01\x00\x03\x0bapi.meta.ai\x01\xbb") && ok
			b.Write([]byte{5, 2, 0, 1, 0, 0, 0, 0, 0, 0})
			done <- ok
		}()
		return a, nil
	}
	if _, err = o.request(t.Context(), probeName, fakeChannelKey, "", false); err == nil || count.Load() != 1 || !<-done {
		t.Fatal("remote DNS or proxy refusal")
	}
	if _, err = o.request(t.Context(), probeName, "", cdnSample, true); err == nil || count.Load() != 1 {
		t.Fatal("CDN via restricted proxy")
	}
}
func TestMissingRouteFailsClosed(t *testing.T) {
	f := probeFixtureFor(t, "pause")
	f.playback.routes = &routeTable{mode: "inherit", pool: f.playback}
	if _, err := f.db.Exec("update video set channel_id=7"); err != nil {
		t.Fatal(err)
	}
	if f.get("a", "0-1").Code != 503 || f.gets.Load() != 0 || f.media.Load() != 0 {
		t.Fatal("unauthorized origin fallback")
	}
}
func TestAdaptiveWindow(t *testing.T) {
	for _, mode := range []string{"slow", "slow-changed", "slow-disabled", "slow-rotated"} {
		t.Run(mode, func(t *testing.T) {
			f := probeFixtureFor(t, mode)
			f.playback.noBoost = mode == "slow-disabled"
			f.verify(t, f.get("a", "0-1"))
			if f.playback.snapshot()["prefetch"] != int64(0) {
				t.Fatal("eager read")
			}
			if mode == "slow-rotated" {
				if err := os.Remove(f.file); err != nil {
					t.Fatal(err)
				}
			}
			if mode == "slow-changed" || mode == "slow-rotated" {
				defer func() {
					if recover() != http.ErrAbortHandler || f.playback.snapshot()["boost_errors"] != int64(1) {
						t.Error("unsafe representation switch")
					}
				}()
				f.get("a", "-1024")
				t.Fatal("unexpected success")
			}
			w := f.get("a", "-1024")
			if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[len(f.data)-1024:]) {
				t.Fatal("wrong tail")
			}
			v := f.playback.snapshot()
			if mode == "slow" && (v["boosts"] != int64(1) || f.media.Load() != 2 || v["boost_replayed_bytes"].(int64) > 262144) {
				t.Fatal(v)
			}
			if mode == "slow-disabled" && (f.media.Load() != 1 || v["boosts"] != int64(0)) {
				t.Fatal("boost not disabled")
			}
			if len(v["timing_ms"].(dict)) < 5 {
				t.Fatal("missing timings")
			}
		})
	}
}
func TestMetadataThenContiguousRead(t *testing.T) {
	f := probeFixtureFor(t, "pause")
	f.verify(t, f.get("a", "0-1"))
	if w := f.get("a", "2-63"); !bytes.Equal(w.Body.Bytes(), f.data[2:64]) {
		t.Fatal("metadata")
	}
	if v := f.playback.snapshot(); v["prefetch"] != int64(0) || v["origin_bytes"] != int64(64) {
		t.Fatal(v)
	}
	if w := f.get("a", "64-32831"); !bytes.Equal(w.Body.Bytes(), f.data[64:32832]) {
		t.Fatal("continuation")
	}
	eventuallyPlay(t, func() bool { return f.playback.snapshot()["loading"] == 0 })
	if f.playback.snapshot()["prefetch_continuations"] != int64(1) {
		t.Fatal("continuous playback")
	}
}
func TestTimingWindow(t *testing.T) {
	var s stageSamples
	for i := 0; i < 240; i++ {
		s.samples[i%len(s.samples)] = int64(i * 1000)
		s.count++
	}
	v := s.summary()
	if v["p95"] != float64(233) || v["p50"] != float64(175) || v["last"] != float64(239) {
		t.Fatal(v)
	}
}
