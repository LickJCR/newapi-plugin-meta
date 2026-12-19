// SPDX-License-Identifier: MIT
package main

import (
	"encoding/base64"
	"encoding/json"
	"github.com/jackc/pgx/v5"
	"net/http"
	"strconv"
	"strings"
)

func page(r *http.Request, videos bool) (int, string, string, bool) {
	q := r.URL.Query()
	n, cap := 10000, 10000
	if videos {
		n, cap = 20, 100
	}
	if q.Has("limit") {
		n, _ = strconv.Atoi(q.Get("limit"))
	}
	order := q.Get("order")
	if order == "" {
		order = "desc"
	}
	if n < 1 || n > cap || !(order == "desc" || order == "asc") {
		return 0, "", "", false
	}
	if !videos {
		id := q.Get("after")
		return n, order, id, (id == "" || fileID.MatchString(id)) && (!q.Has("purpose") || q.Get("purpose") == "user_data")
	}
	if q.Get("cursor") == "" {
		return n, order, "", true
	}
	raw, e := base64.RawURLEncoding.DecodeString(q.Get("cursor"))
	id, ok := strings.CutPrefix(string(raw), order+":")
	return n, order, id, e == nil && ok && taskID.MatchString(id)
}
func (a *app) rows(w http.ResponseWriter, r *http.Request, c caller, videos bool) (pgx.Rows, int, string) {
	n, order, id, valid := page(r, videos)
	if !valid {
		fail(w, 400)
		return nil, 0, ""
	}
	source := "meta_resources.files f where " + access
	fields := columns
	if videos {
		source = `meta_resources.video f where (($2::text='' AND f.owner_id=$1)
       OR ($2<>'' AND EXISTS (SELECT FROM meta_resources.shares s JOIN meta_resources.members m ON m.project=s.project
         WHERE s.project=$2 AND s.resource=f.id AND s.owner_id=f.owner_id AND m.user_id=$1)))`
		fields = "f.id,f.status,f.created_at,coalesce(f.primary_domain,''),coalesce(f.compat_domain,'')"
	}
	sign := "<"
	if order == "asc" {
		sign = ">"
	}
	var pos int64
	if id != "" {
		e := a.db.QueryRow(r.Context(), "select f.seq from "+source+" and f.id=$3", c.uid, c.project, id).Scan(&pos)
		if e != nil {
			if e == pgx.ErrNoRows {
				fail(w, 400)
			} else {
				fail(w, 503)
			}
			return nil, 0, ""
		}
	}
	// Source, operator and order are fixed constants. Seek only inside the authorized set.
	rows, e := a.db.Query(r.Context(), "select "+fields+" from "+source+" and ($3::bigint=0 or f.seq"+sign+"$3) order by f.seq "+order+" limit $4", c.uid, c.project, pos, n+1)
	if e != nil {
		fail(w, 503)
		return nil, 0, ""
	}
	return rows, n, order
}
func (a *app) listFiles(w http.ResponseWriter, r *http.Request, c caller) {
	rows, n, _ := a.rows(w, r, c, false)
	if rows == nil {
		return
	}
	defer rows.Close()
	out := make([]file, 0)
	more := false
	first, last := "", ""
	for rows.Next() {
		if len(out) == n {
			more = true
			break
		}
		f, e := scanFile(rows, nil)
		if e != nil {
			fail(w, 503)
			return
		}
		if len(out) == 0 {
			first = f.ID
		}
		last = f.ID
		out = append(out, f)
	}
	if rows.Err() != nil {
		fail(w, 503)
		return
	}
	jsonReply(w, 200, dict{"data": out, "first_id": first, "last_id": last, "object": "list", "has_more": more})
}

type job struct {
	id, status      string
	created         int64
	primary, compat string
}

func (a *app) history(w http.ResponseWriter, r *http.Request, c caller) {
	rows, n, order := a.rows(w, r, c, true)
	if rows == nil {
		return
	}
	defer rows.Close()
	jobs := []job{}
	more := false
	for rows.Next() {
		if len(jobs) == n {
			more = true
			break
		}
		var j job
		if rows.Scan(&j.id, &j.status, &j.created, &j.primary, &j.compat) != nil || !taskID.MatchString(j.id) {
			fail(w, 503)
			return
		}
		jobs = append(jobs, j)
	}
	rows.Close()
	if rows.Err() != nil {
		fail(w, 503)
		return
	}
	data := []json.RawMessage{}
	result := dict{"object": "list", "cursor": nil, "has_more": more}
	for _, j := range jobs {
		if c.project != "" {
			// Shared views are metadata only, even for an owner. No implicit delegation
			// of the owner's key, prompt, artifact grant, media or account identity.
			status := map[string]string{"SUCCESS": "completed", "FAILURE": "failed", "IN_PROGRESS": "in_progress"}[j.status]
			if status == "" {
				status = "queued"
			}
			b, _ := json.Marshal(dict{"id": j.id, "model": model, "type": "video", "object": "video", "created_at": j.created, "status": status})
			data = append(data, b)
			continue
		}
		b, code := a.get(r, "/muse/v1/videos/"+j.id)
		var v struct {
			ID     string
			Model  string
			Object string
		}
		if code != 200 || json.Unmarshal(b, &v) != nil || v.ID != j.id || v.Model != model || v.Object != "video" {
			if code == 401 || code == 403 || code == 404 || code == 429 {
				fail(w, code)
			} else {
				fail(w, 503)
			}
			return
		}
		data = append(data, patchLink(b, r.Host, j.id, j.primary, j.compat))
	}
	result["data"] = data
	if len(jobs) > 0 {
		last := jobs[len(jobs)-1].id
		result["first_id"] = jobs[0].id
		result["last_id"] = last
		if more {
			result["cursor"] = base64.RawURLEncoding.EncodeToString([]byte(order + ":" + last))
		}
	}
	jsonReply(w, 200, result)
}
