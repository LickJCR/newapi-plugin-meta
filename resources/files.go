// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/rand"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math/big"
	"mime"
	"net/http"
	"regexp"
	"strconv"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"

	"database/sql"
)

var filePath = regexp.MustCompile("^/v1/files/(file-[0-9]{20,42})(/content)?$")
var fileID = regexp.MustCompile("^file-[0-9]{20,42}$")

const columns = "f.id, f.filename, f.bytes, f.created_at, f.expires_at, f.mime"
const access = "(f.expires_at IS NULL OR f.expires_at>unixepoch()) AND " + visible

type file struct {
	ID      string `json:"id"`
	Name    string `json:"filename"`
	Bytes   int64  `json:"bytes"`
	Created int64  `json:"created_at"`
	Expires *int64 `json:"expires_at"`
	Object  string `json:"object"`
	Purpose string `json:"purpose"`
	Status  string `json:"status"`
	Mime    string `json:"-"`
}

func scanFile(row interface{ Scan(...any) error }, content *[]byte) (file, error) {
	f := file{Object: "file", Purpose: "user_data", Status: "processed"}
	targets := []any{&f.ID, &f.Name, &f.Bytes, &f.Created, &f.Expires, &f.Mime}
	if content != nil {
		targets = append(targets, content)
	}
	return f, row.Scan(targets...)
}
func detect(data []byte) string {
	if len(data) < 12 {
		return ""
	}
	switch t := http.DetectContentType(data); t {
	case "image/jpeg", "image/png", "image/webp", "image/gif", "video/mp4", "audio/mpeg", "audio/ogg":
		return t
	case "audio/wave", "audio/wav", "audio/x-wav":
		return "audio/wav"
	}
	if string(data[:4]) == "fLaC" {
		return "audio/flac"
	}
	if string(data[4:8]) == "ftyp" && string(data[8:12]) == "qt  " {
		return "video/quicktime"
	}
	return ""
}
func (a *app) acquire(w http.ResponseWriter) bool {
	select {
	case a.slots <- struct{}{}:
		return true
	default:
		fail(w, 429)
		return false
	}
}
func (a *app) upload(w http.ResponseWriter, r *http.Request, c caller) {
	if c.project != "" {
		fail(w, 400)
		return
	}
	if !a.acquire(w) {
		return
	}
	defer func() { <-a.slots }()
	r.Body = http.MaxBytesReader(w, r.Body, a.maxFile+(64<<10))
	reader, err := r.MultipartReader()
	if err != nil {
		fail(w, 400)
		return
	}
	var data []byte
	var seen = map[string]string{}
	var name string
	for {
		part, e := reader.NextRawPart()
		if e == io.EOF {
			break
		}
		if e != nil {
			fail(w, 400)
			return
		}
		k := part.FormName()
		if _, dup := seen[k]; dup {
			fail(w, 400)
			return
		}
		seen[k] = ""
		switch k {
		case "file":
			name = part.FileName()
			if len(name) == 0 || len(name) > 240 || !utf8.ValidString(name) || strings.ContainsAny(name, "/\\") || strings.IndexFunc(name, unicode.IsControl) >= 0 {
				fail(w, 400)
				return
			}
			data, e = bounded(part, a.maxFile)
			if e != nil {
				fail(w, 413)
				return
			}
		case "purpose", "expires_after[anchor]", "expires_after[seconds]", "expires_after":
			v, e := bounded(part, 512)
			if e != nil || part.FileName() != "" {
				fail(w, 400)
				return
			}
			seen[k] = string(v)
		default:
			fail(w, 400)
			return
		}
	}
	now := time.Now().Unix()
	media := detect(data)
	if seen["purpose"] != "user_data" || media == "" {
		fail(w, 400)
		return
	}
	var exp *int64
	if raw, ok := seen["expires_after"]; ok {
		var x struct {
			Anchor  string `json:"anchor"`
			Seconds int64  `json:"seconds"`
		}
		if len(seen) != 3 || json.Unmarshal([]byte(raw), &x) != nil {
			fail(w, 400)
			return
		}
		seen["expires_after[anchor]"] = x.Anchor
		seen["expires_after[seconds]"] = strconv.FormatInt(x.Seconds, 10)
	}
	if len(seen) > 2 {
		n, e := strconv.ParseInt(seen["expires_after[seconds]"], 10, 64)
		if e != nil || n < 3600 || n > 2592000 || seen["expires_after[anchor]"] != "created_at" {
			fail(w, 400)
			return
		}
		end := now + n
		exp = &end
	}
	var b [16]byte
	if _, err = rand.Read(b[:]); err != nil {
		fail(w, 503)
		return
	}
	id := fmt.Sprintf("file-%039d", new(big.Int).SetBytes(b[:]))
	ctx := r.Context()
	tx, e := a.db.BeginTx(ctx, nil)
	if e != nil {
		fail(w, 503)
		return
	}
	defer tx.Rollback()
	// BEGIN IMMEDIATE serializes the quota check with the insert.
	var allowed bool
	e = tx.QueryRowContext(ctx, `select coalesce(sum(bytes),0)+?1 <= ?2 and coalesce(sum(bytes) filter(where owner_id=?3),0)+?1 <= ?4 from files`, int64(len(data)), a.maxTotal, c.uid, a.maxOwner).Scan(&allowed)
	if e != nil {
		fail(w, 503)
		return
	}
	if !allowed {
		fail(w, 413)
		return
	}
	row := tx.QueryRowContext(ctx, `insert into files(id,owner_id,token_id,filename,mime,created_at,expires_at,content)
 values(?,?,?,?,?,?,?,?) returning id,filename,bytes,created_at,expires_at,mime`, id, c.uid, c.tid, name, media, now, exp, data)
	f, e := scanFile(row, nil)
	if e != nil || tx.Commit() != nil {
		fail(w, 503)
		return
	}
	jsonReply(w, 200, f)
}
func (a *app) fetch(r *http.Request, c caller, id string, content *[]byte) (file, error) {
	if !fileID.MatchString(id) || content != nil && c.project != "" && !c.reuse {
		return file{}, sql.ErrNoRows
	}
	fields := columns
	cond := access
	if content != nil {
		fields += ",f.content"
		cond += " AND (?2='' OR EXISTS(select 1 from members where user_id=?1 and project=?2 and can_reuse=1))"
	}
	return scanFile(a.db.QueryRowContext(r.Context(), "select "+fields+" from files f where "+cond+" and f.id=?4", c.uid, c.project, c.tid, id), content)
}
func missing(w http.ResponseWriter, e error) {
	if errors.Is(e, sql.ErrNoRows) {
		fail(w, 404)
	} else {
		fail(w, 503)
	}
}
func (a *app) item(w http.ResponseWriter, r *http.Request, c caller) {
	m := filePath.FindStringSubmatch(r.URL.Path)
	if m == nil {
		fail(w, 404)
		return
	}
	id := m[1]
	if r.Method == "DELETE" && m[2] == "" && c.project == "" {
		ct, e := a.db.ExecContext(r.Context(), "delete from files as f where "+access+" and f.id=?4", c.uid, c.project, c.tid, id)
		if e != nil {
			fail(w, 503)
			return
		}
		if n, err := ct.RowsAffected(); err != nil || n != 1 {
			fail(w, 404)
			return
		}
		jsonReply(w, 200, dict{"id": id, "object": "file", "deleted": true})
		return
	}
	if r.Method != "GET" && r.Method != "HEAD" {
		fail(w, 404)
		return
	}
	var data []byte
	var body *[]byte
	if m[2] != "" {
		if !a.acquire(w) {
			return
		}
		defer func() { <-a.slots }()
		body = &data
	}
	f, e := a.fetch(r, c, id, body)
	if e != nil {
		missing(w, e)
		return
	}
	if body == nil {
		jsonReply(w, 200, f)
		return
	}
	w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": f.Name}))
	w.Header().Set("Content-Type", f.Mime)
	w.Header().Set("X-Content-Type-Options", "nosniff")
	w.Header().Set("Content-Security-Policy", "default-src 'none'; sandbox")
	http.ServeContent(w, r, "", time.Time{}, bytes.NewReader(data))
}

// Resolve only supported Media inputs. No project file handle is sent upstream.
// MP4s are measured by the stock plugin path, not by user-supplied duration.
func (a *app) expand(r *http.Request, c caller, b dict) int {
	var total int64
	for _, kind := range []string{"image", "video", "audio", "previous", "input"} {
		field := "reference_" + kind + "s"
		if kind == "input" {
			field = "input_reference"
			kind = "image"
		}
		if kind == "previous" {
			field = "previous_video"
			kind = "video"
		}
		v, ok := b[field]
		if !ok {
			continue
		}
		refs, ok := v.([]any)
		if field == "previous_video" || (field == "input_reference" && !ok) {
			refs = []any{v}
		} else if !ok || len(refs) > 20 {
			return 400
		}
		for _, ref := range refs {
			if _, str := ref.(string); str && kind == "image" {
				continue
			}
			m, ok := ref.(dict)
			if !ok {
				return 400
			}
			v, ok := m["file_id"]
			if !ok {
				continue
			}
			id, ok := v.(string)
			if !ok || len(m) != 1 {
				return 400
			}
			if taskID.MatchString(id) {
				continue
			} // legacy plugin upload, checked by references
			var data []byte
			f, e := a.fetch(r, c, id, &data)
			if errors.Is(e, sql.ErrNoRows) {
				return 404
			}
			if e != nil {
				return 503
			}
			if !strings.HasPrefix(f.Mime, kind+"/") {
				return 400
			}
			total += f.Bytes
			if total > 48<<20 {
				return 413
			}
			delete(m, "file_id")
			m[kind+"_url"] = "data:" + f.Mime + ";base64," + base64.StdEncoding.EncodeToString(data)
		}
	}
	return 0
}
