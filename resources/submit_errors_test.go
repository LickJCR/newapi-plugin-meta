// SPDX-License-Identifier: MIT
package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
)

func wrappedTaskError(detail string) string {
	raw, _ := json.Marshal(map[string]any{"code": "fail_to_fetch_task", "message": detail, "data": nil})
	return string(raw)
}

func TestStandardSubmitPublicErrors(t *testing.T) {
	for _, tc := range []struct {
		status       int
		detail, want string
		retry        bool
	}{
		{400, "unsupported_value", "unsupported_value", false},
		{400, "billing_not_configured", "invalid_request", false},
		{401, "invalid_api_key", "invalid_api_key", false},
		{402, "invalid_value", "billing_not_configured", false},
		{402, "billing_not_configured", "billing_not_configured", false},
		{403, "user_blocked", "user_blocked", false},
		{403, "invalid_api_key", "permission_denied", false},
		{404, "model_not_found", "model_not_found", false},
		{404, "task_not_found", "task_not_found", false},
		{405, "", "method_not_allowed", false},
		{408, "", "request_timeout", true},
		{409, "", "request_conflict", false},
		{410, "", "resource_expired", false},
		{413, "", "payload_too_large", false},
		{415, "", "unsupported_media_type", false},
		{422, "content_policy_violation", "content_policy_violation", false},
		{429, "", "rate_limit_exceeded", true},
		{499, "", "request_rejected", false},
		{500, "", "server_error", true},
		{502, "", "bad_gateway", true},
		{503, "service_overloaded", "service_overloaded", true},
		{504, "", "gateway_timeout", true},
		{599, "private-code", "server_error", false},
	} {
		t.Run(strconv.Itoa(tc.status)+"/"+tc.want, func(t *testing.T) {
			raw := wrappedTaskError(fmt.Sprintf(`{"error":{"code":%q,"message":"private-message","retryable":true}}`, tc.detail))
			out, changed := translateSubmitError(tc.status, []byte(raw))
			var v publicSubmitError
			if !changed || json.Unmarshal(out, &v) != nil || v.Code != tc.want || v.Retryable != tc.retry || v.Message == "" || strings.Contains(string(out), "private-") {
				t.Fatalf("unexpected translation %s", out)
			}
			if (v.Type == "billing_error") != (tc.status == 402) {
				t.Fatal("billing type")
			}
		})
	}
	for _, msg := range []string{"invalid JSON private-text", strings.Repeat("a", 65537), `{"code":"invalid_value","message":"private"}`} {
		out, ok := translateSubmitError(402, []byte(wrappedTaskError(msg)))
		if !ok || strings.Contains(string(out), "private") || !strings.Contains(string(out), "账单") {
			t.Fatal("sensitive or wrong error")
		}
	}
}

func TestSubmitErrorProxyScope(t *testing.T) {
	upstream := wrappedTaskError(`{"error":{"code":"billing_not_configured","message":"https://private.example.invalid/billing"}}`)
	local := `{"code":"insufficient_user_quota","message":"site quota","data":null}`
	owner := &caller{uid: 1, tid: 2}
	for _, tc := range []struct {
		path, body string
		creator    *caller
		change     bool
	}{
		{"/v1/videos", upstream, owner, true},
		{"/v1/video/generations", upstream, owner, true},
		{"/v1/tasks/" + pluginKey, upstream, owner, true},
		{"/v1/videos", upstream, nil, false},
		{"/v1/videos", local, owner, false},
		{"/muse/v1/videos", upstream, owner, false},
		{"/muse/v1/files", upstream, owner, false},
	} {
		t.Run(tc.path, func(t *testing.T) {
			var posts atomic.Int32
			a, _ := bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
				posts.Add(1)
				w.Header().Set("Content-Type", "application/json; charset=utf-8")
				w.Header().Set("ETag", "unchanged")
				w.WriteHeader(402)
				fmt.Fprint(w, tc.body)
			})
			rec := httptest.NewRecorder()
			req := httptest.NewRequest("POST", tc.path, strings.NewReader("{}"))
			a.proxy(rec, req, "", tc.creator)
			if rec.Code != 402 || posts.Load() != 1 {
				t.Fatalf("status %d posts %d", rec.Code, posts.Load())
			}
			if !tc.change {
				if rec.Body.String() != tc.body {
					t.Fatal("non-Meta or host error changed")
				}
				return
			}
			h := rec.Header()
			if h.Get("ETag") != "" || h.Get("Content-Length") != strconv.Itoa(rec.Body.Len()) || h.Get("Cache-Control") != "private, no-store" {
				t.Fatal("response headers")
			}
			var v map[string]any
			if json.Unmarshal(rec.Body.Bytes(), &v) != nil || v["code"] != "billing_not_configured" || v["retryable"] != false || v["type"] != "billing_error" || strings.Contains(rec.Body.String(), "private.example") {
				t.Fatal("proxy response")
			}
			if d, ok := v["data"]; !ok || d != nil {
				t.Fatal("standard data must be null")
			}
		})
	}
}
