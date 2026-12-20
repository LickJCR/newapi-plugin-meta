// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync/atomic"
	"testing"
)

func TestVideoInterval(t *testing.T) {
	for _, tc := range []struct {
		spec       string
		start, end int64
	}{
		{"0-0", 0, 0}, {"00-04", 0, 4}, {"19-", 19, 19}, {"-2", 18, 19}, {"-21", 0, 19},
		{"7-23", 7, 19}, {"0-9223372036854775808", 0, 19}, {"-9999999999999999999999999", 0, 19},
	} {
		first, last, ok := videoInterval(tc.spec, 20)
		if !ok || first != tc.start || last != tc.end {
			t.Errorf("%q: %d..%d %v", tc.spec, first, last, ok)
		}
	}
	for _, v := range []string{"", "-0", "-", "--1", "1--2", "20-", "9223372036854775808-", "3-1", "01-+2", "a-3", "0 -4", "- 3"} {
		if _, _, ok := videoInterval(v, 20); ok {
			t.Errorf("accepted %q", v)
		}
	}
	if _, _, ok := videoInterval("0-", 0); ok {
		t.Fatal("empty file")
	}
}

func TestAuthorizedVideoRanges(t *testing.T) {
	const media = "0123456789abcdef"
	const path = "/v1/videos/task_example/content"
	const artifact = "/v1/tasks/task_example/artifacts/video/content"
	const modified = "Sun, 06 Nov 1994 08:49:37 GMT"
	var downloads atomic.Int32
	a, _ := bindingTestApp(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/v1/models" {
			if r.Header.Get("Range") != "" || r.Header.Get("If-Range") != "" {
				t.Error("identity probe received a range")
			}
			fmt.Fprint(w, `{"data":[{"id":"muse-video-2.0"}]}`)
			return
		}
		if (r.URL.Path != path && r.URL.Path != artifact) || r.URL.RawQuery != "" || r.Header.Get("Accept-Encoding") != "identity" {
			t.Error("origin mismatch")
			w.WriteHeader(500)
			return
		}
		downloads.Add(1)
		h := w.Header()
		h.Set("Content-Type", "video/mp4")
		h.Set("ETag", `"test"`)
		h.Set("Last-Modified", modified)
		h.Set("Cache-Control", "public")
		switch r.Header.Get("X-Fixture") {
		case "native":
			if r.Header.Get("Range") != "bytes=4-6" {
				t.Error("range not forwarded")
			}
			h.Set("Content-Range", "bytes 4-6/16")
			w.WriteHeader(206)
			fmt.Fprint(w, "456")
			return
		case "gone":
			h.Set("Content-Type", "application/json")
			w.WriteHeader(410)
			fmt.Fprint(w, "{}")
			return
		case "chunked":
			w.(http.Flusher).Flush()
		case "octet":
			h.Set("Content-Type", "application/octet-stream")
		case "unvalidated":
			h.Del("ETag")
			h.Del("Last-Modified")
		case "full":
			if r.Header.Get("Range") != "" || r.Header.Get("If-Range") != "" {
				t.Error("ambiguous conditional forwarded")
			}
		}
		fmt.Fprint(w, media)
	})
	key, other := strings.Repeat("a", 48), strings.Repeat("b", 48)
	ctx := context.Background()
	err := a.saveBindings(ctx, map[string]identity{a.bindings.tag(key): {1, 7}, a.bindings.tag(other): {1, 8}}, "dashboard")
	if err != nil {
		t.Fatal(err)
	}
	if err = a.capture(ctx, []byte(`{"id":"task_example","object":"video","model":"muse-video-2.0","status":"completed"}`), caller{uid: 1, tid: 7}); err != nil {
		t.Fatal(err)
	}
	if err = setMode(ctx, a.db, 1, 1, "token"); err != nil {
		t.Fatal(err)
	}
	request := func(method, target, k, spec, validator, fixture string) *httptest.ResponseRecorder {
		r := httptest.NewRequest(method, target+"?grant=ignored", nil)
		if k != "" {
			r.Header.Set("Authorization", "Bearer sk-"+k)
		}
		if spec != "" {
			r.Header.Set("Range", spec)
		}
		if validator != "" {
			r.Header.Set("If-Range", validator)
		}
		r.Header.Set("X-Fixture", fixture)
		w := httptest.NewRecorder()
		a.ServeHTTP(w, r)
		return w
	}
	for _, url := range []string{path, artifact} {
		for _, m := range []string{"GET", "HEAD"} {
			for k, status := range map[string]int{"": 401, other: 404} {
				w := request(m, url, k, "bytes=0-0", "", "")
				if w.Code != status || w.Header().Get("Content-Range") != "" {
					t.Fatalf("unauthorized %d", w.Code)
				}
			}
		}
	}
	if downloads.Load() != 0 {
		t.Fatal("unauthorized download touched origin")
	}
	for _, tc := range []struct {
		spec, validator, fixture string
		code                     int
		part, cr                 string
	}{
		{"", "", "", 200, media, ""},
		{"bytes=4-6", "", "native", 206, "456", "bytes 4-6/16"},
		{"bytes=4-6", "", "", 206, "456", "bytes 4-6/16"},
		{"bytes=12-", "", "chunked", 206, "cdef", "bytes 12-15/16"},
		{"bytes=-4", "", "octet", 206, "cdef", "bytes 12-15/16"},
		{"BYTES=12-100", "", "", 206, "cdef", "bytes 12-15/16"},
		{"bytes=0-", "", "", 206, media, "bytes 0-15/16"},
		{"bytes=16-", "", "", 416, "", "bytes */16"},
		{"bytes=8-1", "", "", 416, "", "bytes */16"},
		{"bytes=-0", "", "", 416, "", "bytes */16"},
		{"bytes=1-2,9-10", "", "full", 200, media, ""},
		{"items=1-2", "", "full", 200, media, ""},
		{"bytes=0-1", `"test"`, "full", 206, "01", "bytes 0-1/16"},
		{"bytes=0-1", `"test"`, "unvalidated", 200, media, ""},
		{"bytes=0-1", `"stale"`, "full", 200, media, ""},
		{"bytes=0-1", `W/"test"`, "full", 200, media, ""},
		{"bytes=0-1", modified, "full", 206, "01", "bytes 0-1/16"},
		{"bytes=0-1", "", "gone", 410, "{}", ""},
	} {
		w := request("GET", path, key, tc.spec, tc.validator, tc.fixture)
		h := w.Header()
		if w.Code != tc.code || w.Body.String() != tc.part || h.Get("Content-Range") != tc.cr || h.Get("Cache-Control") != "private, no-store" {
			t.Errorf("%+v: got %d %q %q", tc, w.Code, w.Body.String(), h.Get("Content-Range"))
		}
		if tc.code != 410 && (h.Get("Accept-Ranges") != "bytes" || h.Get("Content-Length") != strconv.Itoa(len(tc.part))) {
			t.Errorf("headers %+v: %v", tc, h)
		}
	}
	if len(chunkedSlots) != 0 {
		t.Fatal("unknown-length buffer leaked")
	}
	func() {
		for i := 0; i < cap(chunkedSlots); i++ {
			chunkedSlots <- struct{}{}
			defer func() { <-chunkedSlots }()
		}
		w := request("GET", path, key, "bytes=2-4", "", "chunked")
		if w.Code != 200 || w.Body.String() != media || w.Header().Get("Content-Range") != "" {
			t.Fatal("buffer exhaustion must preserve complete representation")
		}
	}()
	w := request("HEAD", path, key, "bytes=1-2", "", "full")
	if w.Code != 200 || w.Body.Len() != 0 || w.Header().Get("Content-Length") != "16" || w.Header().Get("Accept-Ranges") != "bytes" {
		t.Fatal("bad HEAD")
	}
	if w = request("GET", artifact, key, "bytes=-1", "", ""); w.Code != 206 || w.Body.String() != "f" {
		t.Fatal("artifact")
	}
}

func TestVideoStreamingBounds(t *testing.T) {
	// A simulated 2 GiB representation has only 10 bytes available so far.
	// Reading past the requested offset would fail this test.
	src := bytes.NewReader([]byte("0123456789"))
	resp := &http.Response{Header: make(http.Header), ContentLength: 2 << 30, Body: io.NopCloser(src)}
	if err := sliceVideo(resp, "2-5"); err != nil {
		t.Fatal(err)
	}
	got, err := io.ReadAll(resp.Body)
	resp.Body.Close()
	if err != nil || string(got) != "2345" || src.Len() != 4 {
		t.Fatal("read beyond range")
	}
	resp = &http.Response{Header: make(http.Header), ContentLength: 200, Body: io.NopCloser(strings.NewReader("abc"))}
	if err = sliceVideo(resp, "99-"); err == nil {
		t.Fatal("truncated prefix was accepted")
	}
}
