// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"testing"
	"time"
)

func TestSeekIndexAndFlush(t *testing.T) {
	sample := "pts_time=0|size=6000|pos=9000|flags=K__\npts_time=0.05|size=750|pos=15262|flags=___\npts_time=0.5|size=48000|pos=178080|flags=K__\npts_time=1|size=9200|pos=298280|flags=K__"
	points := parseSeekIndex([]byte(sample), 1000000)
	if len(points) != 3 || points[0].through != 16012 {
		t.Fatal(points)
	}
	for _, bad := range []string{sample + "|pos=-2", strings.Replace(sample, "178080", "12800", 1), strings.Replace(sample, "0.5", "NaN", 1), sample + "|size=9999999", "", sample + "\ngarbage"} {
		if parseSeekIndex([]byte(bad), 1000000) != nil {
			t.Fatal("accepted malformed index")
		}
	}
	f, v := testPreviews(t, encoder{})
	path, b := fixtureReplica(t, f, v)
	v.Lock()
	for _, e := range v.entries {
		e.points = points
	}
	v.Unlock()
	for _, kb := range []int{0, 32, 64, 128} {
		cfg := v.cfg
		cfg.Tuning.BurstKiB = kb
		if err := v.save(1, 0, cfg); err != nil {
			t.Fatal(err)
		}
		w := pvReq(f, path, "a", "170000-", "GET", "", true)
		if !w.Flushed || w.Code != 206 || !bytes.Equal(w.Body.Bytes(), b[170000:170000+256*1024]) {
			t.Fatal(kb, w.Code, w.Body.Len())
		}
	}
	if v.summary(0)["first_bytes"] != int64((64+32+64+128)<<10) {
		t.Fatal(v.summary(0))
	}
	if pvReq(f, path, "a", "1-65536", "GET", "", true).Flushed {
		t.Fatal("changed bounded read")
	}
}
func TestSeekJumpToOlderCursorIsBounded(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, _ := fixtureReplica(t, f, v)
	w := pvReq(f, path, "a", "1000000-", "GET", "", true)
	firstEnd := 1000000 + w.Body.Len()
	pvReq(f, path, "a", "300000-", "GET", "", true)
	w = pvReq(f, path, "a", strconv.Itoa(firstEnd)+"-", "GET", "", true)
	if w.Code != 206 || w.Body.Len() > 512<<10 || v.summary(1)["continuous_ranges"] == int64(1) {
		t.Fatal(w.Code, w.Body.Len(), v.summary(1))
	}
}
func TestOriginStampAndRevocation(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, _ := fixtureReplica(t, f, v)
	cfg := v.cfg
	cfg.Tuning.CheckSeconds = 2
	if err := v.save(1, 0, cfg); err != nil {
		t.Fatal(err)
	}
	get := func(k, method string) int { return pvReq(f, path, k, "0-1", method, "", true).Code }
	if get("a", "GET") != 206 || get("a", "GET") != 206 || f.heads.Load() != 1 || f.tasks.Load() != 2 || f.models.Load() != 2 {
		t.Fatal(v.summary(0), f.tasks.Load(), f.models.Load())
	}
	if get("a", "HEAD") != 200 || f.heads.Load() != 2 {
		t.Fatal("fresh explicit check")
	}
	if get("b", "GET") == 206 || get("c", "GET") == 206 {
		t.Fatal("wrong caller")
	}
	f.revoked.Store(1)
	if get("a", "GET") != 401 {
		t.Fatal("key revoked")
	}
	f.revoked.Store(0)
	f.taskStatus.Store(403)
	if get("a", "GET") != 403 {
		t.Fatal("task revoked")
	}
	f.taskStatus.Store(0)
	f.headStatus.Store(429)
	if get("a", "GET") != 429 || get("a", "GET") != 429 {
		t.Fatal("cached error")
	}
	f.headStatus.Store(0)
	if get("a", "GET") != 206 {
		t.Fatal("not recovered")
	}
	v.Lock()
	for _, e := range v.entries {
		for i := range e.stamps {
			e.stamps[i].until = time.Now().Add(-time.Second)
		}
	}
	v.Unlock()
	f.rev.Add(1)
	if get("a", "GET") != 410 {
		t.Fatal("expired origin stamp")
	}
}
func TestHintedPreviewDoesNotChangeDownload(t *testing.T) {
	f, v := testPreviews(t, encoder{})
	path, b := fixtureReplica(t, f, v)
	cfg := v.cfg
	cfg.Tuning.ReadyLinks = true
	if err := v.save(1, 0, cfg); err != nil {
		t.Fatal(err)
	}
	w := pvReq(f, "/muse/v1/videos/task_clip", "a", "", "GET", "", false)
	var j struct{ Data struct{ URL string } }
	if json.Unmarshal(w.Body.Bytes(), &j) != nil || j.Data.URL != "https://main.test"+path+"&mvlink=1" {
		t.Fatal(w.Code, j)
	}
	path += "&mvlink=1"
	if resp := pvReq(f, path, "a", "10-49", "GET", "", true); resp.Code != 206 || !bytes.Equal(resp.Body.Bytes(), b[10:50]) {
		t.Fatal(resp.Code)
	}
	if w := pvReq(f, path, "a", "", "GET", "", false); w.Code != 200 || !bytes.Equal(w.Body.Bytes(), f.data) {
		t.Fatal(w.Code, w.Body.Len())
	}
	if resp := pvReq(f, path, "c", "10-49", "GET", "", true); resp.Code == 206 {
		t.Fatal("other owner")
	}
	v.clear(1)
	if pvReq(f, path, "a", "10-49", "GET", "", true).Code != 410 {
		t.Fatal("stale version")
	}
}
func TestSeekLegacySettingsAndValidation(t *testing.T) {
	var old previewConfig
	if err := json.Unmarshal([]byte(`{"mode":"demand","quality":720,"hours":24,"mib":5120}`), &old); err != nil || !old.valid() || old.Tuning.profile() != "half" || old.Tuning.ReadyLinks || old.Tuning.CheckSeconds != 0 {
		t.Fatal(old)
	}
	for _, bad := range []seekTuning{{BurstKiB: 1}, {CheckSeconds: -1}, {CheckSeconds: 3}, {Profile: "invalid"}} {
		if bad.valid() {
			t.Fatal(bad)
		}
	}
	for _, name := range []string{"seek", "linear", "legacy", "half"} {
		cfg := seekTuning{Profile: name}
		args := strings.Join(cfg.encodeArgs(), " ")
		if strings.Contains(args, "-bf 0") != (name == "linear" || name == "seek") || strings.Contains(args, "*0.5") != (name == "half" || name == "seek") {
			t.Fatal(args)
		}
	}
}
func TestCodecIndexMatrix(t *testing.T) {
	src := os.Getenv("PREVIEW_FIXTURE")
	if src == "" {
		t.Skip("set PREVIEW_FIXTURE")
	}
	data, err := os.ReadFile(src)
	if err != nil {
		t.Fatal(err)
	}
	ff, err := exec.LookPath("ffmpeg")
	if err != nil {
		t.Fatal(err)
	}
	fp, err := exec.LookPath("ffprobe")
	if err != nil {
		t.Fatal(err)
	}
	for _, profile := range []string{"legacy", "half", "linear", "seek"} {
		enc := encoder{ffmpeg: ff, ffprobe: fp, tuning: seekTuning{Profile: profile}}
		path, err := enc.encode(context.Background(), t.TempDir(), data, 720)
		if err != nil {
			t.Fatal(err)
		}
		info, err := os.Stat(path)
		if err != nil {
			t.Fatal(err)
		}
		t.Log(profile, info.Size(), len(enc.points), enc.cpu)
		need := int(enc.duration)
		if profile == "seek" || profile == "half" {
			need *= 2
		}
		if len(enc.points) < need-1 {
			t.Fatal("incomplete index")
		}
	}
}
func TestAdminDiagnosisRejectsUnprivileged(t *testing.T) {
	f, _ := testPreviews(t, encoder{})
	for _, n := range []int{2, 65536, 196608, 10000000} {
		req := httptest.NewRequest("POST", "/meta-admin/users", strings.NewReader(fmt.Sprintf(`{"preview":"diagnose","bytes":%d}`, n)))
		req.Host = "main.test"
		req.Header.Set("Origin", "https://main.test")
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+strings.Repeat("a", 48))
		w := httptest.NewRecorder()
		f.ServeHTTP(w, req)
		if w.Code != http.StatusForbidden {
			t.Fatal(w.Code)
		}
	}
}
