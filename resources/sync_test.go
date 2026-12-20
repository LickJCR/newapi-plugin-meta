// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

func TestHistoryMissingLogsAndConflict(t *testing.T) {
	db := testStore(t)
	ctx := context.Background()
	user := int64(1)
	logs := []logRow{}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" {
			t.Error("unexpected write")
			w.WriteHeader(400)
			return
		}
		var data any
		page := func(items any, total int) dict { return dict{"items": items, "total": total, "page": 1} }
		switch r.URL.Path {
		case "/api/user/self":
			data = managementUser{ID: 1, Status: 1, Role: 100}
		case "/api/channel/":
			data = page([]siteRow{{ID: 3, Type: 61, Setting: `{"task_plugin_key":"meta-muse-video"}`}}, 1)
		case "/api/task":
			data = page([]dict{{"id": 1, "user_id": user, "task_id": "task_history", "platform": pluginKey, "action": "text_to_video", "channel_id": 3, "status": "SUCCESS", "admin_info": dict{"request_id": "history"}}}, 1)
		case "/api/log/":
			data = page(logs, len(logs))
		default:
			t.Error("unexpected API path")
			w.WriteHeader(404)
			return
		}
		json.NewEncoder(w).Encode(dict{"success": true, "data": data})
	}))
	defer server.Close()
	base, _ := url.Parse(server.URL)
	a := app{db: db, base: base, transport: &http.Transport{}}
	sync := func() error { return a.sync(ctx, strings.NewReader("local-test")) }
	key1 := caller{uid: 1, tid: 5}
	key2 := caller{uid: 1, tid: 6}
	if sync() != nil || a.owns(ctx, key1, "task_history") != 0 {
		t.Fatal("account access missing")
	}
	if setMode(ctx, db, 1, 1, "token") != nil || a.owns(ctx, key1, "task_history") != 404 {
		t.Fatal("unproven token visible")
	}
	for _, id := range []int64{5, 6} {
		logs = append(logs, logRow{Channel: 3, User: 1, Token: id, Type: 2, Request: "history", Model: model, Other: `{"task_id":"task_history"}`})
	}
	if sync() != nil || a.owns(ctx, key1, "task_history") != 404 || a.owns(ctx, key2, "task_history") != 404 {
		t.Fatal("conflicting evidence accepted")
	}
	logs = logs[:1]
	if sync() != nil || sync() != nil || a.owns(ctx, key1, "task_history") != 0 || a.owns(ctx, key2, "task_history") != 404 {
		t.Fatal("exact evidence rejected")
	}
	user = 2
	if sync() == nil || a.owns(ctx, key1, "task_history") != 0 {
		t.Fatal("conflicting owner was applied")
	}
}
func TestOtherProvider(t *testing.T) {
	db := testStore(t)
	payload := `{ "model":"other", "prompt":"example" }`
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/v1/tasks/task_other":
			fmt.Fprint(w, `{"task_id":"task_other","platform":"other"}`)
		case "/v1/videos/task_other/content":
			if r.Header.Get("Range") != "bytes=2-3" {
				t.Error("unrelated range changed")
			}
			fmt.Fprint(w, "other content")
		case "/v1/videos":
			b, e := bounded(r.Body, 4096)
			if e != nil || !bytes.Equal(b, []byte(payload)) {
				t.Error("unrelated body changed")
			}
			fmt.Fprint(w, `{"id":"task_other"}`)
		case "/v1/tasks/task_missing":
			fmt.Fprint(w, `{"task_id":"task_missing","platform":"meta-muse-video"}`)
		default:
			t.Error("unexpected route")
			w.WriteHeader(404)
		}
	}))
	defer server.Close()
	base, _ := url.Parse(server.URL)
	a := app{db: db, base: base, transport: &http.Transport{}, slots: make(chan struct{}, 1)}
	for _, tc := range []struct {
		method, path string
		code         int
	}{
		{"POST", "/v1/videos", 200}, {"GET", "/v1/videos/task_other/content", 200}, {"GET", "/v1/videos/task_missing/content", 404},
	} {
		r := httptest.NewRequest(tc.method, tc.path, strings.NewReader(payload))
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("Range", "bytes=2-3")
		w := httptest.NewRecorder()
		a.ServeHTTP(w, r)
		if w.Code != tc.code {
			t.Fatalf("%s got %d", tc.path, w.Code)
		}
		if tc.path == "/v1/videos/task_other/content" && (w.Body.String() != "other content" || w.Header().Get("Accept-Ranges") != "") {
			t.Error("unrelated response changed")
		}
	}
	var n int
	if db.QueryRow("select count(*) from video").Scan(&n) != nil || n != 0 {
		t.Fatal("other provider indexed")
	}
}

func TestDomainSelectionAcrossRetiredChannels(t *testing.T) {
	db := testStore(t)
	ctx := context.Background()
	makeSite := func(id int64, status int, base, host string) siteRow {
		return siteRow{ID: id, Type: 61, Status: status, BaseURL: base, Setting: `{"task_plugin_key":"meta-muse-video"}`, Settings: fmt.Sprintf(`{"plugin_config":{"primary_domain":%q}}`, host)}
	}
	official := "https://api.meta.ai"
	sites := []siteRow{
		makeSite(1, 1, official, "gateway.example.com"),
		makeSite(2, 2, "https://other.invalid", ""),
		makeSite(3, 2, official, "old.example.com"),
		makeSite(4, 1, official+"/", "gateway.example.com"),
	}
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var data any
		switch r.URL.Path {
		case "/api/user/self":
			data = managementUser{ID: 1, Status: 1, Role: 100}
		case "/api/channel/":
			data = dict{"items": sites, "page": 1, "total": len(sites)}
		case "/api/task":
			data = dict{"items": []any{}, "page": 1, "total": 0}
		default:
			t.Error("unexpected path")
		}
		json.NewEncoder(w).Encode(dict{"success": true, "data": data})
	}))
	defer server.Close()
	base, _ := url.Parse(server.URL)
	a := app{db: db, base: base, transport: &http.Transport{}}
	for _, channel := range []int{0, 1, 2, 3} {
		_, e := db.Exec("insert into video(id,owner_id,token_id,created_at,status,channel_id) values(?,1,1,1,'SUCCESS',?)", fmt.Sprintf("task_%d", channel), channel)
		if e != nil {
			t.Fatal(e)
		}
	}
	for _, test := range []struct {
		status     int
		host, want string
	}{
		{1, "gateway.example.com", "gateway.example.com"},
		{1, "second.example.com", ""},
		{2, "second.example.com", "gateway.example.com"},
	} {
		sites[3] = makeSite(4, test.status, official, test.host)
		if e := a.sync(ctx, strings.NewReader("local-test")); e != nil {
			t.Fatal(e)
		}
		for i, want := range []string{test.want, "gateway.example.com", "", "old.example.com"} {
			got, _ := a.domains(ctx, fmt.Sprintf("task_%d", i))
			if got != want {
				t.Fatalf("channel %d got %q, want %q", i, got, want)
			}
		}
	}
}
