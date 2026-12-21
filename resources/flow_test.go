// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

type stallWriter struct {
	*httptest.ResponseRecorder
	stall bool
	once  sync.Once
}

func (w *stallWriter) Write(b []byte) (int, error) {
	if w.stall && w.Body.Len() > 256<<10 {
		w.once.Do(func() { time.Sleep(1100 * time.Millisecond) })
	}
	return w.ResponseRecorder.Write(b)
}
func TestReadWriteDiagnosis(t *testing.T) {
	for _, want := range []string{"normal", "origin_wait", "downstream_wait", "mixed"} {
		t.Run(want, func(t *testing.T) {
			f := archivedFixture(t)
			f.playback.limits.grace = 2 * time.Second
			slowOrigin := want == "origin_wait" || want == "mixed"
			if slowOrigin {
				f.gate = make(chan struct{})
			}
			pre := f.get("a", "0-1")
			part := f.get("a", "0-131071")
			if pre.Code != 206 || part.Code != 206 || part.Body.Len() != 131072 {
				t.Fatal("first ranges")
			}
			r := httptest.NewRequest("GET", playURL, nil)
			r.Host = "main.test"
			r.Header.Set("Authorization", "Bearer sk-"+strings.Repeat("a", 48))
			r.Header.Set("Range", "bytes=131072-")
			w := &stallWriter{ResponseRecorder: httptest.NewRecorder(), stall: want == "downstream_wait" || want == "mixed"}
			if slowOrigin {
				time.AfterFunc(1100*time.Millisecond, func() { close(f.gate) })
			}
			f.ServeHTTP(w, r)
			rows := f.downloads.summary()["recent"].([]transferReceipt)
			x := rows[0]
			t.Logf("result=%s wait=%d write=%d read=%d pause=%d", x.Diagnosis, x.Wait, x.Write, x.Read, x.Pause)
			if w.Code != 206 || !bytes.Equal(w.Body.Bytes(), f.data[131072:]) || f.gets.Load() != 1 || x.Diagnosis != want || x.Origin == "" || x.Origin != rows[1].Origin || x.Origin != rows[2].Origin || x.Opener != rows[2].ID || x.Opener == x.ID || x.Bytes != int64(len(f.data)) {
				t.Fatal(x)
			}
		})
	}
}
func TestUnknownAndPause(t *testing.T) {
	x := transferReceipt{Elapsed: 4000, Result: "complete"}
	x.Read = 3700
	x.Pause = 3900
	if diagnose(x) != "unknown" {
		t.Fatal("old observations or deliberate pause attributed to reader")
	}
}
func TestHistoryFirstProbe(t *testing.T) {
	f := archivedFixture(t)
	f.playback.vault = f.vault
	g := grant{Created: 50, HistoryAt: 120, Blocked: true, Key: fakeChannelKey}
	f.vault.data.Channels[7] = g
	f.completionTime.Store(110)
	if f.vault.key(7, f.playback.origin.folder) != "" {
		t.Fatal("regular grant open")
	}
	for _, k := range []string{"b", "c"} {
		if f.get(k, "0-1").Code != 404 {
			t.Fatal("cross-key")
		}
	}
	f.verify(t, f.get("a", "0-1"))
	if f.media.Load() != 1 || f.gets.Load() != 0 || f.metadata.Load() != 1 {
		t.Fatal("unexpected stock or official request", f.media.Load(), f.gets.Load())
	}
	f.verify(t, f.request(t.Context(), "a", "meta.test", playURL, "0-1"))
	if f.media.Load() != 1 || f.gets.Load() != 0 {
		t.Fatal("prefix missed")
	}
	rows := f.downloads.summary()["recent"].([]transferReceipt)
	if rows[0].Result != "verified_prefix" || rows[1].Path != "history" || rows[1].Bytes != 2 {
		t.Fatal(rows[:2])
	}
	key := playKey{channel: 7, token: 7, user: 1, kind: "video"}
	if f.validHistory(key, completion{100, 121}, g) || f.validHistory(key, completion{20, 50}, g) || f.validHistory(key, completion{}, g) {
		t.Fatal("outside cutoff")
	}
	f.vault.data.Channels[7] = grant{Created: 50, Key: g.Key, Blocked: true}
	if f.validHistory(key, completion{100, 110}, g) {
		t.Fatal("revoked")
	}
	f.verify(t, f.request(t.Context(), "a", "main.test", playURL, "0-1", "Cache-Control", "no-store"))
	if f.media.Load() != 1 || f.gets.Load() != 1 {
		t.Fatal("revocation did not block independent fetch")
	}
}
func TestPreseedPrefix(t *testing.T) {
	for _, spec := range []string{"0-131071", "0-"} {
		f := archivedFixture(t)
		f.vault.data.Channels[7] = grant{Key: fakeChannelKey, Created: 20}
		if f.get("a", spec).Code != 206 {
			t.Fatal("ordinary read")
		}
		f.stopChannelReads(7)
		f.vault.data.Channels[7] = grant{Key: fakeChannelKey, Created: 20, Blocked: true}
		f.verify(t, f.get("a", "0-1"))
		if f.media.Load() != 0 || f.gets.Load() != 1 || f.playback.snapshot()["archived_prefix_hits"] != int64(1) {
			t.Fatal(spec, "not seeded")
		}
	}
	if !noPrefix(http.Header{"Cache-Control": {"private, NO-STORE"}}) {
		t.Fatal("cache prohibition")
	}
}
