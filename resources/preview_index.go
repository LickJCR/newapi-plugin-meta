// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"math"
	"net/http"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Stored with the existing site settings. The zero value keeps all checks
// strict and existing client URLs stable, including on upgrade.
type seekTuning struct {
	Profile      string `json:"profile"`
	BurstKiB     int    `json:"burst_kib"`
	CheckSeconds int    `json:"check_seconds"`
	ReadyLinks   bool   `json:"ready_links"`
	Flow         string `json:"flow"`
	Trace        bool   `json:"trace"`
}

func (s seekTuning) valid() bool {
	if s.Flow != "" && s.Flow != "flush" && s.Flow != "off" {
		return false
	}
	switch s.Profile {
	case "", "seek", "legacy", "half", "linear":
	default:
		return false
	}
	switch s.BurstKiB {
	case 0, 32, 64, 128:
	default:
		return false
	}
	return s.CheckSeconds >= 0 && s.CheckSeconds <= 2
}

func (s seekTuning) profile() string {
	if s.Profile == "" {
		// Keeping normal frame reordering avoids long backward audio reads in Chrome.
		return "half"
	}
	return s.Profile
}

// Only the verified, locally encoded output is indexed. Byte coordinates
// include any interleaved audio up to the following video sample.
type seekPoint struct {
	pos, through int64
	pts          float64
}

func parseSeekIndex(b []byte, size int64) []seekPoint {
	var out []seekPoint
	var end int64
	frames := 0
	for _, line := range strings.Split(strings.TrimSpace(string(b)), "\n") {
		var flags string
		var pos, length int64 = -1, 0
		var pts float64 = -1
		for _, field := range strings.Split(line, "|") {
			key, value, _ := strings.Cut(field, "=")
			switch key {
			case "pos":
				n, err := strconv.ParseInt(value, 10, 64)
				if err != nil {
					return nil
				}
				pos = n
			case "size":
				length, _ = strconv.ParseInt(value, 10, 64)
			case "pts_time":
				t, err := strconv.ParseFloat(value, 64)
				if err != nil {
					return nil
				}
				pts = t
			case "flags":
				flags = value
			}
		}
		frames++
		if frames > 1024 || pos < end || length < 1 || pos < 8 || pos >= size || length > size-pos || pts < 0 || pts > 31 || math.IsNaN(pts) || flags == "" {
			return nil
		}
		end = pos + length
		if strings.HasPrefix(flags, "K") {
			if len(out) >= 96 || len(out) > 0 && out[len(out)-1].pts >= pts {
				return nil
			}
			out = append(out, seekPoint{pos, end, pts})
		}
		// Keep enough decode neighbours for the first picture, including reordered frames.
		if len(out) > 0 && pts-out[len(out)-1].pts <= .22 {
			out[len(out)-1].through = end
		}
	}
	if len(out) < 2 || out[0].pts > .1 {
		return nil
	}
	return out
}
func (e *encoder) index(ctx context.Context, file string, size int64) []seekPoint {
	b, err := e.run(ctx, e.ffprobe, "-v", "error", "-max_alloc", "67108864", "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-select_streams", "v:0", "-show_packets", "-show_entries", "packet=pts_time,pos,size,flags", "-of", "compact=p=0:nk=0", file)
	if err != nil {
		return nil
	}
	return parseSeekIndex(b, size)
}

// Never shift the requested offset or reorder bytes. A seek commonly starts
// just before a sync sample because the browser aligns reads to a block.
func (e *previewEntry) window(start, limit int64) (int64, int64) {
	ix := e.points
	i := sort.Search(len(ix), func(i int) bool { return ix[i].pos >= start })
	if i == len(ix) || ix[i].pos-start > 64<<10 {
		return limit, 0
	}
	n := ix[i].through - start
	if n <= 0 || n > limit {
		return limit, 0
	}
	first := int64(32 << 10)
	for first < n && first < 128<<10 {
		first *= 2
	}
	// Include the indexed decode neighbours even for a larger sync sample.
	// The cap still applies to the initial batch, not to the HTTP response.
	if first < n {
		first = min(int64(192<<10), (n+32767)&^32767)
	}
	if start == 0 {
		return limit, first
	}
	// Cover a whole GOP and the start of its successor, without exceeding
	// the existing transfer cap or relying on a second RTT for the target.
	last := ix[i].through
	if i+1 < len(ix) {
		last = ix[i+1].through
	}
	target := max(int64(256<<10), last-start+32<<10)
	return min(limit, target), first
}

// This opt-in hint identifies a byte representation, never a credential.
// Non-player downloads still resolve to the original. Unhinted browser
// reads use the normal 307 so a later range cannot mix two representations.
func (a *app) readyLink(r *http.Request, c caller, id string, b []byte) []byte {
	v := a.variants()
	if v == nil || c.project != "" {
		return b
	}
	v.Lock()
	enabled := v.cfg.Tuning.ReadyLinks
	v.Unlock()
	if !enabled {
		return b
	}
	k, ok := a.playIdentity(r, c, id)
	if !ok {
		return b
	}
	v.Lock()
	e := v.entries[k]
	if !v.cfg.Tuning.ReadyLinks || e == nil || e.drop || v.policyLocked(c.uid) == "off" || time.Since(e.created) >= time.Duration(v.cfg.Hours)*time.Hour {
		v.Unlock()
		return b
	}
	version := e.version
	v.Unlock()
	var j dict
	dec := json.NewDecoder(bytes.NewReader(b))
	dec.UseNumber()
	if dec.Decode(&j) != nil || j["id"] != id || j["status"] != "completed" || j["model"] != model || j["object"] != "video" {
		return b
	}
	data, _ := j["data"].(dict)
	link, _ := data["url"].(string)
	if link == "" || link != publicLink(r.Host, r.Host, "", id) {
		return b
	}
	data["url"] = link + "?mvplay=" + version + "&mvlink=1"
	out, err := json.Marshal(j)
	if err != nil {
		return b
	}
	v.add("ready_links", 1)
	return out
}

type headStamp struct {
	scope seekScope
	until time.Time
}

// A stamp certifies only the source signature. The user, token, model,
// status and resource ownership are independently verified on every read.
func reusablePlayback(r *http.Request) bool {
	if r.Method != "GET" || !fullPlayback(r) {
		return false
	}
	for _, name := range []string{"Cache-Control", "Pragma"} {
		for _, value := range r.Header.Values(name) {
			for _, directive := range strings.Split(value, ",") {
				key, val, _ := strings.Cut(directive, "=")
				switch strings.ToLower(strings.TrimSpace(key)) {
				case "no-cache":
					return false
				case "max-age":
					if strings.Trim(strings.TrimSpace(val), "\"") == "0" {
						return false
					}
				}
			}
		}
	}
	return true
}

func (v *previews) recent(e *previewEntry, s seekScope, r *http.Request) (time.Time, uint64) {
	v.Lock()
	defer v.Unlock()
	if v.cfg.Tuning.CheckSeconds > 0 && reusablePlayback(r) {
		for _, stamp := range e.stamps {
			if stamp.scope == s && time.Now().Before(stamp.until) {
				return stamp.until, e.epoch
			}
		}
	}
	return time.Time{}, e.epoch
}
func (v *previews) forgetChecks(e *previewEntry) {
	v.Lock()
	defer v.Unlock()
	e.resetChecks()
}
func (e *previewEntry) resetChecks() {
	e.stamps = [4]headStamp{}
	e.epoch++
}
func (v *previews) rememberLocked(e *previewEntry, s seekScope, start time.Time) {
	ttl := time.Duration(v.cfg.Tuning.CheckSeconds) * time.Second
	if ttl == 0 {
		return
	}
	// Count from the beginning of the original request, never slide on hits.
	until := start.Add(ttl)
	if time.Now().Before(until) {
		e.stamps[e.slot] = headStamp{s, until}
		e.slot = (e.slot + 1) % len(e.stamps)
	}
}
func (s seekTuning) encodeArgs() []string {
	profile := s.profile()
	gap := "1"
	if profile == "seek" || profile == "half" {
		gap = "0.5"
	}
	args := []string{"-g", "30", "-keyint_min", "1", "-force_key_frames", fmt.Sprintf("expr:gte(t,n_forced*%s)", gap), "-sc_threshold", "0", "-flags", "+cgop"}
	if profile == "seek" || profile == "linear" {
		args = append(args, "-bf", "0", "-max_interleave_delta", "100000", "-chunk_duration", "100000")
	}
	return args
}
