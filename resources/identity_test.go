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
	"os"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
)

func bindingTestApp(t *testing.T, handler http.HandlerFunc) (*app, string) {
	t.Helper()
	p := filepath.Join(t.TempDir(), "data.db")
	db, e := openDB(p, true)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { db.Close() })
	s := httptest.NewServer(handler)
	t.Cleanup(s.Close)
	u, _ := url.Parse(s.URL)
	b, e := openBindings(db, p)
	if e != nil {
		t.Fatal(e)
	}
	return &app{db: db, bindings: b, base: u, transport: &http.Transport{}}, p
}
func accessRequest(k string) *http.Request {
	r := httptest.NewRequest("GET", "/v1/files", nil)
	r.Header.Set("Authorization", "Bearer "+k)
	r.Header.Set("X-Token-ID", "777")
	r.Header.Set("X-User-ID", "999")
	r.Header.Set("Cookie", "untrusted")
	return r
}
func TestRevealsUseAuthenticatedIdentity(t *testing.T) {
	one, two := strings.Repeat("a", 48), strings.Repeat("b", 48)
	var reveals, auth, modelCalls, history atomic.Int32
	var denied atomic.Bool
	a, p := bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
		for _, k := range []string{"X-Token-ID", "X-User-ID", "Cookie", "X-Api-Key"} {
			if r.Header.Get(k) != "" {
				t.Error("delegated identity")
			}
		}
		w.Header().Set("Content-Type", "application/json")
		if r.URL.Path == "/v1/models" {
			modelCalls.Add(1)
			if denied.Load() {
				w.WriteHeader(401)
				return
			}
			fmt.Fprint(w, `{"data":[{"id":"muse-video-2.0"}]}`)
			return
		}
		if r.URL.Path == "/api/log/token" {
			history.Add(1)
			fmt.Fprint(w, `{"success":true,"data":[]}`)
			return
		}
		if r.Header.Get("Authorization") != "Bearer session.test.value" {
			w.WriteHeader(403)
			return
		}
		switch r.URL.Path {
		case "/api/user/self":
			auth.Add(1)
			fmt.Fprint(w, `{"success":true,"data":{"id":11,"status":1}}`)
		case "/api/token/21/key":
			reveals.Add(1)
			fmt.Fprintf(w, `{"success":true,"data":{"key":%q}}`, one)
		case "/api/token/batch/keys":
			reveals.Add(1)
			json.NewEncoder(w).Encode(dict{"success": true, "data": dict{"keys": dict{"21": one, "22": "sk-" + two}}})
		default:
			t.Error("unexpected endpoint")
		}
	})
	for i := 0; i < 2; i++ {
		if _, s := a.identify(accessRequest("sk-" + one)); s != 428 {
			t.Fatal(s)
		}
	}
	send := func(key, path string, code int) {
		r := httptest.NewRequest("POST", path, strings.NewReader(`{"user_id":555,"id":900}`))
		r.Header = accessRequest(key).Header
		w := httptest.NewRecorder()
		a.ServeHTTP(w, r)
		if w.Code != code || code == 200 && (w.Header().Get("X-Meta-Binding") != "bound" || !strings.Contains(w.Body.String(), one) || !strings.Contains(w.Header().Get("Cache-Control"), "no-store")) {
			t.Fatal(w.Code)
		}
	}
	send("other", "/api/token/21/key", 403)
	send("session.test.value", "/api/token/21/key", 200)
	send("session.test.value", "/api/token/batch/keys", 200)
	send("session.test.value", "/api/token/batch/keys", 200)
	send("session.test.value", "/api/token/21/key/extra", 404)
	var err error
	a.bindings, err = openBindings(a.db, p)
	if err != nil {
		t.Fatal(err)
	}
	for k, id := range map[string]int64{one: 21, "sk-" + one: 21, two: 22} {
		c, s := a.identify(accessRequest(k))
		if s != 0 || c.uid != 11 || c.tid != id {
			t.Fatal("wrong identity", s, c)
		}
	}
	denied.Store(true)
	if _, s := a.identify(accessRequest(one)); s != 401 {
		t.Fatal("stale authorization")
	}
	if auth.Load() != 3 || reveals.Load() != 3 || modelCalls.Load() != 6 || history.Load() != 1 {
		t.Fatal("unexpected requests")
	}
	for _, suffix := range []string{"", "-wal", "-shm"} {
		data, _ := os.ReadFile(p + suffix)
		for _, secret := range []string{one, two, "session.test.value"} {
			if bytes.Contains(data, []byte(secret)) {
				t.Fatal("plaintext persisted")
			}
		}
	}
}
func TestHistoryBindingEvidence(t *testing.T) {
	for _, tc := range []struct {
		code int
		body string
		want int
	}{
		{200, `{"success":true,"data":[{"user_id":12,"token_id":21,"type":2},{"user_id":12,"token_id":21,"type":5}]}`, 0},
		{200, `{"success":true,"data":[]}`, 428},
		{200, `{"success":false,"data":[{"user_id":12,"token_id":21}]}`, 503},
		{200, `{"success":true,"data":[{"user_id":12,"token_id":21},{"user_id":14,"token_id":21}]}`, 503},
		{200, `{"success":true,"data":[{"user_id":12,"token_id":21},{"user_id":12,"token_id":30}]}`, 503},
		{200, `{"success":true,"data":[{"user_id":12,"token_id":0}]}`, 503},
		{200, "invalid", 503}, {307, "", 503}, {401, "", 401}, {403, "", 403}, {429, "", 429}} {
		var history atomic.Int32
		a, _ := bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
			if r.Method != "GET" {
				t.Error("identity used POST")
			}
			switch r.URL.Path {
			case "/v1/models":
				fmt.Fprint(w, `{"data":[{"id":"muse-video-2.0"}]}`)
			case "/api/log/token":
				history.Add(1)
				w.Header().Set("Location", "/no-redirect")
				w.WriteHeader(tc.code)
				fmt.Fprint(w, tc.body)
			default:
				t.Error("unexpected endpoint")
			}
		})
		n := 1
		if tc.want == 0 || tc.want == 428 {
			n = 16
		}
		var group sync.WaitGroup
		for i := 0; i < n; i++ {
			group.Add(1)
			go func() {
				defer group.Done()
				c, s := a.identify(accessRequest(strings.Repeat("z", 48)))
				if s != tc.want || s == 0 && (c.uid != 12 || c.tid != 21) {
					t.Error("unexpected identity", c, s)
				}
			}()
		}
		group.Wait()
		if history.Load() != 1 {
			t.Fatal("redundant history reads")
		}
	}
}
func TestBindingUpgradeConflictAndKeyLoss(t *testing.T) {
	a, p := bindingTestApp(t, nil)
	ctx := context.Background()
	tag := a.bindings.tag("key1")
	if err := a.saveBindings(ctx, map[string]identity{tag: {9, 10}}, "history"); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []map[string]identity{{tag: {9, 11}}, {tag: {8, 10}}, {a.bindings.tag("key2"): {9, 10}}, {tag: {8, 12}, a.bindings.tag("key3"): {8, 15}}} {
		if a.saveBindings(ctx, tc, "dashboard") == nil {
			t.Fatal("binding conflict")
		}
	}
	var n int
	if a.db.QueryRow("select count(*) from key_bindings").Scan(&n) != nil || n != 1 {
		t.Fatal("partial batch saved")
	}
	if checkBindings(a.db, p) != nil {
		t.Fatal("verification failed")
	}
	if e := os.WriteFile(p+".binding-key", make([]byte, 32), 0600); e != nil {
		t.Fatal(e)
	}
	if _, e := openBindings(a.db, p); e == nil {
		t.Fatal("wrong key")
	}
	if err := os.Remove(p + ".binding-key"); err != nil {
		t.Fatal(err)
	}
	if _, e := openBindings(a.db, p); e == nil {
		t.Fatal("secret silently regenerated")
	}
}

func TestVideoReadsUseOnlyAuthenticatedFetch(t *testing.T) {
	raw := strings.Repeat("z", 48)
	key := "sk-" + raw
	var hits atomic.Int32
	a, _ := bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.Header.Get("Authorization") != "Bearer "+key || r.URL.RawQuery != "" {
			t.Error("unexpected delegation")
		}
		switch r.URL.Path {
		case "/v1/models":
			fmt.Fprint(w, `{"data":[{"id":"muse-video-2.0"}]}`)
		case "/v1/videos/task_Demo":
			hits.Add(1)
			fmt.Fprint(w, `{"id":"task_Demo","object":"video","type":"video","model":"muse-video-2.0","status":"completed","progress":100,"data":{"url":"private"},"usage":{"seconds":4}}`)
		default:
			t.Error("unexpected endpoint", r.URL.Path)
		}
	})
	ctx := context.Background()
	if err := a.saveBindings(ctx, map[string]identity{a.bindings.tag(raw): {1, 2}}, "dashboard"); err != nil {
		t.Fatal(err)
	}
	if err := a.capture(ctx, []byte(`{"id":"task_Demo","model":"muse-video-2.0"}`), caller{uid: 1, tid: 2}); err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/v1/videos", "/muse/v1/videos/task_Demo", "/muse/v1/videos/task_Demo/content"} {
		r := httptest.NewRequest("GET", path, nil)
		r.Header = accessRequest(key).Header
		w := httptest.NewRecorder()
		a.ServeHTTP(w, r)
		if strings.HasSuffix(path, "/content") {
			if w.Code != 307 || w.Header().Get("Location") != "/v1/videos/task_Demo/content" {
				t.Fatal(path, w.Code)
			}
		} else if w.Code != 200 || strings.Contains(w.Body.String(), "private") || strings.Contains(w.Body.String(), "progress") || !strings.Contains(w.Body.String(), "/v1/videos/task_Demo/content") || !strings.Contains(w.Body.String(), "usage") {
			t.Fatal(path, w.Code, w.Body.String())
		}
	}
	if hits.Load() != 3 {
		t.Fatal("unexpected calls", hits.Load())
	}
}
