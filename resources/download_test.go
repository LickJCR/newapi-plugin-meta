// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func archivedFixture(t *testing.T) *probeFixture {
	f := probeFixtureFor(t, "pause")
	f.vault = &vault{data: grants{Channels: map[int64]grant{7: {Blocked: true}}}}
	if _, err := f.db.Exec("update video set channel_id=7 where id='task_clip'"); err != nil {
		t.Fatal(err)
	}
	if err := setMode(t.Context(), f.db, 1, 1, "token"); err != nil {
		t.Fatal(err)
	}
	return f
}
func TestArchivedPrefixIsolation(t *testing.T) {
	f := archivedFixture(t)
	p := f.playback
	a := f.request(t.Context(), "a", "main.test", playURL, "0-1", downloadHeader, "forged")
	if a.Code != 206 || a.Body.Len() != 2 || len(a.Header().Get(downloadHeader)) != 32 {
		t.Fatal(a.Code)
	}
	idle := func() { eventuallyPlay(t, func() bool { return p.snapshot()["entries"] == 0 }) }
	idle()
	if f.get("b", "0-1").Code != 404 || f.get("c", "0-1").Code != 404 {
		t.Fatal("key isolation")
	}
	f.revoked.Store(1)
	if f.get("a", "0-1").Code != 401 {
		t.Fatal("revoked")
	}
	f.revoked.Store(0)
	f.taskStatus.Store(410)
	if f.get("a", "0-1").Code != 410 {
		t.Fatal("expired")
	}
	f.taskStatus.Store(0)
	f.headStatus.Store(403)
	if f.get("a", "0-1").Code != 403 {
		t.Fatal("head permission")
	}
	f.headStatus.Store(0)
	b := f.request(t.Context(), "a", "meta.test", playURL, "0-1")
	f.verify(t, b)
	if a.Header().Get(downloadHeader) == b.Header().Get(downloadHeader) || f.gets.Load() != 1 || f.media.Load() != 0 || p.snapshot()["archived_prefix_hits"] != int64(1) {
		t.Fatal("cache not limited to archived identity", p.snapshot())
	}
	f.rev.Add(1)
	if f.get("a", "0-1").Code != 206 || f.gets.Load() != 2 {
		t.Fatal("ETag change not honored")
	}
	idle()
	p.Lock()
	for k, x := range p.prefixes {
		x.expires = time.Now().Add(-time.Second)
		p.prefixes[k] = x
	}
	p.Unlock()
	if f.get("a", "0-1").Code != 206 || f.gets.Load() != 3 {
		t.Fatal("TTL")
	}
	if f.request(t.Context(), "a", "main.test", playURL, "0-1", "Cache-Control", "no-store").Code != 206 || f.gets.Load() != 4 {
		t.Fatal("no-store reused")
	}
	data, _ := json.Marshal(f.downloads.summary())
	for _, bad := range []string{"task_clip", "Bearer", "forged", "main.test", "video_example", "http://"} {
		if strings.Contains(string(data), bad) {
			t.Fatal("receipt contained metadata")
		}
	}
}
func TestTransferReceipts(t *testing.T) {
	a := new(app)
	for _, tt := range []struct {
		status int
		n      int
		err    error
		want   string
	}{{206, 1, nil, "short_body"}, {206, 2, nil, "probe_range_satisfied"}, {200, 1, io.ErrUnexpectedEOF, "upstream_short"}, {503, 0, context.DeadlineExceeded, "upstream_timeout"}, {404, 0, nil, "rejected"}} {
		r := httptest.NewRequest("GET", "/v1/videos/task_x/content", nil)
		r.Header.Set("Range", "bytes=0-1")
		r.Header.Set(downloadHeader, "untrusted")
		w, r := a.observeDownload(httptest.NewRecorder(), r)
		out := httptest.NewRequest("GET", r.URL.Path, nil)
		downstream(r, out)
		if out.Header.Get(downloadHeader) != w.receipt.ID {
			t.Fatal("missing internal correlation")
		}
		out.URL.Path = "/v1/models"
		downstream(r, out)
		if out.Header.Get(downloadHeader) != "" {
			t.Fatal("unrelated trace propagation")
		}
		trackSource(w, 200, tt.err)
		w.cut = true
		w.Header().Set("Content-Length", "2")
		w.WriteHeader(tt.status)
		w.Write(make([]byte, tt.n))
		w.finish(r, &a.downloads)
		if a.downloads.summary()["recent"].([]transferReceipt)[0].Result != tt.want {
			t.Fatal(tt.want)
		}
	}
	for i := 0; i < 135; i++ {
		a.downloads.add(transferReceipt{Result: "complete"})
	}
	if len(a.downloads.summary()["recent"].([]transferReceipt)) != 128 {
		t.Fatal("unbounded")
	}
}
func TestDownloadInterval(t *testing.T) {
	res := &http.Response{Header: make(http.Header), ContentLength: 2}
	for _, test := range []struct {
		v, s string
		ok   bool
	}{{"bytes 0-1/9", "0-1", true}, {"bytes 7-8/9", "-2", true}, {"bytes 7-8/9", "7-", true}, {"bytes 2-3/9", "0-1", false}, {"bytes 0-1/1", "0-1", false}, {"bytes 0-1/9x", "0-1", false}, {"bytes 0-4/9", "0-4", false}} {
		res.Header.Set("Content-Range", test.v)
		if validPartial(res, test.s) != test.ok {
			t.Fatal(test)
		}
	}
	for _, tag := range []string{"", "W/\"v1\"", "unquoted"} {
		h := make(http.Header)
		h.Set("ETag", tag)
		if _, ok := originalRevision(h, 99, completion{}); ok {
			t.Fatal("weak identity")
		}
	}
}

func TestArchivedStockWithoutValidators(t *testing.T) {
	for _, busy := range []bool{false, true} {
		name := "regular"
		if busy {
			name = "busy"
		}
		t.Run(name, func(t *testing.T) {
			f := archivedFixture(t)
			f.untagged.Store(true)
			f.completionTime.Store(112)
			f.disposition.Store(`attachment; filename="video_0123456789abcdefghijklmn.mp4"`)
			p := f.playback
			if busy {
				p.limits.streams = 0
			}
			first := f.get("a", "0-1")
			if first.Code != 206 || first.Body.Len() != 2 || p.snapshot()["archived_prefix_saved"] != int64(1) {
				t.Fatal(first.Code, p.snapshot())
			}
			idle := func() { eventuallyPlay(t, func() bool { return p.snapshot()["entries"] == 0 }) }
			idle()
			if f.get("b", "0-1").Code != 404 {
				t.Fatal("other key could read archived video")
			}
			f.verify(t, f.request(t.Context(), "a", "meta.test", playURL, "0-1"))
			if f.gets.Load() != 1 || p.snapshot()["archived_prefix_hits"] != int64(1) || f.media.Load() != 0 {
				t.Fatal("missing verified hit", p.snapshot())
			}
			f.completionTime.Add(1)
			if f.get("a", "0-1").Code != 206 || f.gets.Load() != 2 {
				t.Fatal("completion changed")
			}
			idle()
			f.disposition.Store(`attachment; filename="video_0123456789abcdefghijklmZ.mp4"`)
			if f.get("a", "0-1").Code != 206 || f.gets.Load() != 3 {
				t.Fatal("file identifier changed")
			}
			idle()
			f.completionTime.Store(0)
			if f.get("a", "0-1").Code != 206 || f.gets.Load() != 4 {
				t.Fatal("stamp absent")
			}
			idle()
			if f.get("a", "0-1").Code != 206 || f.gets.Load() != 5 {
				t.Fatal("missing validator was reused")
			}
		})
	}
}

func TestArchivedWeakIdentity(t *testing.T) {
	h := http.Header{"Content-Type": {"video/mp4"}, "Content-Disposition": {`attachment; filename="video_0123456789abcdefghijklmn.mp4"`}}
	for _, stamp := range []completion{{}, {8, 7}, {0, 9}} {
		if _, ok := originalRevision(h, 4096, stamp); ok {
			t.Fatal("invalid task timestamps")
		}
	}
	for k, v := range map[string]string{"Content-Disposition": disposition, "Content-Type": "application/octet-stream", "Last-Modified": "invalid", "ETag": `W/"weak"`} {
		candidate := h.Clone()
		candidate.Set(k, v)
		if _, ok := originalRevision(candidate, 4096, completion{1, 2}); ok {
			t.Fatal("insufficient revision", k)
		}
	}
}
