// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestPacedSeekStopsOnlyItsOwnResponse(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, data := fixtureReplica(t, f, v)
	cfg := v.cfg
	cfg.Tuning = seekTuning{Trace: true, CheckSeconds: 1, ReadyLinks: true}
	if err := v.save(1, 0, cfg); err != nil {
		t.Fatal(err)
	}
	v.Lock()
	for _, e := range v.entries {
		e.points = []seekPoint{{pos: 8000, through: 20700}, {pos: 400000, through: 470000}, {pos: 1800000, through: 1900000}, {pos: 2200000, through: 2300000}}
	}
	v.Unlock()
	first := pvReq(f, path, "a", "400000-", "GET", "", true)
	if first.Code != 206 || len(first.Header().Get("X-Meta-Trace")) != 16 {
		t.Fatal("missing receipt")
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	req := httptest.NewRequest("GET", path, nil).WithContext(ctx)
	req.Host = "main.test"
	for name, val := range map[string]string{"Authorization": "Bearer sk-" + strings.Repeat("a", 48), "Sec-Fetch-Dest": "video", "User-Agent": "Chrome/140", "Range": "bytes=1800000-"} {
		req.Header.Set(name, val)
	}
	w := &flushSignal{httptest.NewRecorder(), make(chan struct{}, 1)}
	done := make(chan struct{})
	go func() { f.ServeHTTP(w, req); close(done) }()
	select {
	case <-w.started:
	case <-time.After(2 * time.Second):
		t.Fatal("no first burst")
	}
	cancel()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("cancel ignored")
	}
	if w.Code != 206 || w.Body.Len() > 128<<10 || !bytes.Equal(w.Body.Bytes(), data[1800000:1800000+w.Body.Len()]) {
		t.Fatal("bad prefix", w.Code, w.Body.Len())
	}
	other := pvReq(f, path, "a", "1800000-1800123", "GET", "", true)
	if other.Code != 206 || !bytes.Equal(other.Body.Bytes(), data[1800000:1800124]) {
		t.Fatal("affected other read")
	}
	rows := v.summary(0)["receipts"].([]playReceipt)
	if len(rows) != 3 || rows[1].Kind != "scrub" || rows[0].Kind != "exact" || !rows[1].Stopped || rows[0].Stopped || rows[1].ID == rows[0].ID || !rows[1].Reused {
		t.Fatal(rows)
	}
	if f.tasks.Load() != 3 || f.models.Load() != 3 || f.heads.Load() != 1 {
		t.Fatal("identity checks or lease")
	}
	raw, _ := json.Marshal(rows)
	for _, str := range []string{"sk-", "task_clip", "main.test", "Bearer", "mvplay", "127.0.0.1"} {
		if bytes.Contains(raw, []byte(str)) {
			t.Fatal("private data in receipts")
		}
	}
	if _, ok := v.summary(1)["receipts"]; ok {
		t.Fatal("site traces on personal view")
	}
	if v.summary(0)["paced_stops"] != int64(1) {
		t.Fatal("missed canceled request")
	}
	cfg.Tuning.Trace = false
	if err := v.save(1, 0, cfg); err != nil {
		t.Fatal(err)
	}
	if len(v.recentReceipts()) > 0 {
		t.Fatal("retained disabled receipts")
	}
}

type flushSignal struct {
	*httptest.ResponseRecorder
	started chan struct{}
}

func (w *flushSignal) Flush() {
	w.ResponseRecorder.Flush()
	select {
	case w.started <- struct{}{}:
	default:
	}
}
func TestPhaseDeliveryCompletesWithOne206(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, data := fixtureReplica(t, f, v)
	cfg := v.cfg
	cfg.Tuning.Trace = true
	for _, flow := range []string{"", "flush", "off"} {
		cfg.Tuning.Flow = flow
		if err := v.save(1, 0, cfg); err != nil {
			t.Fatal(err)
		}
		v.Lock()
		for _, e := range v.entries {
			e.points = []seekPoint{{pos: 500000, through: 676000}, {pos: 2000000, through: 2070000}, {pos: 2510000, through: 2580000}}
		}
		v.Unlock()
		var next int
		for _, n := range []int{500000, 2000000} {
			w := pvReq(f, path, "a", fmt.Sprint(n, "-"), "GET", "", true)
			next = n + w.Body.Len()
			if w.Code != 206 || !bytes.Equal(data[n:next], w.Body.Bytes()) || w.Header().Get("Content-Range") != fmt.Sprintf("bytes %d-%d/%d", n, next-1, len(data)) {
				t.Fatal("wrong response")
			}
		}
		row := v.summary(0)["receipts"].([]playReceipt)[0]
		if row.Stopped || (row.Wait > 0) != (flow == "") || row.Bytes != int64(next-2000000) || row.First > row.Elapsed {
			t.Fatal(flow, row)
		}
		pvReq(f, path, "a", fmt.Sprint(next, "-"), "GET", "", true)
		row = v.summary(0)["receipts"].([]playReceipt)[0]
		if flow != "off" {
			if row.Kind != "resume" || row.Wait <= 0 || row.Bytes != 1<<20 {
				t.Fatal("unprotected first continuation", row)
			}
			pvReq(f, path, "a", fmt.Sprint(next+1<<20, "-"), "GET", "", true)
			row = v.summary(0)["receipts"].([]playReceipt)[0]
		}
		if row.Kind != "stream" || row.Wait != 0 {
			t.Fatal("playback delayed", row)
		}
	}
}
func TestTraceBoundAndStaleWriter(t *testing.T) {
	_, v := testPreviews(t, encoder{})
	cfg := v.cfg
	cfg.Tuning.Trace = true
	if err := v.save(1, 0, cfg); err != nil {
		t.Fatal(err)
	}
	r := httptest.NewRequest("GET", "/", nil)
	stamp := time.Now()
	for i := 0; i < 71; i++ {
		w := v.traceRead(httptest.NewRecorder(), stamp)
		w.entry.Offset = int64(i)
		w.finish(v, r, stamp)
	}
	rows := v.summary(0)["receipts"].([]playReceipt)
	if len(rows) != 64 || rows[0].Offset != 70 || rows[63].Offset != 7 {
		t.Fatal("bad ring")
	}
	stale := v.traceRead(httptest.NewRecorder(), stamp)
	for _, on := range []bool{false, true} {
		cfg.Tuning.Trace = on
		if err := v.save(1, 0, cfg); err != nil {
			t.Fatal(err)
		}
	}
	stale.finish(v, r, stamp)
	if len(v.recentReceipts()) != 0 {
		t.Fatal("stale diagnostics restored")
	}
}
func TestSeekRequestDirectivesAndScope(t *testing.T) {
	for _, key := range []string{"Pragma", "Cache-Control"} {
		for _, policy := range []string{"NO-cache", "private, max-age=0", "max-age = \"0\""} {
			r := httptest.NewRequest("GET", "/", nil)
			r.Header.Add("Cache-Control", "private")
			r.Header.Add(key, policy)
			if reusablePlayback(r) {
				t.Fatal(key, policy)
			}
		}
	}
	var e previewEntry
	n := time.Now()
	if e.markJump(seekScope{1}, n, 10, 20) || e.markJump(seekScope{2}, n, 60, 90) || e.markJump(seekScope{1}, n, 20, 40) || !e.markJump(seekScope{1}, n.Add(10*time.Millisecond), 80, 100) || e.markJump(seekScope{1}, n.Add(time.Second), 63, 82) {
		t.Fatal("jump isolation")
	}
	if (seekTuning{Flow: "bad"}).valid() {
		t.Fatal("invalid flow allowed")
	}
	e.points = []seekPoint{{pos: 130, through: 150000}}
	if _, pref := e.window(125, 512<<10); pref != 160<<10 {
		t.Fatal("incomplete first group", pref)
	}
}

func TestResumeCancelsWithoutSendingWholeMiB(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, data := fixtureReplica(t, f, v)
	v.Lock()
	for _, e := range v.entries {
		e.points = []seekPoint{{pos: 400000, through: 465000}, {pos: 900000, through: 973000}}
	}
	v.Unlock()
	first := pvReq(f, path, "a", "400000-", "GET", "", true)
	next := 400000 + first.Body.Len()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	req := httptest.NewRequest("GET", path, nil).WithContext(ctx)
	req.Host = "main.test"
	for name, val := range map[string]string{"Authorization": "Bearer sk-" + strings.Repeat("a", 48), "Sec-Fetch-Dest": "video", "User-Agent": "Chrome/140", "Range": fmt.Sprint("bytes=", next, "-")} {
		req.Header.Set(name, val)
	}
	w := &flushSignal{httptest.NewRecorder(), make(chan struct{}, 1)}
	done := make(chan struct{})
	go func() { f.ServeHTTP(w, req); close(done) }()
	deadline := time.Now().Add(time.Second)
	for v.summary(0)["resume_windows"] != int64(1) {
		if time.Now().After(deadline) {
			t.Fatal("missing first continuation")
		}
		time.Sleep(time.Millisecond)
	}
	cancel()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("resume blocked")
	}
	if w.Body.Len() != 0 || w.Header().Get("Content-Length") != "" || w.Flushed {
		t.Fatal("committed canceled response")
	}
	if v.summary(0)["resume_stops"] != int64(1) {
		t.Fatal("unrecorded stop")
	}
	// Dropping the tab must not move the continuous-read cursor ahead.
	replay := pvReq(f, path, "a", fmt.Sprint(next, "-"), "GET", "", true)
	if replay.Code != 206 || !bytes.Equal(data[next:next+(1<<20)], replay.Body.Bytes()) {
		t.Fatal("resume retry")
	}
}

func TestRapidWindowKeepsIndexedGroupAndExactResume(t *testing.T) {
	v := &previews{stats: map[string]int64{}}
	v.cfg.Tuning.Flow = "flush"
	e := &previewEntry{size: 5 << 20, points: []seekPoint{{pos: 400000, through: 465000}, {pos: 900000, through: 973000}, {pos: 1200000, through: 1220000}}}
	r := httptest.NewRequest("GET", "/test", nil)
	r.Header.Set("User-Agent", "Chrome/140")
	r.Header.Set("Range", "bytes=400000-")
	scope := previewScope(r)
	v.planRange(r, e, scope)
	r.Header.Set("Range", "bytes=900000-")
	_, c := v.planRange(r, e, scope)
	if c.kind != "scrub" || c.paced || c.next != 900000+(320<<10) || c.next < 1220000 || e.jumps[1].next != c.next {
		t.Fatal(c)
	}
	c.end = time.Now()
	e.cursors[0] = c
	r.Header.Set("Range", fmt.Sprint("bytes=", c.next, "-", c.next+1))
	if v.guardContinuation(r, e, scope) > 0 {
		t.Fatal("delayed exact range")
	}
	r.Header.Set("Range", fmt.Sprint("bytes=", c.next, "-"))
	r.Header.Set("If-Range", "validator")
	if v.guardContinuation(r, e, scope) > 0 {
		t.Fatal("delayed conditional range")
	}
	r.Header.Del("If-Range")
	if v.guardContinuation(r, e, seekScope{3}) > 0 {
		t.Fatal("delayed independent session")
	}
}
