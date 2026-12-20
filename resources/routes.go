// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

const refreshInterval = 30 * time.Second

var scopedCredential = regexp.MustCompile("^nap_[A-Za-z0-9_-]{43}$")
var channelFile = regexp.MustCompile("^channel-([1-9][0-9]*)[.]key$")
var invalidRoute = errors.New("channel route unavailable")

// No stored dashboard login. Automatic mode reads a dedicated scoped token
// from a separate read-only mount; manual mode accepts only an explicit sync.
type routeTable struct {
	mu                     sync.RWMutex
	updating               sync.Mutex
	pool                   *playPool
	mode, folder, authFile string
	items                  map[int64]*probeOrigin
	deadline               time.Time
}

func (t *routeTable) automatic() bool { return t.mode != "manual" }

func proxyAddress(raw string) (*url.URL, error) {
	u, e := url.Parse(raw)
	if e != nil || u.Scheme != "socks5h" || u.Hostname() == "" || u.Opaque != "" || strings.ContainsAny(raw, "?#\\\r\n\t ") || (u.Path != "" && u.Path != "/") || u.RawPath != "" || strings.HasSuffix(u.Host, ":") {
		return nil, invalidRoute
	}
	host := strings.ToLower(u.Hostname())
	if ip, err := netip.ParseAddr(host); err == nil {
		if !publicMediaIP(ip) {
			return nil, invalidRoute
		}
	} else if !domain.MatchString(host) || len(host) > 253 {
		return nil, invalidRoute
	}
	port := u.Port()
	if port == "" {
		port = "1080"
	}
	n, err := strconv.Atoi(port)
	if err != nil || n < 1 || n > 65535 {
		return nil, invalidRoute
	}
	if u.User != nil {
		user := u.User.Username()
		pass, _ := u.User.Password()
		if user == "" || len(user) > 255 || len(pass) > 255 || strings.ContainsAny(user+pass, "\x00\r\n") {
			return nil, invalidRoute
		}
	}
	u.Host = net.JoinHostPort(host, port)
	u.Path = ""
	return u, nil
}

func (t *routeTable) client(id int64, row siteRow) (*probeOrigin, error) {
	var fields struct {
		Plugin string  `json:"task_plugin_key"`
		Proxy  *string `json:"proxy"`
	}
	if id <= 0 || row.ID != id || row.Type != 61 || row.Status != 1 ||
		(row.BaseURL != "" && strings.TrimSuffix(row.BaseURL, "/") != "https://api.meta.ai") ||
		json.Unmarshal([]byte(row.Setting), &fields) != nil || fields.Plugin != pluginKey {
		return nil, invalidRoute
	}
	var proxy *url.URL
	var err error
	mode := "direct"
	if fields.Proxy != nil && *fields.Proxy != "" {
		proxy, err = proxyAddress(*fields.Proxy)
		if err != nil {
			return nil, invalidRoute
		}
	} else if fields.Proxy != nil && t.mode == "inherit-ipv6" {
		mode = "ipv6"
	} else {
		// No reliable/explicit direct policy. Preserve the native download route.
		return nil, nil
	}
	fingerprint := sha256.Sum256([]byte(mode + "|" + fmt.Sprint(proxy)))
	if old := t.lookup(id); old != nil && old.fingerprint == fingerprint && !old.retired.Load() {
		return old, nil
	}
	o, e := makeOrigin(t.pool, mode, proxy)
	if e != nil {
		return nil, e
	}
	o.folder = t.folder
	o.fingerprint = fingerprint
	return o, nil
}

func (t *routeTable) lookup(id int64) *probeOrigin {
	o, _ := t.state(id)
	return o
}

// A known empty setting allows native forwarding. A broken or expired
// snapshot must never be mistaken for permission to use a different exit.
func (t *routeTable) state(id int64) (*probeOrigin, bool) {
	t.mu.RLock()
	defer t.mu.RUnlock()
	if !t.deadline.IsZero() && !time.Now().Before(t.deadline) {
		return nil, false
	}
	o, ok := t.items[id]
	return o, ok
}
func (t *routeTable) publish(next map[int64]*probeOrigin, now time.Time) {
	t.mu.Lock()
	old := t.items
	t.items = next
	t.deadline = time.Time{}
	if t.automatic() {
		t.deadline = now.Add(2 * refreshInterval)
	}
	for id, prev := range old {
		if prev != nil && prev != next[id] {
			prev.close()
		}
	}
	t.mu.Unlock()
	p := t.pool
	p.Lock()
	defer p.Unlock()
	var proxies int64
	for _, o := range next {
		if o != nil && o.viaProxy {
			proxies++
		}
	}
	p.stats["proxy_channels"] = proxies
	p.stats["route_channels"] = int64(len(next))
	changed := make(map[int64]bool)
	for id, previous := range old {
		if current, ok := next[id]; !ok || previous != current {
			changed[id] = true
		}
	}
	for id := range next {
		if _, ok := old[id]; !ok && old != nil {
			changed[id] = true
		}
	}
	if len(changed) > 0 {
		p.stats["route_changes"] += int64(len(changed))
		for _, s := range p.sessions {
			if changed[s.key.channel] || s.key.channel == 0 {
				s.retireLocked(true)
			}
		}
	}
}
func (t *routeTable) readToken() string {
	v := readCredential(t.authFile)
	if !scopedCredential.MatchString(v) {
		return ""
	}
	return v
}
func (a *app) routeAPI(ctx context.Context, token, path string, dst any) error {
	if token == "" {
		return invalidRoute
	}
	r, e := http.NewRequestWithContext(ctx, "GET", a.base.String(), nil)
	if e != nil {
		return invalidRoute
	}
	r.Header.Set("Authorization", "Bearer "+token)
	return a.api(r, path, dst)
}
func (t *routeTable) refresh(ctx context.Context, a *app, token string) error {
	t.updating.Lock()
	defer t.updating.Unlock()
	if t.automatic() {
		token = t.readToken()
	}
	ctx, cancel := context.WithTimeout(ctx, 20*time.Second)
	defer cancel()
	files, e := os.ReadDir(t.folder)
	next := map[int64]*probeOrigin{}
	failures := int64(0)
	if e != nil || token == "" {
		failures++
	} else {
		for _, file := range files {
			match := channelFile.FindStringSubmatch(file.Name())
			if match == nil {
				continue
			}
			id, err := strconv.ParseInt(match[1], 10, 64)
			if err != nil || readCredential(filepath.Join(t.folder, file.Name())) == "" {
				failures++
				continue
			}
			var row siteRow
			if a.routeAPI(ctx, token, "channel/"+match[1], &row) != nil {
				failures++
				continue
			}
			origin, err := t.client(id, row)
			if err != nil {
				failures++
				continue
			}
			next[id] = origin
		}
	}
	t.publish(next, time.Now())
	t.pool.Lock()
	t.pool.stats["route_failed_channels"] = failures
	t.pool.stats["route_ready"] = 0
	if len(next) > 0 && failures == 0 {
		t.pool.stats["route_ready"] = 1
	}
	t.pool.Unlock()
	if failures != 0 || len(next) == 0 {
		t.pool.count("route_sync_errors", 1)
		return invalidRoute
	}
	t.pool.count("route_syncs", 1)
	return nil
}
func (t *routeTable) run(ctx context.Context, a *app) {
	ticker := time.NewTicker(refreshInterval)
	defer ticker.Stop()
	defer t.publish(nil, time.Time{})
	for {
		if t.automatic() {
			_ = t.refresh(ctx, a, "")
		}
		select {
		case <-ctx.Done():
			return
		case <-ticker.C:
		}
	}
}

// For tasks captured before an admin sync, resolve the exact channel once.
// Never infer the serving channel from group order or try several credentials.
func (a *app) resolveRoute(ctx context.Context, k playKey) int64 {
	if k.channel > 0 {
		return k.channel
	}
	t := a.playback.routes
	if t == nil {
		return a.probeChannel(ctx, k)
	}
	if !t.automatic() || !taskID.MatchString(k.task) {
		return 0
	}
	defer a.playback.elapsed("resolve_route", time.Now())
	var answer struct {
		Total int
		Items []taskRow
	}
	if a.routeAPI(ctx, t.readToken(), "task?platform="+pluginKey+"&page_size=2&task_id="+url.QueryEscape(k.task), &answer) != nil || answer.Total != 1 || len(answer.Items) != 1 {
		return 0
	}
	task := answer.Items[0]
	if task.Task != k.task || task.Platform != pluginKey || task.User != k.user || task.Status != "SUCCESS" || task.Channel <= 0 {
		return 0
	}
	res, e := a.db.ExecContext(ctx, "update video set channel_id=? where id=? and owner_id=? and kind='video' and channel_id in (0,?) and exists (select 1 from sites where channel_id=?)", task.Channel, k.task, k.user, task.Channel, task.Channel)
	if e != nil {
		return 0
	}
	if n, e := res.RowsAffected(); e != nil || n != 1 {
		return 0
	}
	return task.Channel
}
