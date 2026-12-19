// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net/http"
	"net/http/httputil"
	"os"
	"regexp"
	"strconv"
	"sync"
	"time"

	"golang.org/x/sync/singleflight"
)

// This table belongs to the resource store only. Keep the 2.3.0 schema usable
// for rollback. An existing binding may never change owners, even on replay.
const bindingDDL = `
CREATE TABLE IF NOT EXISTS binding_site (
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), marker BLOB NOT NULL CHECK(length(marker)=32));
CREATE TABLE IF NOT EXISTS key_bindings (
 tag BLOB PRIMARY KEY NOT NULL CHECK(length(tag)=32),
 owner_id INTEGER NOT NULL CHECK(owner_id>0),
 token_id INTEGER UNIQUE NOT NULL CHECK(token_id>0),
 source TEXT NOT NULL CHECK(source in ('dashboard','history')),
 created_at INTEGER NOT NULL DEFAULT (unixepoch()));`

var revealPath = regexp.MustCompile(`^/api/token/(?:([1-9][0-9]*)/key|batch/keys)$`)
var fullKey = regexp.MustCompile(`^(?:sk-)?([a-zA-Z0-9]{32,96})$`)
var errIdentity = errors.New("invalid identity evidence or binding conflict")

type bindings struct {
	secret  []byte
	lookups singleflight.Group
	mu      sync.Mutex
	misses  map[string]time.Time
}
type identity struct {
	User  int64 `json:"user_id"`
	Token int64 `json:"token_id"`
}

func (s *bindings) mac(value string) []byte {
	h := hmac.New(sha256.New, s.secret)
	io.WriteString(h, value)
	return h.Sum(nil)
}
func (s *bindings) tag(raw string) string {
	return string(s.mac("meta/key/v1/" + raw))
}

// Keep the random site secret separate from SQLite. A missing/mismatched
// secret on a previously initialized site must never result in a blank identity map.
func bindingFile(db *sql.DB, path string, create bool) (*bindings, error) {
	var count int
	if err := db.QueryRow("select count(*) from sqlite_master where type='table' and name in ('binding_site','key_bindings')").Scan(&count); err != nil {
		return nil, err
	}
	if count == 1 {
		return nil, errors.New("incomplete binding schema")
	}
	name := path + ".binding-key"
	if count == 0 && !create {
		return nil, nil
	}
	if count == 0 {
		if _, e := os.Lstat(name); errors.Is(e, os.ErrNotExist) {
			key := make([]byte, 32)
			if _, e = rand.Read(key); e != nil {
				return nil, e
			}
			f, err := os.OpenFile(name, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
			if err != nil {
				return nil, err
			}
			_, err = f.Write(key)
			if err == nil {
				err = f.Sync()
			}
			if closeErr := f.Close(); err == nil {
				err = closeErr
			}
			if err != nil {
				return nil, err
			}
		}
	}
	info, err := os.Lstat(name)
	if err != nil || !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() != 32 {
		return nil, errors.New("restore the original .binding-key with mode 0600")
	}
	key, err := os.ReadFile(name)
	if err != nil || len(key) != 32 {
		return nil, errors.New("invalid binding key")
	}
	s := &bindings{secret: key, misses: map[string]time.Time{}}
	marker := s.mac("meta/site/v1")
	if count == 0 {
		tx, err := db.Begin()
		if err != nil {
			return nil, err
		}
		defer tx.Rollback()
		if _, err = tx.Exec(bindingDDL); err != nil {
			return nil, err
		}
		if _, err = tx.Exec("insert into binding_site values(1,?)", marker); err != nil {
			return nil, err
		}
		if err = tx.Commit(); err != nil {
			return nil, err
		}
	}
	var saved []byte
	if db.QueryRow("select marker from binding_site where singleton=1").Scan(&saved) != nil || !hmac.Equal(marker, saved) {
		return nil, errors.New("binding key does not match this SQLite file")
	}
	return s, nil
}
func openBindings(db *sql.DB, path string) (*bindings, error) { return bindingFile(db, path, true) }
func checkBindings(db *sql.DB, path string) error {
	s, err := bindingFile(db, path, false)
	if err != nil || s == nil {
		return err
	}
	var n, old int
	if err = db.QueryRow("select count(*),count(*) filter(where source='history') from key_bindings").Scan(&n, &old); err == nil {
		fmt.Printf("bindings=%d history_bindings=%d\n", n, old)
	}
	return err
}
func (a *app) saveBindings(ctx context.Context, pairs map[string]identity, source string) error {
	if len(pairs) == 0 {
		return errIdentity
	}
	tx, err := a.db.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	for tag, id := range pairs {
		if id.User <= 0 || id.Token <= 0 || len(tag) != 32 {
			return errIdentity
		}
		if _, err = tx.ExecContext(ctx, "insert into key_bindings(tag,owner_id,token_id,source) values(?,?,?,?) on conflict do nothing", []byte(tag), id.User, id.Token, source); err != nil {
			return err
		}
		var got identity
		if err = tx.QueryRowContext(ctx, "select owner_id,token_id from key_bindings where tag=?", []byte(tag)).Scan(&got.User, &got.Token); err != nil || got != id {
			return errIdentity
		}
	}
	return tx.Commit()
}
func (a *app) lookup(ctx context.Context, tag string) (identity, error) {
	var id identity
	err := a.db.QueryRowContext(ctx, "select owner_id,token_id from key_bindings where tag=?", []byte(tag)).Scan(&id.User, &id.Token)
	return id, err
}

// Only a successful stock key reveal can populate this path. The dashboard
// request body, client-provided user IDs and token names are never evidence.
func (a *app) enroll(r *http.Request, body []byte) error {
	var out struct {
		Success bool
		Data    struct {
			Key  string
			Keys map[string]string
		}
	}
	m := revealPath.FindStringSubmatch(r.URL.Path)
	if len(m) != 2 || json.Unmarshal(body, &out) != nil || !out.Success {
		return errIdentity
	}
	keys := out.Data.Keys
	if m[1] != "" {
		keys = map[string]string{m[1]: out.Data.Key}
	}
	if len(keys) == 0 || len(keys) > 100 {
		return errIdentity
	}
	var user managementUser
	if a.api(r, "user/self", &user) != nil || user.Status != 1 || user.ID <= 0 {
		return errIdentity
	}
	pairs := make(map[string]identity, len(keys))
	for k, v := range keys {
		tid, err := strconv.ParseInt(k, 10, 64)
		match := fullKey.FindStringSubmatch(v)
		if err != nil || tid <= 0 || strconv.FormatInt(tid, 10) != k || len(match) != 2 {
			return errIdentity
		}
		pairs[a.bindings.tag(match[1])] = identity{user.ID, tid}
	}
	if len(pairs) != len(keys) {
		return errIdentity
	}
	return a.saveBindings(r.Context(), pairs, "dashboard")
}
func (a *app) reveal(w http.ResponseWriter, r *http.Request) {
	if len(r.Header.Values("Authorization")) != 1 || r.Header.Get("Authorization") == "" {
		fail(w, 401)
		return
	}
	// The same Authorization must be the only credential for both upstream
	// requests. Do not trust cookies or user-selected identity/forwarding headers.
	rp := httputil.ReverseProxy{Transport: a.transport, ErrorLog: log.New(io.Discard, "", 0),
		Rewrite: func(p *httputil.ProxyRequest) {
			p.SetURL(a.base)
			p.Out.Header = make(http.Header)
			for _, k := range []string{"Origin", "Content-Type", "Content-Encoding", "Accept-Language", "User-Agent"} {
				if v := p.In.Header.Get(k); v != "" {
					p.Out.Header.Set(k, v)
				}
			}
			downstream(p.In, p.Out)
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, e error) { fail(w, 503) },
		ModifyResponse: func(resp *http.Response) error {
			resp.Header.Set("Cache-Control", "private, no-store")
			resp.Header.Del("X-Meta-Binding")
			if resp.StatusCode != 200 {
				return nil
			}
			b, err := bounded(resp.Body, 256<<10)
			resp.Body.Close()
			if err != nil {
				return err
			}
			resp.Body = io.NopCloser(bytes.NewReader(b))
			// Preserve the original New API response even if enrollment is unavailable.
			if a.enroll(r, b) == nil {
				resp.Header.Set("X-Meta-Binding", "bound")
			} else {
				resp.Header.Set("X-Meta-Binding", "pending")
			}
			return nil
		},
	}
	rp.ServeHTTP(w, r)
}

type lookupResult struct {
	id     identity
	status int
}

// Limit legacy log reads even for a Key with no consumption at all. A later
// dashboard reveal takes precedence immediately, including during cooldown.
func (s *bindings) cooldown(tag string, add bool) bool {
	s.mu.Lock()
	defer s.mu.Unlock()
	now := time.Now()
	if now.Before(s.misses[tag]) {
		return true
	}
	if add {
		if len(s.misses) >= 4096 {
			for k, expires := range s.misses {
				if !expires.After(now) {
					delete(s.misses, k)
				}
			}
		}
		if len(s.misses) < 4096 {
			s.misses[tag] = now.Add(10 * time.Minute)
		}
	}
	return false
}
func (a *app) resolve(r *http.Request, raw string) (int64, int64, int) {
	if a.bindings == nil {
		return 0, 0, 503
	}
	tag := a.bindings.tag(raw)
	v, _, _ := a.bindings.lookups.Do(tag, func() (any, error) {
		id, err := a.lookup(r.Context(), tag)
		if err == nil {
			return lookupResult{id, 0}, nil
		}
		if !errors.Is(err, sql.ErrNoRows) {
			return lookupResult{status: 503}, nil
		}
		if a.bindings.cooldown(tag, false) {
			return lookupResult{status: 428}, nil
		}
		return a.historicalIdentity(r, tag), nil
	})
	res := v.(lookupResult)
	return res.id.User, res.id.Token, res.status
}
func (a *app) historicalIdentity(r *http.Request, tag string) lookupResult {
	// The gateway's token-scoped endpoint is independent of the model request
	// quota but has its own management rate limits. Never call it on a hit.
	b, status := a.get(r, "/api/log/token")
	if status == 401 || status == 403 || status == 429 {
		return lookupResult{status: status}
	}
	var reply struct {
		Success bool
		Data    []identity
	}
	if status != 200 || json.Unmarshal(b, &reply) != nil || !reply.Success {
		return lookupResult{status: 503}
	}
	if len(reply.Data) == 0 {
		a.bindings.cooldown(tag, true)
		return lookupResult{status: 428}
	}
	id := reply.Data[0]
	for _, v := range reply.Data {
		if v != id || v.User <= 0 || v.Token <= 0 {
			return lookupResult{status: 503}
		}
	}
	if a.saveBindings(r.Context(), map[string]identity{tag: id}, "history") != nil {
		return lookupResult{status: 503}
	}
	return lookupResult{id, 0}
}
