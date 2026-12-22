// SPDX-License-Identifier: MIT
package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
)

func TestBillingReview(t *testing.T) {
	calls := 0
	role := 100
	duplicate := false
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" {
			t.Error("unexpected write")
		}
		var data any
		switch r.URL.Path {
		case "/api/user/self":
			data = managementUser{ID: 2, Role: role, Status: 1}
		case "/api/task":
			calls++
			q := r.URL.Query()
			if q.Get("platform") != pluginKey || q.Get("action") != "video_edit" || q.Get("status") != "SUCCESS" || q.Get("page_size") != "20" || q.Get("p") != "1" {
				t.Error("scope")
			}
			row := func(id string, quota int64) dict {
				return dict{"task_id": id, "platform": pluginKey, "action": "video_edit", "user_id": 9, "submit_time": 12345, "channel_id": 7, "quota": quota, "status": "SUCCESS", "data": nil, "admin_info": dict{"request_id": id}, "root_info": dict{"upstream_task_id": "private"}}
			}
			rows := []dict{row("task_review", 1360000), row("task_complete", 320000), row("task_unknown", 123)}
			if duplicate {
				rows[1] = rows[0]
			}
			data = dict{"items": rows, "page": 1, "total": 3}
		case "/api/log/":
			log := func(id string) dict {
				return dict{"user_id": 9, "model_name": model, "type": 2, "channel": 7, "token_id": 3, "request_id": id, "quota": 1360000,
					"other": `{"task_id":"` + id + `","usage_facts":{"input_video_seconds":30}}`}
			}
			data = dict{"items": []dict{log("task_complete"), log("task_review")}, "page": 1, "total": 2}
		default:
			t.Error("unexpected path")
		}
		json.NewEncoder(w).Encode(dict{"success": true, "data": data})
	}))
	defer s.Close()
	base, _ := url.Parse(s.URL)
	a := app{base: base, transport: &http.Transport{}}
	query := func(body string, status int) string {
		r := httptest.NewRequest("POST", "https://site.example/meta-admin/users", strings.NewReader(body))
		r.Header.Set("Origin", "https://site.example")
		r.Header.Set("Content-Type", "application/json")
		r.Header.Set("Authorization", "Bearer local.session.only")
		w := httptest.NewRecorder()
		a.admin(w, r)
		if w.Code != status {
			t.Fatalf("unexpected status %d", w.Code)
		}
		return w.Body.String()
	}
	req := `{"review":{"page":1,"action":"video_edit"}}`
	body := query(req, 200)
	if !strings.Contains(body, "task_review") || strings.Contains(body, "task_complete") || strings.Contains(body, "private") || !strings.Contains(body, "1360000") || !strings.Contains(body, "凭证不足") || !strings.Contains(body, "30 秒预扣未变") {
		t.Fatal("bad projection")
	}
	duplicate = true
	query(req, 502)
	query(`{"review":{"page":1,"action":"muse_check"}}`, 400)
	query(`{"review":{"page":1,"action":"video_edit"},"sync":true}`, 400)
	role = 10
	query(req, 403)
	if calls != 2 {
		t.Fatal("unexpected task read")
	}
}
