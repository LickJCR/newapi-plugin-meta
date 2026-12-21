// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"crypto/x509"
	"fmt"
	"net"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

const probeName = "video_example"
const fakeChannelKey = "offline-fixture-channel-7"
const disposition = `attachment; filename="video_example.mp4"`
const cdnSample = "https://media.fbcdn.net/example?fixture=local"

type probeFixture struct {
	*playTest
	metadata, cdn, media, sent atomic.Int64
	file                       string
}

func probeFixtureFor(t *testing.T, mode string) *probeFixture {
	t.Helper()
	l := defaultPlayLimits()
	if mode == "pause" {
		l.grace = 250 * time.Millisecond
	}
	f := &probeFixture{playTest: playbackFixture(t, l, mode == "held-native")}
	if strings.HasPrefix(mode, "slow") {
		f.data = bytes.Repeat(f.data, 4)
	}
	f.disposition.Store(disposition)
	if _, e := f.db.Exec("insert into sites values(7,'main.test','meta.test')"); e != nil {
		t.Fatal(e)
	}
	ts := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.Header.Get("Cookie") != "" || r.Header.Get("X-User-ID") != "" || r.Header.Get("Accept-Encoding") != "identity" {
			t.Error("unexpected input")
		}
		switch r.Host {
		case "api.meta.ai":
			if r.Header.Get("Authorization") != "Bearer "+fakeChannelKey || r.URL.RawQuery != "" {
				t.Error("wrong origin credentials")
			}
			if r.URL.Path == "/v1/videos/"+probeName {
				f.metadata.Add(1)
				if r.Header.Get("Range") != "" {
					t.Error("unexpected metadata Range")
				}
				if mode == "denied" {
					w.WriteHeader(403)
					return
				}
				target := ""
				if strings.HasPrefix(mode, "cdn") {
					target = cdnSample
				}
				if mode == "untrusted" {
					target = "https://127.0.0.1/?test=bad"
				}
				id := probeName
				if mode == "mismatch" {
					id = "video_other"
				}
				fmt.Fprintf(w, `{"id":%q,"model":"muse-video-2.0","status":"completed","data":{"url":%q}}`, id, target)
				return
			}
			if r.URL.Path != "/v1/videos/"+probeName+"/content" {
				t.Error("unexpected endpoint")
			}
			f.media.Add(1)
			if mode == "held-native" {
				select {
				case <-f.gate:
				case <-r.Context().Done():
					return
				}
			}
		case "media.fbcdn.net":
			if r.Header.Get("Authorization") != "" || r.URL.RawQuery != "fixture=local" {
				t.Error("credential or query error")
			}
			f.cdn.Add(1)
			if mode == "cdn-redirect" {
				http.Redirect(w, r, "https://example.org/", 302)
				return
			}
			if mode == "cdn-denied" {
				w.WriteHeader(403)
				return
			}
		default:
			t.Error("bad host")
		}
		fast := strings.HasPrefix(mode, "slow") && f.media.Load() == 2
		if fast && r.Header.Get("Range") != "" || !fast && r.Header.Get("Range") != "bytes=0-1" {
			t.Error("wrong range")
		}
		h := w.Header()
		h.Set("ETag", `"v0"`)
		h.Set("Content-Type", "video/mp4")
		h.Set("Set-Cookie", "must-not-leak")
		if mode == "version" {
			h.Set("ETag", `"v1"`)
		}
		if mode == "compressed" {
			h.Set("Content-Encoding", "gzip")
		}
		if mode == "bad-size" {
			h.Set("Content-Length", "2")
			w.Write(f.data[:2])
			return
		}
		if mode == "cdn-native" || mode == "native" || mode == "held-native" || mode == "wrong-range" {
			cr := "bytes 0-1/"
			if mode == "wrong-range" {
				cr = "bytes 1-2/"
			}
			h.Set("Content-Range", cr+strconv.Itoa(len(f.data)))
			h.Set("Content-Length", "2")
			w.WriteHeader(206)
			w.Write(f.data[:2])
			return
		}
		h.Set("Content-Length", strconv.Itoa(len(f.data)))
		if mode == "short" {
			w.Write(f.data[:1])
			return
		}
		for i := 0; i < len(f.data); i += 16384 {
			if i == 32768 && strings.HasPrefix(mode, "slow") && !fast {
				w.(http.Flusher).Flush()
				time.Sleep(100 * time.Millisecond)
			}
			part := f.data[i:min(i+16384, len(f.data))]
			if i == 0 && fast && mode == "slow-changed" {
				part = bytes.Clone(part)
				part[0] ^= 1
			}
			n, e := w.Write(part)
			f.sent.Add(int64(n))
			if e != nil {
				return
			}
		}
	}))
	ts.EnableHTTP2 = mode != "http1"
	ts.StartTLS()
	o, err := newProbeOrigin(f.playback, "direct")
	if err != nil {
		t.Fatal(err)
	}
	o.folder = t.TempDir()
	f.file = filepath.Join(o.folder, "channel-7.key")
	if e := os.WriteFile(f.file, []byte(fakeChannelKey), 0400); e != nil {
		t.Fatal(e)
	}
	roots := x509.NewCertPool()
	roots.AddCert(ts.Certificate())
	o.transport.TLSClientConfig.RootCAs = roots
	o.transport.TLSClientConfig.ServerName = "example.com"
	o.transport.DialContext = func(ctx context.Context, n, addr string) (net.Conn, error) {
		c, e := new(net.Dialer).DialContext(ctx, "tcp", ts.Listener.Addr().String())
		if e != nil {
			return nil, e
		}
		return probeConn{c, f.playback}, nil
	}
	f.playback.origin = o
	t.Cleanup(func() {
		f.playback.Lock()
		for _, s := range f.playback.sessions {
			s.retireLocked(true)
		}
		f.playback.Unlock()
		o.close()
		ts.Close()
	})
	return f
}
func (f *probeFixture) verify(t *testing.T, w *httptest.ResponseRecorder) {
	t.Helper()
	if w.Code != 206 || w.Header().Get("Content-Range") != "bytes 0-1/"+strconv.Itoa(len(f.data)) ||
		w.Header().Get("Content-Length") != "2" || !bytes.Equal(w.Body.Bytes(), f.data[:2]) ||
		w.Header().Get("Set-Cookie") != "" || w.Header().Get("Content-Disposition") != "" ||
		!strings.Contains(w.Header().Get("Cache-Control"), "no-store") {
		t.Fatalf("bad probe %d %d", w.Code, w.Body.Len())
	}
}
func TestProbeOrigin(t *testing.T) {
	for _, mode := range []string{"pause", "http1", "native", "cdn-native", "cdn-redirect", "untrusted", "no-store"} {
		t.Run(mode, func(t *testing.T) {
			f := probeFixtureFor(t, mode)
			var w *httptest.ResponseRecorder
			if mode == "no-store" {
				w = f.request(context.Background(), "a", "meta.test", playURL, "0-1", "Cache-Control", "no-store")
			} else {
				w = f.get("a", "0-1")
			}
			f.verify(t, w)
			if mode == "pause" {
				time.Sleep(65 * time.Millisecond)
				if n := f.sent.Load(); n == 0 || n > 64<<10 {
					t.Errorf("HTTP/2 flow control wrote %d", n)
				}
				f.playback.Lock()
				for _, s := range f.playback.sessions {
					if len(s.data) != 2 {
						t.Error("probe allocated the whole clip")
					}
				}
				f.playback.Unlock()
			}
			if mode == "cdn-redirect" {
				f.playback.Lock()
				for _, s := range f.playback.sessions {
					s.retireLocked(true)
				}
				f.playback.Unlock()
			}
			if mode == "untrusted" {
				f.playback.Lock()
				for _, s := range f.playback.sessions {
					s.retireLocked(true)
				}
				f.playback.Unlock()
			}
			eventuallyPlay(t, func() bool { return f.playback.snapshot()["loading"] == 0 })
			v := f.playback.snapshot()
			if f.heads.Load() != 1 || f.gets.Load() != 0 || f.metadata.Load() != 1 || v["probe_body_bytes"] != int64(2) || v["reserved_bytes"] != int64(0) || v["errors"] != int64(0) {
				t.Fatal(v)
			}
			if (mode == "pause" || mode == "http1" || mode == "no-store") && v["probe_stops"] != int64(1) {
				t.Fatal(v)
			}
			if mode == "cdn-native" && (f.media.Load() != 0 || f.cdn.Load() != 1) {
				t.Error("CDN not preferred")
			}
			if mode == "cdn-redirect" && (f.media.Load() != 1 || f.cdn.Load() != 1) {
				t.Error("not using authenticated origin after unsupported CDN")
			}
			if mode == "untrusted" && (f.media.Load() != 1 || f.cdn.Load() != 0) {
				t.Error("used unsafe URL")
			}
		})
	}
}
func TestProbeResume(t *testing.T) {
	for _, mode := range []string{"range", "full", "cdn-full"} {
		t.Run(mode, func(t *testing.T) {
			f := probeFixtureFor(t, mode)
			f.verify(t, f.get("a", "0-1"))
			f.verify(t, f.request(context.Background(), "a", "meta.test", playAlt, "0-1"))
			if mode == "full" {
				r := httptest.NewRequest("GET", playURL, nil)
				r.Host = "meta.test"
				r.Header.Set("Authorization", "Bearer sk-"+strings.Repeat("a", 48))
				w := httptest.NewRecorder()
				f.ServeHTTP(w, r)
				if w.Code != 200 || w.Header().Get("Content-Range") != "" || !bytes.Equal(w.Body.Bytes(), f.data) {
					t.Fatal("full handoff")
				}
			} else {
				w := f.request(context.Background(), "a", "meta.test", playURL, "-111")
				if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[len(f.data)-111:]) {
					t.Fatal("seek mismatch")
				}
			}
			v := f.playback.snapshot()
			if f.heads.Load() != 3 || f.gets.Load() != 0 || f.media.Load()+f.cdn.Load() != 1 || v["probe_resumes"] != int64(1) || v["probe_body_bytes"] != int64(len(f.data)) {
				t.Fatal(v)
			}
		})
	}
}
func TestProbeFailureIsolation(t *testing.T) {
	for _, mode := range []string{"wrong-range", "bad-size", "version", "compressed", "short", "mismatch", "denied", "cdn-denied", "revoked", "expired"} {
		t.Run(mode, func(t *testing.T) {
			f := probeFixtureFor(t, mode)
			if mode == "revoked" {
				f.revoked.Store(1)
			}
			if mode == "expired" {
				f.headStatus.Store(410)
			}
			w := f.get("a", "0-1")
			if w.Code < 400 || w.Header().Get("Content-Range") != "" || f.gets.Load() != 0 || strings.Contains(w.Body.String(), fakeChannelKey) {
				t.Fatalf("bad failure %d", w.Code)
			}
			if (mode == "revoked" || mode == "expired") && f.metadata.Load() != 0 {
				t.Fatal("contacted upstream on denial")
			}
			if (mode == "mismatch" || mode == "denied" || mode == "cdn-denied") && f.media.Load() != 0 {
				t.Fatal("retried denied origin")
			}
		})
	}
	f := probeFixtureFor(t, "pause")
	if f.get("c", "0-1").Code != 404 || f.metadata.Load() != 0 {
		t.Fatal("wrong owner")
	}
	f.verify(t, f.get("a", "0-1"))
	f.headStatus.Store(403)
	if f.get("a", "-14").Code != 403 || f.gets.Load() != 0 {
		t.Fatal("served revoked session")
	}
}
func TestProbeDifferentIdentity(t *testing.T) {
	f := probeFixtureFor(t, "changed")
	f.verify(t, f.get("a", "0-1"))
	f.disposition.Store(`attachment; filename="video_rotated.mp4"`)
	if f.get("a", "21-25").Code != 206 || f.gets.Load() != 1 || f.playback.snapshot()["invalidated"] != int64(1) {
		t.Fatal("stale representation")
	}
}

func TestProbeConcurrentReaders(t *testing.T) {
	f := probeFixtureFor(t, "multi")
	replies := make(chan *httptest.ResponseRecorder, 8)
	for range 8 {
		go func() { replies <- f.get("a", "0-1") }()
	}
	for range 8 {
		f.verify(t, <-replies)
	}
	if f.metadata.Load() != 1 || f.media.Load() != 1 || f.heads.Load() != 8 || f.gets.Load() != 0 {
		t.Fatal(f.playback.snapshot())
	}
	if w := f.get("a", "0-"); w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data) {
		t.Fatal("resume failed")
	}
	f.verify(t, f.get("b", "0-1"))
	if f.media.Load() != 2 {
		t.Fatal("another key shared stream")
	}
}

func TestProbeSafeFallback(t *testing.T) {
	for _, mode := range []string{"permissions", "symlink", "no-id", "ambiguous", "missing-key", "different-channel", "metadata-down"} {
		t.Run(mode, func(t *testing.T) {
			f := probeFixtureFor(t, mode)
			var err error
			switch mode {
			case "permissions":
				err = os.Chmod(f.file, 0644)
			case "symlink":
				if err = os.Rename(f.file, f.file+".other"); err == nil {
					err = os.Symlink(f.file+".other", f.file)
				}
			case "no-id":
				f.disposition.Store("attachment; filename=../../video_bad.mp4")
			case "ambiguous":
				_, err = f.db.Exec("insert into sites values(8,'main.test','meta.test')")
			case "missing-key":
				err = os.Remove(f.file)
			case "different-channel":
				_, err = f.db.Exec("insert into sites values(8,'main.test','meta.test'); update video set channel_id=8")
			case "metadata-down":
				f.playback.origin.transport.DialContext = func(context.Context, string, string) (net.Conn, error) { return nil, net.ErrClosed }
			}
			if err != nil {
				t.Fatal(err)
			}
			w := f.get("a", "0-1")
			if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[:2]) || f.media.Load() != 0 || f.gets.Load() != 1 || f.playback.snapshot()["probe_fallbacks"] != int64(1) {
				t.Fatal(f.playback.snapshot())
			}
		})
	}
}
func TestProbeTargets(t *testing.T) {
	for _, v := range []string{"https://foo.fbcdn.net.example.com/?v=1", "https://127.0.0.1/?x=1", "https://demo.fbcdn.net:444/?x=1", "http://foo.fbcdn.net/?q=a", "https://user@demo.fbcdn.net/?x=1", "https://api.meta.ai/v1/videos/1/content", "https://file.fbcdn.net/test"} {
		if signedMediaURL(v) {
			t.Fatal("unsafe target")
		}
	}
	for _, ip := range []string{"127.0.0.1", "::1", "::ffff:10.2.3.4", "100.64.1.1", "169.254.169.254", "fd00::1", "fe80::1", "2001:db8::1"} {
		if publicMediaIP(netip.MustParseAddr(ip)) {
			t.Fatal(ip)
		}
	}
}
