// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"
)

type previewConfig struct {
	Mode    string     `json:"mode"`
	Quality int        `json:"quality"`
	Hours   int        `json:"hours"`
	MiB     int64      `json:"mib"`
	Tuning  seekTuning `json:"tuning"`
}

func (c previewConfig) valid() bool {
	return c.Tuning.valid() && (c.Mode == "off" || c.Mode == "demand" || c.Mode == "early") && (c.Quality == 540 || c.Quality == 720) && c.Hours >= 1 && c.Hours <= 168 && c.MiB >= 128 && c.MiB <= 51200
}

type previewEntry struct {
	path, version, source string
	duration              float64
	points                []seekPoint
	stamps                [4]headStamp
	epoch                 uint64
	slot                  int
	checks                map[seekScope]*verifyFlight
	cursors               [4]seekCursor
	jumps                 [4]jumpMark
	jumpSlot              int
	index                 int
	size                  int64
	created, used         time.Time
	refs                  int
	drop                  bool
}
type previewJob struct {
	key     playKey
	quality int
	profile string
	src     []byte
	source  string
}
type previews struct {
	sync.Mutex
	ctx          context.Context
	dir          string
	db           *sql.DB
	cfg          previewConfig
	modes        map[int64]string
	entries      map[playKey]*previewEntry
	pending      map[playKey]bool
	queue        chan previewJob
	warming      map[playKey]bool
	bytes, work  int64
	stats        map[string]int64
	receipts     [64]playReceipt
	receiptNext  uint64
	receiptEpoch uint64
	encoder      encoder
	done         chan struct{}
}

func newPreviews(p *playPool, db *sql.DB, dir string, enc encoder) (*previews, error) {
	v := &previews{ctx: p.ctx, db: db, dir: dir, cfg: previewConfig{Mode: "demand", Quality: 720, Hours: 24, MiB: 5120}, modes: map[int64]string{}, entries: map[playKey]*previewEntry{}, pending: map[playKey]bool{}, warming: map[playKey]bool{}, queue: make(chan previewJob, 2), stats: map[string]int64{}, encoder: enc, done: make(chan struct{})}
	// The nonblocking batch schedule is safe behind streaming reverse proxies.
	// Explicitly saved choices, including the empty (paced) option, win below.
	v.cfg.Tuning.Flow = "flush"
	var installed bool
	if err := db.QueryRow("SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='preview_settings')").Scan(&installed); err != nil {
		return nil, err
	}
	if _, err := db.Exec("CREATE TABLE IF NOT EXISTS preview_settings(user_id INTEGER PRIMARY KEY, value TEXT NOT NULL, actor INTEGER NOT NULL, changed INTEGER NOT NULL)"); err != nil {
		return nil, err
	}
	// An upgraded site may have deliberately kept strict defaults without
	// ever saving a row. Only the first initialization gets the new preset.
	if !installed {
		cfg := v.cfg
		cfg.Tuning.CheckSeconds, cfg.Tuning.ReadyLinks = 1, true
		if err := v.save(0, 0, cfg); err != nil {
			return nil, err
		}
	}
	rows, err := db.Query("SELECT user_id,value FROM preview_settings")
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	for rows.Next() {
		var user int64
		var s string
		if rows.Scan(&user, &s) != nil {
			return nil, errClip
		}
		if user == 0 {
			if json.Unmarshal([]byte(s), &v.cfg) != nil || !v.cfg.valid() {
				return nil, errClip
			}
		} else if user > 0 && (s == "off" || s == "demand" || s == "early") {
			v.modes[user] = s
		} else {
			return nil, errClip
		}
	}
	if err = rows.Err(); err != nil {
		return nil, err
	}
	if err = os.Mkdir(dir, 0700); err != nil && !os.IsExist(err) {
		return nil, err
	}
	st, err := os.Lstat(dir)
	if err != nil || !st.IsDir() || st.Mode().Perm()&0077 != 0 {
		return nil, errClip
	}
	// No disk index or authority survives restart. Only our scratch artifacts.
	list, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	for _, d := range list {
		if strings.HasPrefix(d.Name(), "work-") || strings.HasPrefix(d.Name(), "part-work-") {
			if err = os.RemoveAll(filepath.Join(dir, d.Name())); err != nil {
				return nil, err
			}
		}
	}
	go v.worker()
	return v, nil
}
func (v *previews) policyLocked(user int64) string {
	if mode := v.modes[user]; mode != "" {
		return mode
	}
	return v.cfg.Mode
}
func (v *previews) policy(user int64) string {
	if v == nil {
		return "off"
	}
	v.Lock()
	defer v.Unlock()
	return v.policyLocked(user)
}
func (v *previews) removeLocked(k playKey, e *previewEntry) {
	if e.refs != 0 {
		e.drop = true
		return
	}
	if err := os.Remove(e.path); err != nil && !os.IsNotExist(err) {
		e.drop = true
		v.stats["cleanup_errors"]++
		return
	}
	v.bytes -= e.size
	delete(v.entries, k)
	v.stats["evictions"]++
}
func (v *previews) sweepLocked(reserve int64, clear bool) bool {
	for k, e := range v.entries {
		if e.drop || clear || time.Since(e.created) >= time.Duration(v.cfg.Hours)*time.Hour {
			v.removeLocked(k, e)
		}
	}
	for v.bytes+v.work+reserve > v.cfg.MiB<<20 {
		var key playKey
		var oldest *previewEntry
		for k, e := range v.entries {
			if !e.drop && e.refs == 0 && (oldest == nil || e.used.Before(oldest.used)) {
				key, oldest = k, e
			}
		}
		if oldest == nil {
			return false
		}
		v.removeLocked(key, oldest)
	}
	return true
}
func (v *previews) summary(user int64) dict {
	if v == nil {
		return dict{"available": false}
	}
	v.Lock()
	defer v.Unlock()
	m := dict{"available": true, "config": v.cfg, "override": v.modes[user], "effective": v.policyLocked(user), "entries": len(v.entries), "cached_bytes": v.bytes, "reserved_bytes": v.work, "queue": len(v.queue), "warming": len(v.warming), "running": v.work != 0}
	for k, n := range v.stats {
		m[k] = n
	}
	if user == 0 && v.cfg.Tuning.Trace {
		m["receipts"] = v.recentReceipts()
	}
	return m
}
func (v *previews) save(actor, user int64, c previewConfig) error {
	v.Lock()
	defer v.Unlock()
	raw := c.Mode
	if user == 0 {
		if !c.valid() {
			return errClip
		}
		b, _ := json.Marshal(c)
		raw = string(b)
	} else if user < 0 || (raw != "inherit" && raw != "early" && raw != "off" && raw != "demand") {
		return errClip
	}
	var err error
	if raw == "inherit" {
		_, err = v.db.Exec("delete from preview_settings where user_id=?", user)
	} else {
		_, err = v.db.Exec("insert or replace into preview_settings values(?,?,?,unixepoch())", user, raw, actor)
	}
	if err != nil {
		return err
	}
	previous := v.cfg
	if user == 0 {
		v.cfg = c
		if !c.Tuning.Trace {
			v.receiptEpoch++
			v.receiptNext = 0
			v.receipts = [64]playReceipt{}
		}
	} else if raw == "inherit" {
		delete(v.modes, user)
	} else {
		v.modes[user] = raw
	}
	changed := previous.Quality != v.cfg.Quality || previous.Tuning.profile() != v.cfg.Tuning.profile()
	for k := range v.pending {
		if v.policyLocked(k.user) == "off" || changed {
			v.pending[k] = false
		}
	}
	for k := range v.warming {
		if v.policyLocked(k.user) == "off" || changed {
			v.warming[k] = false
		}
	}
	for k, e := range v.entries {
		e.resetChecks()
		e.jumps = [4]jumpMark{}
		if v.policyLocked(k.user) == "off" || changed {
			v.removeLocked(k, e)
		}
	}
	v.sweepLocked(0, false)
	return nil
}
func (v *previews) clear(user int64) {
	v.Lock()
	defer v.Unlock()
	// Leave a cancelled job in the deduplication map until the worker
	// retires it. Clearing one user must not cancel other users' jobs.
	for k := range v.pending {
		if user == 0 || user == k.user {
			v.pending[k] = false
		}
	}
	for k := range v.warming {
		if user == 0 || k.user == user {
			v.warming[k] = false
		}
	}
	for k, e := range v.entries {
		if user == 0 || k.user == user {
			v.removeLocked(k, e)
		}
	}
}
func mediaSignature(h http.Header, length int64, tag [32]byte) string {
	if tag == ([32]byte{}) {
		tag = sha256.Sum256([]byte(videoName(h)))
	}
	if tag == sha256.Sum256(nil) && (h.Get("ETag") == "" || strings.HasPrefix(h.Get("ETag"), "W/")) {
		return ""
	}
	return fmt.Sprintf("%x", sha256.Sum256([]byte(fmt.Sprint(length, "|", tag, "|", h.Get("ETag"), "|", h.Get("Last-Modified")))))
}

// Called with immutable, successfully completed media, never a partial probe.
// No bearer, origin URL or request object enters the encoding queue.
func (v *previews) enqueue(k playKey, src []byte, sig string) {
	if v == nil || k.private != nil || sig == "" || len(src) < 1024 || len(src) > maxReplica || string(src[4:8]) != "ftyp" {
		return
	}
	v.Lock()
	defer v.Unlock()
	_, pending := v.pending[k]
	active, warming := v.warming[k]
	if v.policyLocked(k.user) == "off" || pending || (warming && !active) || v.ctx.Err() != nil {
		return
	}
	if e := v.entries[k]; e != nil {
		if !e.drop && e.source == sig && time.Since(e.created) < time.Duration(v.cfg.Hours)*time.Hour {
			return
		}
		v.removeLocked(k, e)
		if e.refs != 0 {
			return
		}
	}
	select {
	case v.queue <- previewJob{k, v.cfg.Quality, v.cfg.Tuning.profile(), src, sig}:
		v.pending[k] = true
		v.stats["queued"]++
	default:
		v.stats["queue_full"]++
	}
}
func (v *previews) worker() {
	defer close(v.done)
	t := time.NewTicker(time.Minute)
	defer t.Stop()
	for {
		select {
		case <-v.ctx.Done():
			return
		case <-t.C:
			v.Lock()
			v.sweepLocked(0, false)
			v.Unlock()
		case job := <-v.queue:
			v.process(job)
		}
	}
}
func (v *previews) process(j previewJob) {
	defer func() { v.Lock(); delete(v.pending, j.key); v.work = 0; v.Unlock() }()
	budget := int64(len(j.src) + maxReplica)
	for attempt := 0; ; attempt++ {
		v.Lock()
		if !v.pending[j.key] || v.policyLocked(j.key.user) == "off" || v.cfg.Quality != j.quality || v.cfg.Tuning.profile() != j.profile || v.ctx.Err() != nil {
			v.Unlock()
			return
		}
		if !underPressure(v.dir, budget) {
			if !v.sweepLocked(budget, false) {
				v.stats["capacity_skips"]++
				v.Unlock()
				return
			}
			v.work = budget
			v.Unlock()
			break
		}
		v.stats["pressure_waits"]++
		v.Unlock()
		if attempt >= 5 {
			return
		}
		select {
		case <-v.ctx.Done():
			return
		case <-time.After(2 * time.Second):
		}
	}
	ctx, cancel := context.WithTimeout(v.ctx, 60*time.Second)
	defer cancel()
	start := time.Now()
	enc := v.encoder
	enc.tuning = seekTuning{Profile: j.profile}
	file, err := enc.encode(ctx, v.dir, j.src, j.quality)
	var sum string
	var size int64
	if err == nil {
		var f *os.File
		f, err = os.Open(file)
		if err == nil {
			h := sha256.New()
			size, err = io.Copy(h, f)
			f.Close()
			sum = fmt.Sprintf("%x", h.Sum(nil))
		}
	}
	v.Lock()
	defer v.Unlock()
	v.stats["cpu_ms"] += enc.cpu
	v.stats["peak_rss_kib"] = max(v.stats["peak_rss_kib"], enc.rss)
	v.stats["last_ms"] = time.Since(start).Milliseconds()
	v.stats["encode_ms"] += v.stats["last_ms"]
	if err != nil || size <= 0 || size > maxReplica || !v.pending[j.key] || v.policyLocked(j.key.user) == "off" || v.cfg.Quality != j.quality || v.cfg.Tuning.profile() != j.profile || v.ctx.Err() != nil {
		if file != "" {
			os.Remove(file)
		}
		if err != nil {
			v.stats["errors"]++
		}
		return
	}
	v.work = 0
	if !v.sweepLocked(size, false) {
		os.Remove(file)
		v.stats["capacity_skips"]++
		return
	}
	if len(enc.points) > 0 {
		v.stats["indexed"]++
		v.stats["keyframes"] += int64(len(enc.points))
	} else {
		v.stats["index_fallbacks"]++
	}
	v.entries[j.key] = &previewEntry{path: file, points: enc.points, duration: enc.duration, version: sum, source: j.source, size: size, created: time.Now(), used: time.Now()}
	v.bytes += size
	v.stats["generated"]++
	v.stats["input_bytes"] += int64(len(j.src))
	v.stats["output_bytes"] += size
}
func (v *previews) release(k playKey, e *previewEntry, drop bool) {
	v.Lock()
	defer v.Unlock()
	e.refs--
	if drop || e.drop {
		v.removeLocked(k, e)
	}
}
func (v *previews) take(k playKey, version string) *previewEntry {
	if v == nil {
		return nil
	}
	v.Lock()
	defer v.Unlock()
	e := v.entries[k]
	if e != nil && time.Since(e.created) >= time.Duration(v.cfg.Hours)*time.Hour {
		v.removeLocked(k, e)
		e = nil
	}
	if e == nil || e.drop || v.policyLocked(k.user) == "off" || version != "" && version != e.version {
		if v.policyLocked(k.user) != "off" {
			v.stats["misses"]++
		}
		return nil
	}
	e.refs++
	e.used = time.Now()
	return e
}
