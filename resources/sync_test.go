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
		w := httptest.NewRecorder()
		a.ServeHTTP(w, r)
		if w.Code != tc.code {
			t.Fatalf("%s got %d", tc.path, w.Code)
		}
	}
	var n int
	if db.QueryRow("select count(*) from video").Scan(&n) != nil || n != 0 {
		t.Fatal("other provider indexed")
	}
}
