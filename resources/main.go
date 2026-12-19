// SPDX-License-Identifier: MIT
// Meta Resources sits behind a trusted Caddy route, never on a public port.
package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
)

const model = "muse-video-2.0"
const version = "2.2.0"
const maxReply = 3 << 20
const maxRequest = 96 << 20

var taskPath = regexp.MustCompile("^/(?:muse/)?v1/videos/(task_[a-zA-Z0-9_-]{1,180})$")
var taskID = regexp.MustCompile("^task_[a-zA-Z0-9_-]{1,180}$")
var token = regexp.MustCompile("(?i)^Bearer (?:sk-)?([a-zA-Z0-9]{32,96})$")
var projectID = regexp.MustCompile("^[a-zA-Z0-9_-]{1,64}$")
var domain = regexp.MustCompile("(?i)^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$")

type dict = map[string]any
type app struct {
	db                          *pgxpool.Pool
	base                        *url.URL
	transport                   *http.Transport
	slots                       chan struct{}
	maxFile, maxOwner, maxTotal int64
}
type caller struct {
	uid     int64
	project string
	reuse   bool
}

func jsonReply(w http.ResponseWriter, status int, item any) {
	h := w.Header()
	h.Set("Content-Type", "application/json")
	h.Set("Cache-Control", "private, no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(item)
}
func fail(w http.ResponseWriter, status int) {
	msg := map[int]string{400: "Invalid request, file type or cursor", 401: "Invalid API key", 403: "Video access required", 404: "Resource not found", 413: "Storage or input limit exceeded", 429: "Busy, retry later", 503: "Resource service unavailable"}
	jsonReply(w, status, dict{"error": dict{"message": msg[status], "type": "resource_error", "code": status}})
}
func bounded(r io.Reader, n int64) ([]byte, error) {
	b, e := io.ReadAll(io.LimitReader(r, n+1))
	if int64(len(b)) > n {
		return nil, errors.New("size limit")
	}
	return b, e
}

// The private Caddy route overwrites all routing and client IP headers.
// Never forward arbitrary headers to identity checks or follow a redirect.
func downstream(in, out *http.Request) {
	out.Host = in.Host
	out.Header.Set("Authorization", in.Header.Get("Authorization"))
	for _, k := range []string{"Forwarded", "True-Client-IP", "X-Forwarded-Host", "X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP", "X-Meta-Project", "X-Meta-Entry", "X-Edge-IP", "X-Forwarded-Proto"} {
		out.Header.Del(k)
	}
	if ip := net.ParseIP(in.Header.Get("X-Edge-IP")); ip != nil {
		for _, k := range []string{"X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP", "X-Edge-IP"} {
			out.Header.Set(k, ip.String())
		}
	}
	out.Header.Set("X-Forwarded-Proto", "https")
	out.Header.Set("X-Forwarded-Host", in.Host)
	out.Header.Set("Accept-Encoding", "identity")
}
func (a *app) get(r *http.Request, path string) ([]byte, int) {
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	u := *a.base
	u.Path = path
	req, err := http.NewRequestWithContext(ctx, "GET", u.String(), nil)
	if err != nil {
		return nil, 503
	}
	downstream(r, req)
	res, err := a.transport.RoundTrip(req)
	if err != nil {
		return nil, 503
	}
	defer res.Body.Close()
	b, err := bounded(res.Body, maxReply)
	if err != nil {
		return nil, 503
	}
	return b, res.StatusCode
}
func (a *app) identify(r *http.Request) (caller, int) {
	var c caller
	m := token.FindStringSubmatch(r.Header.Get("Authorization"))
	if len(m) != 2 || len(r.Header.Values("Authorization")) != 1 {
		return c, 401
	}
	if p := r.Header.Values("X-Meta-Project"); len(p) > 0 {
		if len(p) != 1 || !projectID.MatchString(p[0]) {
			return c, 400
		}
		c.project = p[0]
	}
	b, status := a.get(r, "/v1/models")
	if status == 401 || status == 403 || status == 429 {
		return c, status
	}
	var models struct {
		Data []struct {
			ID string `json:"id"`
		} `json:"data"`
	}
	if status != 200 || json.Unmarshal(b, &models) != nil {
		return c, 503
	}
	ok := false
	for _, v := range models.Data {
		if v.ID == model {
			ok = true
			break
		}
	}
	if !ok {
		return c, 403
	}
	hash := sha256.Sum256([]byte(m[1]))
	if err := a.db.QueryRow(r.Context(), "select coalesce(meta_resources.principal($1),0)", hash[:]).Scan(&c.uid); err != nil {
		return c, 503
	}
	if c.uid <= 0 {
		return c, 401
	}
	if c.project != "" {
		if err := a.db.QueryRow(r.Context(), "select can_reuse from meta_resources.members where project=$1 and user_id=$2", c.project, c.uid).Scan(&c.reuse); err != nil {
			return c, 404
		}
	}
	return c, 0
}
func publicLink(host, primary, compat, id string) string {
	host = strings.ToLower(strings.TrimSuffix(host, ":443"))
	if len(host) <= 253 && domain.MatchString(host) && taskID.MatchString(id) &&
		(strings.EqualFold(host, primary) || strings.EqualFold(host, compat)) {
		return "https://" + host + "/v1/videos/" + id + "/content"
	}
	return ""
}
func patchLink(b []byte, host, id, primary, compat string) []byte {
	link := publicLink(host, primary, compat, id)
	if link == "" {
		return b
	}
	var v dict
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	if dec.Decode(&v) != nil || v["id"] != id || v["object"] != "video" || v["status"] != "completed" || v["model"] != model {
		return b
	}
	data, ok := v["data"].(dict)
	if !ok {
		return b
	}
	if _, ok = data["url"].(string); !ok {
		return b
	}
	data["url"] = link
	out, e := json.Marshal(v)
	if e != nil {
		return b
	}
	return out
}
func (a *app) proxy(w http.ResponseWriter, r *http.Request, id string) {
	rp := httputil.ReverseProxy{Transport: a.transport, FlushInterval: -1,
		Rewrite: func(p *httputil.ProxyRequest) {
			p.SetURL(a.base)
			downstream(p.In, p.Out)
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, e error) { fail(w, 503) },
		ErrorLog:     log.New(io.Discard, "", 0),
	}
	if id != "" {
		rp.ModifyResponse = func(resp *http.Response) error {
			if resp.StatusCode != 200 || !strings.HasPrefix(resp.Header.Get("Content-Type"), "application/json") ||
				resp.ContentLength > maxReply || resp.Header.Get("Content-Encoding") != "" {
				return nil
			}
			var first, other string
			ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
			defer cancel()
			if a.db.QueryRow(ctx, "select coalesce(primary_domain,''),coalesce(compat_domain,'') from meta_resources.video where id=$1", id).Scan(&first, &other) != nil {
				return nil
			}
			if publicLink(r.Host, first, other, id) == "" {
				return nil
			}
			b, err := bounded(resp.Body, maxReply)
			resp.Body.Close()
			if err != nil {
				return err
			}
			b = patchLink(b, r.Host, id, first, other)
			resp.Body = io.NopCloser(bytes.NewReader(b))
			resp.ContentLength = int64(len(b))
			resp.Header.Set("Content-Length", strconv.Itoa(len(b)))
			resp.Header.Del("ETag")
			resp.Header.Set("Cache-Control", "private, no-store")
			return nil
		}
	}
	rp.ServeHTTP(w, r)
}
func (a *app) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	path := r.URL.Path
	if r.Method == "GET" && path == "/healthz" {
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
		defer cancel()
		var x int
		if a.db.QueryRow(ctx, "select 1 where not exists(select 1 from meta_resources.video limit 0) and not exists(select 1 from meta_resources.files limit 0)").Scan(&x) != nil {
			fail(w, 503)
			return
		}
		jsonReply(w, 200, dict{"version": version, "ok": true})
		return
	}
	if r.URL.RawPath != "" || strings.Contains(path, "//") || r.URL.IsAbs() {
		fail(w, 400)
		return
	}
	if m := taskPath.FindStringSubmatch(path); m != nil && r.Method == "GET" {
		a.proxy(w, r, m[1])
		return
	}
	w.Header().Set("Cache-Control", "private, no-store")
	if path == "/muse/v1/videos" && r.Method == "POST" {
		a.submit(w, r)
		return
	}
	isList := path == "/v1/videos" && r.Method == "GET"
	if !isList && path != "/v1/files" && !filePath.MatchString(path) {
		fail(w, 404)
		return
	}
	c, status := a.identify(r)
	if status != 0 {
		fail(w, status)
		return
	}
	switch {
	case isList:
		a.history(w, r, c)
	case path == "/v1/files" && r.Method == "GET":
		a.listFiles(w, r, c)
	case path == "/v1/files" && r.Method == "POST":
		a.upload(w, r, c)
	default:
		a.item(w, r, c)
	}
}
func setting(k string, d int64) int64 {
	if s := os.Getenv(k); s != "" {
		n, err := strconv.ParseInt(s, 10, 64)
		if err != nil || n <= 0 {
			log.Fatal("invalid " + k)
		}
		return n
	}
	return d
}
func main() {
	if len(os.Args) == 2 && os.Args[1] == "health" {
		client := http.Client{Timeout: 4 * time.Second}
		res, e := client.Get("http://127.0.0.1:8080/healthz")
		if e != nil || res.StatusCode != 200 {
			os.Exit(1)
		}
		return
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	raw, err := os.ReadFile(os.Getenv("DATABASE_URL_FILE"))
	if err != nil {
		log.Fatal("database secret unavailable")
	}
	cfg, err := pgxpool.ParseConfig(strings.TrimSpace(string(raw)))
	if err != nil || cfg.ConnConfig.User != "meta_resources_app" {
		log.Fatal("requires restricted database role")
	}
	cfg.MaxConns = 10
	cfg.ConnConfig.ConnectTimeout = 5 * time.Second
	db, err := pgxpool.NewWithConfig(ctx, cfg)
	if err != nil {
		log.Fatal("database unavailable")
	}
	defer db.Close()
	base, err := url.Parse(os.Getenv("NEW_API_URL"))
	if err != nil || base.Host == "" || base.User != nil || base.Path != "" || base.RawQuery != "" || base.Fragment != "" || base.Scheme != "http" {
		log.Fatal("set an internal HTTP New API origin")
	}
	tr := &http.Transport{MaxIdleConnsPerHost: 16, IdleConnTimeout: 60 * time.Second, ResponseHeaderTimeout: 5 * time.Minute, DisableCompression: true}
	if socket := os.Getenv("NEW_API_SOCKET"); socket != "" {
		tr.DialContext = func(ctx context.Context, _, _ string) (net.Conn, error) {
			return (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, "unix", socket)
		}
	}
	a := &app{db, base, tr, make(chan struct{}, 2), setting("MAX_FILE_BYTES", 16<<20), setting("MAX_ACCOUNT_BYTES", 256<<20), setting("MAX_STORAGE_BYTES", 4<<30)}
	if a.maxFile > 50<<20 || a.maxOwner < a.maxFile || a.maxTotal < a.maxOwner {
		log.Fatal("invalid storage limits")
	}
	server := http.Server{Addr: ":8080", Handler: a, ReadHeaderTimeout: 8 * time.Second, ReadTimeout: 2 * time.Minute, WriteTimeout: 6 * time.Minute, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 64 << 10, ErrorLog: log.New(io.Discard, "", 0)}
	go func() {
		t := time.NewTicker(10 * time.Minute)
		defer t.Stop()
		for {
			if _, e := db.Exec(ctx, "delete from meta_resources.files where expires_at<=extract(epoch from now())"); e != nil && ctx.Err() == nil {
				log.Println("expiry sweep failed")
			}
			select {
			case <-t.C:
			case <-ctx.Done():
				return
			}
		}
	}()
	go func() {
		if e := server.ListenAndServe(); e != nil && e != http.ErrServerClosed {
			log.Fatal("HTTP listener unavailable")
		}
	}()
	fmt.Println("Meta Resources", version)
	<-ctx.Done()
	s, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	_ = server.Shutdown(s)
}
