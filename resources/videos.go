// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"regexp"
	"strings"
	"time"
)

const pluginKey = "meta-muse-video"

var readJob = regexp.MustCompile(`^/(?:muse/v1/videos|v1/(?:videos|tasks|video/generations|responses))/(task_[A-Za-z0-9_-]{1,180})(?:/(?:content|remix|artifacts(?:/[A-Za-z0-9_-]+/content)?))?$`)

type record struct {
	ID       string `json:"id"`
	TaskID   string `json:"task_id"`
	Created  int64  `json:"created_at"`
	Status   string `json:"status"`
	Object   string `json:"object"`
	Model    string `json:"model"`
	Platform string `json:"platform"`
}

func jobStatus(s string) string {
	switch s {
	case "completed", "SUCCESS":
		return "SUCCESS"
	case "failed", "FAILURE":
		return "FAILURE"
	case "in_progress", "IN_PROGRESS":
		return "IN_PROGRESS"
	default:
		return "QUEUED"
	}
}
func (a *app) capture(ctx context.Context, b []byte, c caller) error {
	var j record
	if json.Unmarshal(b, &j) != nil || (j.Model != "" && j.Model != model) || (j.Platform != "" && j.Platform != pluginKey) {
		return errors.New("unexpected task response")
	}
	if j.ID == "" {
		j.ID = j.TaskID
	}
	if !taskID.MatchString(j.ID) || c.uid <= 0 || c.tid <= 0 {
		return errors.New("missing task identity")
	}
	if j.Created <= 0 {
		j.Created = time.Now().Unix()
	}
	kind := "video"
	if j.Object == "file" {
		kind = "file"
	}
	// Only a successful submit can bind a new ID. A read never claims ownership.
	_, err := a.db.ExecContext(ctx, "insert into video(id,owner_id,token_id,created_at,status,kind) values(?,?,?,?,?,?)", j.ID, c.uid, c.tid, j.Created, jobStatus(j.Status), kind)
	if err == nil && kind == "video" && jobStatus(j.Status) == "SUCCESS" {
		a.queueTaskChannel(ctx, j.ID)
	}
	return err
}
func (a *app) refresh(ctx context.Context, id string, b []byte) {
	var j record
	if json.Unmarshal(b, &j) != nil || j.ID != id || j.Model != model || j.Status == "" {
		return
	}
	result, err := a.db.ExecContext(ctx, "update video set status=? where id=? and status not in ('SUCCESS','FAILURE') and status<>?", jobStatus(j.Status), id, jobStatus(j.Status))
	if err == nil && jobStatus(j.Status) == "SUCCESS" && a.playback != nil && a.playback.resolver != nil {
		if n, e := result.RowsAffected(); e == nil && n > 0 {
			a.queueTaskChannel(ctx, id)
		}
	}
}

func (a *app) owns(ctx context.Context, c caller, id string) int {
	var n int
	if !taskID.MatchString(id) {
		return 404
	}
	err := a.db.QueryRowContext(ctx, "select 1 from video f where f.id=?2 and "+owned, c.uid, id, c.tid).Scan(&n)
	if err == sql.ErrNoRows {
		return 404
	}
	if err != nil {
		return 503
	}
	return 0
}

// The native plugin query route also enters the model limiter on rc.53.
// Use the authenticated task fetch after the local ownership check. Keep
// the enhanced representation without any host progress or delegated grant.
func (a *app) readVideo(r *http.Request, id string) ([]byte, bool, int) {
	b, status := a.get(r, "/v1/videos/"+id)
	if status != 200 {
		switch status {
		case 401, 403, 404, 410, 429:
			return nil, false, status
		}
		return nil, false, 503
	}
	var v dict
	d := json.NewDecoder(bytes.NewReader(b))
	d.UseNumber()
	if d.Decode(&v) != nil || v["id"] != id || v["model"] != model || v["object"] != "video" {
		return nil, false, 503
	}
	// Stock task responses on older installations omit type. Only normalize a
	// missing field on a matching video object. Never override contradictory data.
	if kind, ok := v["type"]; ok && kind != "video" {
		return nil, false, 503
	}
	v["type"] = "video"
	a.refresh(r.Context(), id, b)
	delete(v, "progress")
	complete := v["status"] == "completed"
	if complete {
		link := "/v1/videos/" + id + "/content"
		p, q := a.domains(r.Context(), id)
		if public := publicLink(r.Host, p, q, id); public != "" {
			link = public
		}
		v["data"] = dict{"url": link}
	} else {
		delete(v, "data")
	}
	b, err := json.Marshal(v)
	if err != nil {
		return nil, false, 503
	}
	return b, complete, 200
}

func (a *app) videoRoute(w http.ResponseWriter, r *http.Request) bool {
	path := r.URL.Path
	if strings.HasPrefix(path, "/"+pluginKey+"/") {
		path = strings.TrimPrefix(path, "/"+pluginKey)
		r.URL.Path = path
	}
	if r.Method == "POST" {
		switch path {
		case "/muse/v1/videos", "/v1/videos", "/v1/video/generations", "/v1/tasks/" + pluginKey, "/muse/v1/files":
			a.submit(w, r)
			return true
		}
	}
	matches := readJob.FindStringSubmatch(path)
	if matches == nil {
		return false
	}
	id := matches[1]
	var exists bool
	if a.db.QueryRowContext(r.Context(), "select exists(select 1 from video where id=?)", id).Scan(&exists) != nil {
		fail(w, 503)
		return true
	}
	if !exists {
		// Do not confuse other providers with missing Meta records. The authenticated
		// stock endpoint must positively identify a different platform.
		b, status := a.get(r, "/v1/tasks/"+id)
		var j record
		if status == 200 && json.Unmarshal(b, &j) == nil && j.TaskID == id && j.Platform != "" && j.Platform != pluginKey && !strings.HasPrefix(path, "/muse/") {
			a.proxy(w, r, "", nil)
			return true
		}
		if status >= 500 {
			fail(w, 503)
		} else {
			fail(w, 404)
		}
		return true
	}
	if r.Method != "GET" && r.Method != "HEAD" {
		fail(w, 404)
		return true
	}
	if a.playback != nil && (path == "/v1/videos/"+id+"/content" || path == "/v1/tasks/"+id+"/artifacts/video/content") {
		d, req := a.observeDownload(w, r)
		w, r = d, req
		defer d.finish(req, &a.downloads)
	}
	authStart := time.Now()
	c, status := a.identify(r)
	if strings.HasSuffix(path, "/content") {
		a.playback.elapsed("auth", authStart)
	}
	if status != 0 {
		fail(w, status)
		return true
	}
	if status = a.owns(r.Context(), c, id); status != 0 || c.project != "" {
		if status == 0 {
			status = 404
		}
		fail(w, status)
		return true
	}
	// The stock artifact handler also accepts delegated grants. Always require
	// the authenticating owner token and strip any alternate access grant.
	ver := r.URL.Query().Get("mvplay")
	// A version hint on data.url affects playback only. Ordinary API callers,
	// saves and HEAD checks keep the original representation.
	linkHint := r.URL.Query().Get("mvlink") == "1"
	if linkHint && r.Header.Get("Sec-Fetch-Dest") != "video" {
		ver = ""
	}
	r.URL.RawQuery = ""
	if strings.HasPrefix(path, "/muse/v1/videos/") {
		var video bool
		if err := a.db.QueryRowContext(r.Context(), "select kind='video' from video where id=?", id).Scan(&video); err != nil {
			fail(w, 503)
			return true
		}
		if !video {
			fail(w, 404)
			return true
		}
		b, complete, status := a.readVideo(r, id)
		if status != 200 {
			fail(w, status)
			return true
		}
		if strings.HasSuffix(path, "/content") {
			if !complete {
				fail(w, 404)
				return true
			}
			w.Header().Set("Location", "/v1/videos/"+id+"/content")
			w.WriteHeader(307)
		} else {
			if complete {
				a.warm(r, c, id, b)
				b = a.readyLink(r, c, id, b)
			}
			jsonReply(w, 200, json.RawMessage(b))
		}
		return true
	}
	// A byte offset must never bypass the per-request owner and Key checks.
	if path == "/v1/videos/"+id+"/content" || path == "/v1/tasks/"+id+"/artifacts/video/content" {
		if linkHint && ver != "" {
			r = r.WithContext(context.WithValue(r.Context(), readyHint{}, true))
		}
		if !a.previewContent(w, r, c, id, ver) {
			a.playContent(w, r, c, id)
		}
		return true
	}
	if !taskPath.MatchString(path) {
		id = ""
	}
	if id != "" && path == "/v1/videos/"+id && a.variants() != nil {
		r = r.WithContext(context.WithValue(r.Context(), warmCaller{}, c))
	}
	a.proxy(w, r, id, nil)
	return true
}

func (a *app) references(ctx context.Context, c caller, v any, depth int, count *int) int {
	if depth > 40 {
		return 400
	}
	switch t := v.(type) {
	case dict:
		for k, x := range t {
			switch strings.ReplaceAll(strings.ToLower(k), "_", "") {
			case "fileid", "videoid", "origintaskid":
				id, ok := x.(string)
				if !ok {
					return 400
				}
				(*count)++
				if *count > 32 {
					return 400
				}
				if s := a.owns(ctx, c, id); s != 0 {
					return s
				}
			case "origintaskids":
				ids, ok := x.([]any)
				if !ok {
					return 400
				}
				for _, val := range ids {
					if s := a.references(ctx, c, dict{"origin_task_id": val}, depth+1, count); s != 0 {
						return s
					}
				}
			default:
				if s := a.references(ctx, c, x, depth+1, count); s != 0 {
					return s
				}
			}
		}
	case []any:
		for _, x := range t {
			if s := a.references(ctx, c, x, depth+1, count); s != 0 {
				return s
			}
		}
	}
	return 0
}

// Inspect multipart fields without writing uploaded media to disk. Retain the
// exact wire format for host multipart forwarding.
func formInputs(b []byte, boundary string) (dict, error) {
	in := dict{}
	reader := multipart.NewReader(bytes.NewReader(b), boundary)
	for n := 0; n < 100; n++ {
		part, e := reader.NextPart()
		if e == io.EOF {
			return in, nil
		}
		if e != nil {
			return nil, e
		}
		if part.FileName() != "" {
			continue
		}
		k := part.FormName()
		if _, dup := in[k]; dup {
			return nil, errors.New("duplicate field")
		}
		value, e := bounded(part, maxRequest)
		if e != nil {
			return nil, e
		}
		in[k] = string(value)
		if strings.HasSuffix(k, "[video_id]") || strings.HasSuffix(k, "[file_id]") {
			in[k] = dict{"video_id": string(value)}
		} else if k == "metadata" || k == "input_reference" || k == "previous_video" || strings.HasPrefix(k, "reference_") {
			var obj any
			if json.Unmarshal(value, &obj) == nil {
				in[k] = obj
			}
		}
	}
	return nil, errors.New("too many fields")
}

func (a *app) submit(w http.ResponseWriter, r *http.Request) {
	if !a.acquire(w) {
		return
	}
	defer func() { <-a.slots }()
	if enc := r.Header.Get("Content-Encoding"); enc != "" && enc != "identity" {
		fail(w, 400)
		return
	}
	b, e := bounded(r.Body, maxRequest)
	if e != nil {
		fail(w, 413)
		return
	}
	media, params, e := mime.ParseMediaType(r.Header.Get("Content-Type"))
	if e != nil {
		fail(w, 400)
		return
	}
	var in dict
	switch media {
	case "application/json":
		dec := json.NewDecoder(bytes.NewReader(b))
		dec.UseNumber()
		if dec.Decode(&in) != nil || in == nil || dec.Decode(new(any)) != io.EOF {
			fail(w, 400)
			return
		}
	case "multipart/form-data":
		in, e = formInputs(b, params["boundary"])
		if e != nil {
			fail(w, 400)
			return
		}
	default:
		fail(w, 400)
		return
	}
	for k := range in {
		if k != "model" && strings.EqualFold(k, "model") {
			fail(w, 400)
			return
		}
	}
	path := r.URL.Path
	name, _ := in["model"].(string)
	var creator *caller
	if path == "/muse/v1/files" || path == "/v1/tasks/"+pluginKey || path == "/muse/v1/videos" || strings.EqualFold(strings.TrimSpace(name), model) {
		c, status := a.identify(r)
		if status != 0 {
			fail(w, status)
			return
		}
		if media == "application/json" {
			for _, body := range []dict{in, asDict(in["metadata"])} {
				if body != nil {
					if status = a.expand(r, c, body); status != 0 {
						fail(w, status)
						return
					}
				}
			}
		}
		if status = a.references(r.Context(), c, in, 0, new(int)); status != 0 {
			fail(w, status)
			return
		}
		creator = &c
	}
	if media == "application/json" && creator != nil {
		b, e = json.Marshal(in)
		if e != nil || len(b) > maxRequest {
			fail(w, 413)
			return
		}
	}
	r.Body = io.NopCloser(bytes.NewReader(b))
	r.ContentLength = int64(len(b))
	r.Header.Del("Content-Length")
	r.TransferEncoding = nil
	a.proxy(w, r, "", creator)
}
func asDict(v any) dict { x, _ := v.(dict); return x }
