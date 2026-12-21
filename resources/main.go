// SPDX-License-Identifier: MIT
// Meta Resources sits behind a trusted Caddy route, never on a public port.
package main

import (
	"bytes"
	"context"
	"database/sql"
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
)

const model = "muse-video-2.0"
const version = "2.3.11"
const maxReply = 3 << 20
const maxRequest = 96 << 20

var taskPath = regexp.MustCompile("^/(?:muse/)?v1/videos/(task_[a-zA-Z0-9_-]{1,180})$")
var taskID = regexp.MustCompile("^task_[a-zA-Z0-9_-]{1,180}$")
var token = regexp.MustCompile("(?i)^Bearer (?:sk-)?([a-zA-Z0-9]{32,96})$")
var projectID = regexp.MustCompile("^[a-zA-Z0-9_-]{1,64}$")
var domain = regexp.MustCompile("(?i)^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$")

type dict = map[string]any
type app struct {
	downloads                   transferBook
	vault                       *vault
	db                          *sql.DB
	base                        *url.URL
	transport                   *http.Transport
	slots                       chan struct{}
	maxFile, maxOwner, maxTotal int64
	bindings                    *bindings
	playback                    *playPool
}
type caller struct {
	uid, tid int64
	project  string
	reuse    bool
}

func jsonReply(w http.ResponseWriter, status int, item any) {
	h := w.Header()
	h.Set("Content-Type", "application/json")
	h.Set("Cache-Control", "private, no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(item)
}
func fail(w http.ResponseWriter, status int) {
	if status == http.StatusPreconditionRequired {
		jsonReply(w, status, dict{"error": dict{"type": "resource_error", "code": "key_binding_required", "message": "Open API Keys on the main site and reveal or copy this key once, then retry."}})
		return
	}
	msg := map[int]string{400: "Invalid request, file type or cursor", 401: "Invalid API key", 403: "Video access required", 404: "Resource not found", 413: "Storage or input limit exceeded", 410: "Resource expired", 429: "Busy, retry later", 503: "Resource service unavailable"}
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
	out.Header.Del(downloadHeader)
	if id, ok := in.Context().Value(downloadContext{}).(string); ok && strings.HasSuffix(in.URL.Path, "/content") && strings.HasSuffix(out.URL.Path, "/content") {
		out.Header.Set(downloadHeader, id)
	}
	out.Header.Set("Authorization", in.Header.Get("Authorization"))
	for _, k := range []string{"Forwarded", "True-Client-IP", "X-Forwarded-Host", "X-Forwarded-For", "X-Real-IP", "CF-Connecting-IP", "X-Meta-Project", "X-Meta-Entry", "X-User-ID", "New-Api-User", "X-Token-ID", "Cookie", "X-Goog-Api-Key", "X-Api-Key", "Sec-WebSocket-Protocol", "Mj-Api-Secret", "X-Edge-IP", "X-Forwarded-Proto"} {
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
func (a *app) get(r *http.Request, path string) ([]byte, int) { return a.internal(r, "GET", path, nil) }
func (a *app) internal(r *http.Request, method, path string, body []byte) ([]byte, int) {
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Second)
	defer cancel()
	u := *a.base
	u.Path, u.RawQuery, _ = strings.Cut(path, "?")
	req, err := http.NewRequestWithContext(ctx, method, u.String(), bytes.NewReader(body))
	if err != nil {
		return nil, 503
	}
	downstream(r, req)
	if method == "POST" && strings.HasPrefix(path, "/api/channel/") && strings.HasSuffix(path, "/key") {
		req.Header.Set("X-Security-Proof", r.Header.Get("X-Security-Proof"))
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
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
	c.uid, c.tid, status = a.resolve(r, m[1])
	if status != 0 {
		return c, status
	}
	if c.project != "" {
		e := a.db.QueryRowContext(r.Context(), "select can_reuse from members where project=?1 and user_id=?2 and not exists(select 1 from policies where user_id=?2 and mode='token')", c.project, c.uid).Scan(&c.reuse)
		if e == sql.ErrNoRows {
			return c, 404
		}
		if e != nil {
			return c, 503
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
func (a *app) reverseProxy() *httputil.ReverseProxy {
	return &httputil.ReverseProxy{Transport: a.transport, FlushInterval: -1,
		Rewrite: func(p *httputil.ProxyRequest) {
			p.SetURL(a.base)
			downstream(p.In, p.Out)
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, e error) { fail(w, 503) },
		ErrorLog:     log.New(io.Discard, "", 0),
	}
}
func (a *app) proxy(w http.ResponseWriter, r *http.Request, id string, creator *caller) {
	rp := a.reverseProxy()
	if creator != nil || id != "" {
		rp.ModifyResponse = func(resp *http.Response) error {
			standardError := creator != nil && r.Method == http.MethodPost && standardSubmit(r.URL.Path) &&
				resp.StatusCode >= 400 && resp.StatusCode <= 599
			if (!standardError && resp.StatusCode/100 != 2) || !strings.HasPrefix(resp.Header.Get("Content-Type"), "application/json") ||
				resp.ContentLength > maxReply || resp.Header.Get("Content-Encoding") != "" {
				return nil
			}
			b, err := bounded(resp.Body, maxReply)
			resp.Body.Close()
			if err != nil {
				return err
			}
			if standardError {
				replacement, changed := translateSubmitError(resp.StatusCode, b)
				resp.Body = io.NopCloser(bytes.NewReader(replacement))
				if changed {
					setBodyLength(resp, len(replacement))
				}
				return nil
			}
			ctx, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), 6*time.Second)
			defer cancel()
			if creator != nil {
				// Preserve a successful task id even if SQLite ran out of space after submission.
				// An operator can backfill from the task and consumption APIs. Never replay a POST.
				if e := a.capture(ctx, b, *creator); e != nil {
					log.Print("task index write failed, run sync")
					resp.Header.Set("X-Meta-Index", "sync-required")
				}
			} else {
				a.refresh(ctx, id, b)
				if c, ok := r.Context().Value(warmCaller{}).(caller); ok {
					a.warm(r, c, id, b)
				}
				first, other := a.domains(ctx, id)
				b = patchLink(b, r.Host, id, first, other)
				if c, ok := r.Context().Value(warmCaller{}).(caller); ok {
					b = a.readyLink(r, c, id, b)
				}
			}
			resp.Body = io.NopCloser(bytes.NewReader(b))
			setBodyLength(resp, len(b))
			return nil
		}
	}
	rp.ServeHTTP(w, r)
}
func (a *app) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	path := r.URL.Path
	if r.Method == "GET" && path == "/internal/playback" {
		remote, _, _ := net.SplitHostPort(r.RemoteAddr)
		if !net.ParseIP(remote).IsLoopback() || r.Host != "127.0.0.1:8080" {
			fail(w, 404)
			return
		}
		stats := a.playback.snapshot()
		if a.playback != nil {
			stats["downloads"] = a.downloads.summary()
		}
		if v := a.variants(); v != nil {
			stats["preview"] = v.summary(0)
		}
		jsonReply(w, 200, stats)
		return
	}
	if r.Method == "GET" && path == "/healthz" {
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
		defer cancel()
		var x int
		if a.db.QueryRowContext(ctx, "select 1 from (select * from policies,files,video,members,shares,sites,key_bindings limit 0) union all select 1").Scan(&x) != nil {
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
	w.Header().Set("Cache-Control", "private, no-store")
	if r.Method == http.MethodPost && revealPath.MatchString(path) {
		a.reveal(w, r)
		return
	}
	if path == "/meta-admin/users" {
		a.admin(w, r)
		return
	}
	if a.videoRoute(w, r) {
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
	if len(os.Args) == 2 && (os.Args[1] == "health" || os.Args[1] == "playback-stats") {
		path := "/healthz"
		if os.Args[1] == "playback-stats" {
			path = "/internal/playback"
		}
		client := http.Client{Timeout: 4 * time.Second}
		res, e := client.Get("http://127.0.0.1:8080" + path)
		if e != nil || res.StatusCode != 200 {
			os.Exit(1)
		}
		defer res.Body.Close()
		var dst io.Writer = io.Discard
		if path != "/healthz" {
			dst = os.Stdout
		}
		if _, e := io.Copy(dst, res.Body); e != nil {
			os.Exit(1)
		}
		return
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	path := os.Getenv("META_DB_PATH")
	if path == "" {
		path = "/data/meta.db"
	}
	args := os.Args[1:]
	if len(args) == 1 && args[0] == "snapshot" {
		if info, e := os.Stdout.Stat(); e != nil || info.Mode()&os.ModeCharDevice != 0 {
			log.Fatal("snapshot requires a private output stream")
		}
		deadline, cancel := context.WithTimeout(ctx, 3*time.Minute)
		defer cancel()
		if e := onlineSnapshot(deadline, path, "/previews", os.Stdout); e != nil {
			log.Fatal("SQLite snapshot failed: ", e)
		}
		return
	}
	init := len(args) == 1 && args[0] == "init"
	db, err := openDB(path, init)
	if err != nil {
		log.Fatal("SQLite unavailable, check the data mount and initialization: ", err)
	}
	defer db.Close()
	if init {
		fmt.Println("SQLite initialized")
		return
	}
	if len(args) > 0 && args[0] != "sync" {
		switch args[0] {
		case "import":
			err = importLegacy(db, os.Stdin)
		case "verify":
			var x string
			err = db.QueryRow("pragma integrity_check").Scan(&x)
			if err == nil && x != "ok" {
				err = errors.New("SQLite integrity check failed")
			}
			if err == nil {
				err = checkBindings(db, path)
				if err == nil {
					err = totals(db)
				}
			}
		default:
			err = operator(db, args)
		}
		if err != nil {
			log.Fatal(err)
		}
		return
	}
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
	a := &app{
		db: db, base: base, transport: tr, slots: make(chan struct{}, 2),
		maxFile:  setting("MAX_FILE_BYTES", 16<<20),
		maxOwner: setting("MAX_ACCOUNT_BYTES", 256<<20),
		maxTotal: setting("MAX_STORAGE_BYTES", 4<<30),
	}
	if len(args) > 0 {
		if err = a.sync(ctx, os.Stdin); err != nil {
			log.Fatal(err)
		}
		return
	}
	if a.maxFile > 50<<20 || a.maxOwner < a.maxFile || a.maxTotal < a.maxOwner {
		log.Fatal("invalid storage limits")
	}
	a.bindings, err = openBindings(db, path)
	if err != nil {
		log.Fatal("Identity storage unavailable: ", err)
	}
	if site := os.Getenv("META_VAULT_SITE"); site != "" {
		a.vault, err = openVault("/run/meta-vault", "/run/meta-master/site.key", site, os.Getenv("META_PRIMARY"), os.Getenv("META_COMPAT"))
		if err != nil {
			log.Fatal(badVault)
		}
	}
	switch os.Getenv("META_PLAYBACK") {
	case "", "on":
		a.playback = newPlayPool(ctx, defaultPlayLimits())
		a.playback.vault = a.vault
		a.playback.noBoost = os.Getenv("META_ADAPTIVE") == "off"
		if mode := os.Getenv("META_PROBE_ORIGIN"); mode != "" && mode != "off" {
			configured := mode
			if mode == "inherit" || mode == "inherit-ipv6" || mode == "manual" {
				mode = "direct"
			}
			a.playback.origin, err = newProbeOrigin(a.playback, mode)
			if err != nil {
				log.Fatal(err)
			}
			defer a.playback.origin.close()
			lookup := os.Getenv("META_TASK_LOOKUP")
			if lookup == "on" || lookup == "" && (a.vault != nil || configured == "inherit" || configured == "inherit-ipv6") {
				authFile := ""
				if configured == "inherit" || configured == "inherit-ipv6" {
					authFile = "/run/meta-route/access.token"
				}
				if lookup == "on" {
					authFile = "/run/meta-task/access.token"
				}
				a.playback.resolver = newTaskResolver(authFile)
				go a.runTaskResolver(ctx)
			}
			if configured != mode {
				a.playback.routes = &routeTable{pool: a.playback, mode: configured, folder: probeDirectory, authFile: "/run/meta-route/access.token"}
				go a.playback.routes.run(ctx, a)
			}
		}
	case "off":
	default:
		log.Fatal("invalid META_PLAYBACK")
	}
	if a.playback != nil {
		if _, e := os.Stat("/previews"); e == nil {
			a.playback.preview, err = newPreviews(a.playback, db, "/previews", encoder{ffmpeg: "/ffmpeg", ffprobe: "/ffprobe"})
			if err != nil {
				log.Fatal("playback cache initialization failed")
			}
			defer func() { stop(); <-a.playback.preview.done }()
		}
	}
	addr := ":8080"
	if os.Getenv("META_LOOPBACK_ONLY") == "1" {
		addr = "127.0.0.1:8080"
	}
	server := http.Server{Addr: addr, Handler: a, ReadHeaderTimeout: 8 * time.Second, ReadTimeout: 2 * time.Minute, WriteTimeout: 6 * time.Minute, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 64 << 10, ErrorLog: log.New(io.Discard, "", 0)}
	go func() {
		t := time.NewTicker(10 * time.Minute)
		defer t.Stop()
		for {
			if _, e := db.ExecContext(ctx, "delete from files where expires_at<=unixepoch()"); e != nil && ctx.Err() == nil {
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
