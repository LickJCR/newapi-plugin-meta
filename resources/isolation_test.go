// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"path/filepath"
	"strings"
	"testing"
)

func testStore(t *testing.T) *sql.DB {
	t.Helper()
	p := filepath.Join(t.TempDir(), "resources.db")
	db, e := openDB(p, true)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { db.Close() })
	return db
}
func TestNoSilentDatabaseReset(t *testing.T) {
	p := filepath.Join(t.TempDir(), "meta.db")
	if _, e := openDB(p, false); e == nil {
		t.Fatal("missing mount silently initialized")
	}
	db, e := openDB(p, true)
	if e != nil {
		t.Fatal(e)
	}
	if e = setMode(context.Background(), db, 0, 11, "token"); e != nil {
		t.Fatal(e)
	}
	db.Close()
	if _, e = openDB(p, true); e == nil {
		t.Fatal("reinitialized")
	}
	db, e = openDB(p, false)
	if e != nil {
		t.Fatal(e)
	}
	defer db.Close()
	if m, e := mode(context.Background(), db, 11); e != nil || m != "token" {
		t.Fatal(m, e)
	}
}
func TestLegacyPreserveAndRollback(t *testing.T) {
	db := testStore(t)
	a := app{db: db}
	fileID := "file-123456789012345678901234"
	raw := []byte("binary\x00\n")
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	for _, v := range []legacyRow{
		{Kind: "meta-resources-2.2", Files: 1, Bytes: int64(len(raw)), Members: 2, Shares: 1},
		{Kind: "file", Seq: 5, ID: fileID, Owner: 11, Name: "留存.png", Mime: "image/png", Content: raw, Bytes: int64(len(raw)), Created: 123, SHA256: fmt.Sprintf("%x", sha256.Sum256(raw))},
		{Kind: "member", Project: "team", Owner: 11, Reuse: true},
		{Kind: "member", Project: "team", Owner: 22, Reuse: true},
		{Kind: "share", Project: "team", Owner: 11, ID: fileID}, {Kind: "end"},
	} {
		if e := enc.Encode(v); e != nil {
			t.Fatal(e)
		}
	}
	text := buf.String()
	for _, bad := range []string{text[:len(text)-5], strings.Replace(text, "\"Files\":1", "\"Files\":2", 1), text + "{}\n", strings.Replace(text, fmt.Sprintf("%x", sha256.Sum256(raw)), "bad", 1)} {
		if importLegacy(db, strings.NewReader(bad)) == nil {
			t.Fatal("invalid stream accepted")
		}
		var n int
		if db.QueryRow("select count(*) from files").Scan(&n) != nil || n != 0 {
			t.Fatal("partial import")
		}
	}
	if e := importLegacy(db, strings.NewReader(text)); e != nil {
		t.Fatal(e)
	}
	if importLegacy(db, strings.NewReader(text)) == nil {
		t.Fatal("duplicate import")
	}
	r := httptest.NewRequest("GET", "/v1/files", nil)
	one := caller{uid: 11, tid: 101}
	other := caller{uid: 22, tid: 102, project: "team", reuse: true}
	for _, c := range []caller{one, other} {
		var b []byte
		f, e := a.fetch(r, c, fileID, &b)
		if e != nil || f.Created != 123 || f.Name != "留存.png" || !bytes.Equal(b, raw) {
			t.Fatal("file changed", e)
		}
	}
	if e := setMode(r.Context(), db, 1, 11, "token"); e != nil {
		t.Fatal(e)
	}
	for _, c := range []caller{one, other} {
		if _, e := a.fetch(r, c, fileID, nil); e != sql.ErrNoRows {
			t.Fatal("legacy file leaked", e)
		}
	}
	if e := setMode(r.Context(), db, 1, 11, "account"); e != nil {
		t.Fatal(e)
	}
	if _, e := a.fetch(r, one, fileID, nil); e != nil {
		t.Fatal(e)
	}
}
func TestNoOwnershipReassignment(t *testing.T) {
	db := testStore(t)
	a := app{db: db}
	ctx := context.Background()
	c := caller{uid: 1, tid: 11}
	other := caller{uid: 1, tid: 12}
	raw := []byte(`{"id":"task_example","object":"video","model":"muse-video-2.0"}`)
	if a.capture(ctx, raw, c) != nil || a.capture(ctx, raw, other) == nil {
		t.Fatal("task owner replaced")
	}
	if a.owns(ctx, other, "task_example") != 0 {
		t.Fatal("account should share")
	}
	if e := setMode(ctx, db, 1, 1, "token"); e != nil {
		t.Fatal(e)
	}
	if a.owns(ctx, other, "task_example") != 404 || a.owns(ctx, c, "task_example") != 0 {
		t.Fatal("incorrect owner")
	}
	if e := setMode(ctx, db, 1, 1, "typo"); e == nil {
		t.Fatal("invalid update")
	}
	for _, in := range []dict{{"previous_video": dict{"video_id": "task_example"}}, {"origin_task_ids": []any{"task_example"}}, {"metadata": dict{"reference_videos": []any{dict{"file_id": "task_example"}}}}} {
		if a.references(ctx, other, in, 0, new(int)) != 404 {
			t.Fatal("unauthorized reference")
		}
	}
}
func TestIdentityRejectsSpoofAndStale(t *testing.T) {
	for _, variant := range []string{"valid", "expired", "forged", "redirect", "ordinary", "zero", "wrong_code"} {
		t.Run(variant, func(t *testing.T) {
			calls := 0
			s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				calls++
				if r.Header.Get("X-User-ID") != "" || r.Header.Get("X-Token-ID") != "" || r.Header.Get("Cookie") != "" {
					t.Error("delegated identity")
				}
				if r.URL.Path == "/v1/models" {
					fmt.Fprint(w, `{"data":[{"id":"muse-video-2.0"}]}`)
					return
				}
				if r.Method != "POST" || r.URL.Path != "/muse/v1/check" {
					t.Error("wrong identity endpoint")
				}
				var d struct{ Challenge string }
				if json.NewDecoder(r.Body).Decode(&d) != nil {
					t.Error("invalid challenge")
				}
				u, code := "12", "request_rejected"
				switch variant {
				case "expired":
					w.WriteHeader(401)
					return
				case "forged":
					d.Challenge = strings.Repeat("0", 24)
				case "zero":
					u = "0"
				case "wrong_code":
					code = "other"
				case "redirect":
					http.Redirect(w, r, "/unexpected", 307)
					return
				case "ordinary":
					fmt.Fprint(w, `{"listed":true}`)
					return
				}
				w.WriteHeader(400)
				json.NewEncoder(w).Encode(dict{"code": code, "message": "MR1." + d.Challenge + "." + u + ".21.END (code: meta_identity)"})
			}))
			defer s.Close()
			base, _ := url.Parse(s.URL)
			a := app{base: base, transport: &http.Transport{}}
			r := httptest.NewRequest("GET", "/v1/videos", nil)
			r.Header.Set("Authorization", "Bearer "+strings.Repeat("A", 40))
			r.Header.Set("X-User-ID", "999")
			r.Header.Set("X-Token-ID", "999")
			r.Header.Set("Cookie", "x=y")
			c, code := a.identify(r)
			if variant == "valid" {
				if code != 0 || c.uid != 12 || c.tid != 21 {
					t.Fatal(code)
				}
			} else if code == 0 {
				t.Fatal("unauthenticated")
			}
			if calls != 2 {
				t.Fatal("unexpected request count", calls)
			}
		})
	}
}
func TestTaskEvidence(t *testing.T) {
	tr := taskRow{Task: "task_history", User: 3, Channel: 4}
	tr.Admin.Request = "request"
	good := logRow{User: 3, Channel: 4, Type: 2, Token: 9, Request: "request", Model: model, Other: `{"task_id":"task_history"}`}
	if matchLog(tr, good) != 9 {
		t.Fatal("missing owner")
	}
	for _, change := range []func(*logRow){
		func(l *logRow) { l.User++ }, func(l *logRow) { l.Channel++ }, func(l *logRow) { l.Type = 5 }, func(l *logRow) { l.Token = 0 },
		func(l *logRow) { l.Request = "other" }, func(l *logRow) { l.Model = "other" }, func(l *logRow) { l.Other = `{"task_id":"task_other"}` },
	} {
		l := good
		change(&l)
		if matchLog(tr, l) != 0 {
			t.Fatal("cross attribution")
		}
	}
}
