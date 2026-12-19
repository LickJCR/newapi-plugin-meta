// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestLinks(t *testing.T) {
	id := "task_local"
	p, q := "api.example.com", "meta.example.com"
	b := []byte(`{"object":"video","model":"muse-video-2.0","status":"completed","id":"task_local","data":{"url":"old"},"usage":{"n":9007199254740993}}`)
	for _, host := range []string{p, q, "META.example.COM:443"} {
		out := string(patchLink(b, host, id, p, q))
		if !strings.Contains(out, "https://"+strings.TrimSuffix(strings.ToLower(host), ":443")+"/v1/videos/task_local/content") || !strings.Contains(out, "9007199254740993") {
			t.Fatal(out)
		}
	}
	for _, h := range []string{"outside.invalid", q + ".evil"} {
		if !bytes.Equal(patchLink(b, h, id, p, q), b) {
			t.Fatalf("foreign domain %q", h)
		}
	}
	for _, h := range []string{"127.0.0.1", "evil@" + p, p + ":8443", q + "/other", p + ",evil", "-evil.tld", "https://" + p, p + ".", "x\r\ny.example"} {
		if !bytes.Equal(patchLink(b, h, id, p, q), b) || publicLink(h, h, "", id) != "" {
			t.Fatalf("unsafe %q", h)
		}
	}
	for _, key := range []string{id, model, "completed", "object", "url"} {
		no := bytes.ReplaceAll(b, []byte(key), []byte("else"))
		if !bytes.Equal(patchLink(no, p, id, p, q), no) {
			t.Fatal(key)
		}
	}
}
func TestNoDelegatedIdentity(t *testing.T) {
	r := httptest.NewRequest("GET", "http://meta.example.com/v1/files", nil)
	r.Header.Set("X-Forwarded-For", "bad")
	r.Header.Set("X-User-ID", "100")
	r.Header.Set("Authorization", "Bearer example")
	r.Header.Set("Cookie", "bad")
	r.Header.Set("X-Edge-IP", "192.0.2.1")
	out := httptest.NewRequest("GET", "http://internal/v1/models", nil)
	downstream(r, out)
	if out.Header.Get("X-Forwarded-For") != "192.0.2.1" || out.Header.Get("Cookie") != "" || out.Header.Get("X-User-ID") != "" || out.Header.Get("Authorization") != "Bearer example" {
		t.Fatal("unexpected forwarded headers")
	}
}
func TestReject(t *testing.T) {
	a := app{slots: make(chan struct{}, 1)}
	for _, u := range []string{"/v1/videos?limit=0", "/v1/videos?order=desc%3B", "/v1/videos?cursor=bad", "/v1/files?after=foreign", "/v1/files?purpose=batch"} {
		r := httptest.NewRequest("GET", u, nil)
		if _, _, _, ok := page(r, strings.Contains(u, "videos")); ok {
			t.Fatal(u)
		}
	}
	for _, p := range []string{"/api/status", "/v1/videos/other", "/muse/v1/files", "/v1/files/../x", "/v1/files/file-private/content"} {
		r := httptest.NewRequest("GET", p, nil)
		w := httptest.NewRecorder()
		a.ServeHTTP(w, r)
		if w.Code != 404 {
			t.Fatal(p, w.Code)
		}
	}
	if detect([]byte("<html>fake video</html>")) != "" || !containsID(dict{"previous_video": dict{"file_id": "test"}}, 0) {
		t.Fatal("file checks")
	}
}
