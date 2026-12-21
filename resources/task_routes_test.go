// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const validTaskRow = `{"task_id":"task_clip","platform":"meta-muse-video","user_id":1,"channel_id":7,"action":"text_to_video","status":"SUCCESS"}`

func channelFixture(t *testing.T, mode, row string) (*probeFixture, *atomic.Int32) {
	t.Helper()
	f := probeFixtureFor(t, mode)
	if _, err := f.db.Exec("insert into sites values(8,'main.test','meta.test')"); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(filepath.Dir(f.file), "channel-8.key"), []byte("wrong-credential-never-use"), 0400); err != nil {
		t.Fatal(err)
	}
	auth := "nap_" + strings.Repeat("A", 43)
	grant := filepath.Join(t.TempDir(), "access.token")
	if err := os.WriteFile(grant, []byte(auth), 0400); err != nil {
		t.Fatal(err)
	}
	f.playback.resolver = newTaskResolver(grant)
	calls := new(atomic.Int32)
	f.lookup = func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		q := r.URL.Query()
		if r.Method != "GET" || len(q) != 3 || q.Get("task_id") != "task_clip" || q.Get("platform") != pluginKey || q.Get("page_size") != "2" || r.Header.Get("Authorization") != "Bearer "+auth || r.Header.Get("Cookie") != "" || r.Header.Get("X-User-ID") != "" {
			t.Error("route or credential leak")
		}
		if row == "denied" {
			w.WriteHeader(403)
			return
		}
		fmt.Fprintf(w, `{"success":true,"data":{"total":1,"items":[%s]}}`, row)
	}
	return f, calls
}

func TestTaskChannelBusyAndIsolation(t *testing.T) {
	f, calls := channelFixture(t, "pause", validTaskRow)
	p := f.playback
	if err := setMode(t.Context(), f.db, 1, 1, "token"); err != nil {
		t.Fatal(err)
	}
	if f.get("b", "0-1").Code != 404 || f.get("c", "0-1").Code != 404 || calls.Load() != 0 {
		t.Fatal("lookup before ownership")
	}
	p.Lock()
	p.fetching[1] = true
	p.Unlock()
	for i := range 8 {
		f.verify(t, f.request(t.Context(), "a", []string{"main.test", "meta.test"}[i%2], playURL, "0-1"))
	}
	p.Lock()
	isolated := p.fetching[1] && len(p.brief) == 0 && p.reserved == 0
	p.Unlock()
	x := p.snapshot()
	if !isolated || calls.Load() != 1 || f.gets.Load() != 0 || f.media.Load() != 8 || x["probe_unknown_channel"] != int64(0) || x["probe_brief"] != int64(8) || x["probe_body_bytes"] != int64(16) || x["probe_resolved_channel"] != int64(1) || x["probe_cached_channel"] != int64(7) {
		t.Fatal("unexpected lookup / stock downloads or slot state", calls.Load(), f.gets.Load(), f.media.Load(), x)
	}
	p.Lock()
	p.brief[1] = true
	p.Unlock()
	if r := f.get("a", "0-1"); r.Code != 503 || r.Header().Get("Retry-After") != "1" || f.gets.Load() != 0 {
		t.Fatal("saturation amplified into stock GET")
	}
	if f.get("b", "0-1").Code != 404 {
		t.Fatal("creator changed by lookup")
	}
}
func TestTaskChannelCompletionAndHistory(t *testing.T) {
	for _, transition := range []bool{true, false} {
		t.Run(fmt.Sprint(transition), func(t *testing.T) {
			f, calls := channelFixture(t, "pause", validTaskRow)
			if transition {
				if _, e := f.db.Exec("update video set status='QUEUED'"); e != nil {
					t.Fatal(e)
				}
				for range 3 {
					f.refresh(t.Context(), "task_clip", []byte(`{"id":"task_clip","model":"muse-video-2.0","status":"completed"}`))
				}
				if len(f.playback.resolver.pending) != 1 {
					t.Fatal("duplicate background request")
				}
			}
			ctx, cancel := context.WithCancel(t.Context())
			done := make(chan struct{})
			go func() { defer close(done); f.runTaskResolver(ctx) }()
			defer func() { cancel(); <-done }()
			for until := time.Now().Add(7 * time.Second); ; time.Sleep(10 * time.Millisecond) {
				var channel, creator int
				if e := f.db.QueryRow("select channel_id,token_id from video where id='task_clip'").Scan(&channel, &creator); e != nil {
					t.Fatal(e)
				}
				if channel == 7 && creator == 7 {
					break
				}
				if time.Now().After(until) {
					t.Fatal("not resolved", f.playback.snapshot())
				}
			}
			f.verify(t, f.get("a", "0-1"))
			f.verify(t, f.request(t.Context(), "a", "meta.test", playURL, "0-1"))
			if f.gets.Load() != 0 || f.media.Load() != 1 || calls.Load() != 1 {
				t.Fatal("unnecessary GET or lookup")
			}
		})
	}
}
func TestTaskChannelRejectsUntrustedRows(t *testing.T) {
	for _, row := range []string{"denied", "", validTaskRow + "," + validTaskRow, strings.Replace(validTaskRow, "clip", "foreign", 1), strings.Replace(validTaskRow, "user_id\":1", "user_id\":2", 1), strings.Replace(validTaskRow, "channel_id\":7", "channel_id\":99", 1), strings.Replace(validTaskRow, "text_to_video", "file", 1), strings.Replace(validTaskRow, "meta-muse", "wrong", 1), strings.Replace(validTaskRow, "SUCCESS", "QUEUED", 1)} {
		f, calls := channelFixture(t, "native", row)
		k := playKey{user: 1, task: "task_clip", kind: "video"}
		for range 2 {
			if f.resolveRoute(t.Context(), k) != 0 {
				t.Fatal("unsafe binding")
			}
		}
		if calls.Load() != 1 || f.media.Load() != 0 {
			t.Fatal("no backoff or tried key")
		}
	}
}
func TestTaskChannelSharesFactOnly(t *testing.T) {
	f, calls := channelFixture(t, "native", validTaskRow)
	var wg sync.WaitGroup
	for range 12 {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if n := f.resolveRoute(t.Context(), playKey{user: 1, task: "task_clip", kind: "video"}); n != 7 {
				t.Errorf("channel %d", n)
			}
		}()
	}
	wg.Wait()
	if calls.Load() != 1 {
		t.Fatal("duplicate metadata probes")
	}
	f.verify(t, f.get("b", "0-1"))
	if err := setMode(t.Context(), f.db, 1, 1, "token"); err != nil {
		t.Fatal(err)
	}
	if f.get("b", "0-1").Code != 404 {
		t.Fatal("cross-Key replay")
	}
	f.revoked.Store(1)
	if f.get("a", "0-1").Code != 401 {
		t.Fatal("revocation ignored")
	}
}

func TestBusyPrefixFollowers(t *testing.T) {
	for _, change := range []bool{false, true} {
		t.Run(fmt.Sprint(change), func(t *testing.T) {
			f, calls := channelFixture(t, "held-native", validTaskRow)
			defer f.unblock()
			p := f.playback
			p.Lock()
			p.fetching[1] = true
			p.Unlock()
			var wg sync.WaitGroup
			for i := range 2 {
				wg.Add(1)
				go func() {
					defer wg.Done()
					w := f.request(t.Context(), "a", []string{"main.test", "meta.test"}[i], playURL, "0-1")
					if i == 1 && change {
						if w.Code != 503 {
							t.Errorf("stale prefix status %d", w.Code)
						}
						return
					}
					if w.Code != 206 || w.Body.Len() != 2 || w.Body.String() != string(f.data[:2]) {
						t.Errorf("bad prefix %d", w.Code)
					}
				}()
				if i == 0 {
					eventuallyPlay(t, func() bool { return f.media.Load() == 1 })
				}
			}
			eventuallyPlay(t, func() bool { return p.snapshot()["probe_reused"] == int64(1) })
			if change {
				f.rev.Add(1)
			}
			f.unblock()
			wg.Wait()
			if calls.Load() != 1 || f.gets.Load() != 0 || f.media.Load() != 1 || f.heads.Load() != 2 {
				t.Error("missing independent check or duplicate GET")
			}
		})
	}
}
