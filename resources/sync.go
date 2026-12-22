// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Only these fields are projected. Do not persist management bodies, user
// credentials, prompts, log text, request IDs, prices or upstream identifiers.
type managementUser struct {
	ID           int64
	Role, Status int
	Username     string
}

func (a *app) api(r *http.Request, path string, dst any) error {
	b, status := a.get(r, "/api/"+path)
	var v struct {
		Success bool
		Data    json.RawMessage
	}
	if status != 200 || json.Unmarshal(b, &v) != nil || !v.Success || len(v.Data) == 0 || string(v.Data) == "null" || json.Unmarshal(v.Data, dst) != nil {
		return fmt.Errorf("management API %s failed (%d)", strings.Split(path, "?")[0], status)
	}
	return nil
}
func (a *app) root(r *http.Request) (int64, error) {
	var user managementUser
	if a.api(r, "user/self", &user) != nil || user.Role != 100 || user.Status != 1 || user.ID <= 0 {
		return 0, errors.New("active New API root authentication required")
	}
	return user.ID, nil
}

type taskRow struct {
	Task                     string `json:"task_id"`
	ID                       int64
	User                     int64 `json:"user_id"`
	Channel                  int64 `json:"channel_id"`
	Created                  int64 `json:"created_at"`
	Platform, Status, Action string
	Admin                    struct {
		Request string `json:"request_id"`
	} `json:"admin_info"`
	creator int64
	kind    string
}
type logRow struct {
	User    int64  `json:"user_id"`
	Token   int64  `json:"token_id"`
	Request string `json:"request_id"`
	Model   string `json:"model_name"`
	Type    int
	Channel int64
	Other   string
}
type siteRow struct {
	ID                int64
	Type              int
	Status            int
	BaseURL           string `json:"base_url"`
	Setting, Settings string
}

func pages[T any](a *app, r *http.Request, path string, each func(T) error) error {
	seen, total := 0, -1
	for page := 1; page <= 100000; page++ {
		var reply struct {
			Page  int
			Total *int
			Items []T
		}
		if err := a.api(r, path+"&page_size=20&p="+strconv.Itoa(page), &reply); err != nil {
			return err
		}
		if reply.Total == nil || *reply.Total < 0 || reply.Page != page || (total >= 0 && total != *reply.Total) {
			return errors.New("inconsistent API page, retry on a quiet site")
		}
		total = *reply.Total
		for _, v := range reply.Items {
			if err := each(v); err != nil {
				return err
			}
			seen++
		}
		if seen == total {
			return nil
		}
		if seen > total || len(reply.Items) == 0 {
			return errors.New("incomplete API page")
		}
	}
	return errors.New("page limit reached")
}
func matchLog(t taskRow, row logRow) int64 {
	var meta struct {
		Task string `json:"task_id"`
	}
	if t.Admin.Request == "" || row.Request != t.Admin.Request || row.Type != 2 || row.Token <= 0 || row.User != t.User || row.Channel != t.Channel || row.Model != model || json.Unmarshal([]byte(row.Other), &meta) != nil || meta.Task != t.Task {
		return 0
	}
	return row.Token
}

// Page once per model when backfilling multiple legacy jobs. Never keep a
// management response or raw log beyond the projection for this invocation.
func (a *app) creators(r *http.Request, pending map[string]*taskRow) error {
	if len(pending) == 0 {
		return nil
	}
	target := "log/?type=2&model_name=" + url.QueryEscape(model)
	if len(pending) == 1 {
		for id := range pending {
			target += "&request_id=" + url.QueryEscape(id)
		}
	}
	conflict := map[string]bool{}
	return pages(a, r, target, func(l logRow) error {
		t := pending[l.Request]
		if t == nil || conflict[l.Request] {
			return nil
		}
		id := matchLog(*t, l)
		if id == 0 || t.creator != 0 && id != t.creator {
			conflict[l.Request] = true
			t.creator = 0
			return nil
		}
		t.creator = id
		return nil
	})
}

// sync runs only on operator request. The server never stores a management token.
func (a *app) sync(ctx context.Context, reader io.Reader) error {
	raw, e := bounded(reader, 8192)
	credential := strings.TrimSpace(string(raw))
	if e != nil || credential == "" || strings.ContainsAny(credential, " \t\r\n") {
		return errors.New("pipe one New API management credential to stdin")
	}
	r, _ := http.NewRequestWithContext(ctx, "GET", a.base.String(), nil)
	r.Header.Set("Authorization", "Bearer "+credential)
	if _, e = a.root(r); e != nil {
		return e
	}
	sites := map[int64][2]string{}
	livePairs := map[[2]string]bool{}
	e = pages(a, r, "channel/?type=61", func(c siteRow) error {
		var s struct {
			Plugin string `json:"task_plugin_key"`
		}
		if c.Type != 61 || json.Unmarshal([]byte(c.Setting), &s) != nil || s.Plugin != pluginKey {
			return nil
		}
		// Retired third-party channels can still have the original plugin key.
		// Never let them supply a download origin for official Meta tasks.
		if c.ID <= 0 || (c.BaseURL != "" && strings.TrimSuffix(c.BaseURL, "/") != "https://api.meta.ai") {
			return nil
		}
		var x struct {
			Config struct {
				Primary string `json:"primary_domain"`
				Compat  string `json:"compat_domain"`
			} `json:"plugin_config"`
		}
		if c.Settings != "" && json.Unmarshal([]byte(c.Settings), &x) != nil {
			return errors.New("invalid channel settings")
		}
		for _, h := range []string{x.Config.Primary, x.Config.Compat} {
			if h != "" && (len(h) > 253 || !domain.MatchString(h)) {
				return errors.New("invalid configured domain")
			}
		}
		sites[c.ID] = [2]string{x.Config.Primary, x.Config.Compat}
		if c.Status == 1 {
			livePairs[sites[c.ID]] = true
		}
		return nil
	})
	if e != nil {
		return e
	}
	if len(sites) == 0 {
		return errors.New("no accessible Meta plugin channel")
	}
	rows := []taskRow{}
	seen := map[string]bool{}
	e = pages(a, r, "task?platform="+pluginKey, func(t taskRow) error {
		if t.Platform != pluginKey || !taskID.MatchString(t.Task) || t.User <= 0 || t.ID <= 0 || seen[t.Task] {
			return errors.New("ambiguous task response, no updates written")
		}
		seen[t.Task] = true
		switch {
		case videoAction(t.Action):
			t.kind = "video"
		case t.Action == "muse_upload":
			t.kind = "file"
		// Sync images have no video history or reusable file.
		case t.Action == "muse_check", t.Action == "image_generation", t.Action == "image_edit":
			return nil
		default:
			return errors.New("unrecognized Meta task type, no updates written")
		}
		rows = append(rows, t)
		return nil
	})
	if e != nil {
		return e
	}
	sort.Slice(rows, func(i, j int) bool { return rows[i].ID < rows[j].ID })
	pending := map[string]*taskRow{}
	for i := range rows {
		t := &rows[i]
		var known int64
		e = a.db.QueryRowContext(ctx, "select token_id from video where id=?", t.Task).Scan(&known)
		if e != nil && e != sql.ErrNoRows {
			return e
		}
		if known == 0 && t.Admin.Request != "" {
			if _, ambiguous := pending[t.Admin.Request]; ambiguous {
				pending[t.Admin.Request] = nil
			} else {
				pending[t.Admin.Request] = t
			}
		}
	}
	if e = a.creators(r, pending); e != nil {
		return e
	}
	tx, e := a.db.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	if _, e = tx.Exec("delete from sites"); e != nil {
		return e
	}
	// Channel zero means a new submission whose actual channel is not yet
	// known. A fallback is safe only for one unambiguous set of live origins.
	if len(livePairs) == 1 {
		for pair := range livePairs {
			if _, e = tx.Exec("insert into sites values(0,?,?)", pair[0], pair[1]); e != nil {
				return e
			}
		}
	}
	for channel, pair := range sites {
		if _, e = tx.Exec("insert into sites values(?,?,?)", channel, pair[0], pair[1]); e != nil {
			return e
		}
	}
	for _, t := range rows {
		res, e := tx.Exec(`insert into video(id,owner_id,token_id,created_at,status,channel_id,kind) values(?,?,?,?,?,?,?)
   on conflict(id) do update set channel_id=excluded.channel_id,
   status=case when video.status in ('SUCCESS','FAILURE') then video.status else excluded.status end,
   token_id=case when video.token_id=0 then excluded.token_id else video.token_id end
   where video.owner_id=excluded.owner_id and video.kind=excluded.kind
   and (video.channel_id=0 or video.channel_id=excluded.channel_id)
   and (video.token_id=0 or excluded.token_id=0 or video.token_id=excluded.token_id)`, t.Task, t.User, t.creator, t.Created, jobStatus(t.Status), t.Channel, t.kind)
		if e != nil {
			return e
		}
		if n, e := res.RowsAffected(); e != nil || n != 1 {
			return errors.New("conflicting task owner, sync rolled back")
		}
	}
	if _, e = tx.Exec("insert or replace into imports values('sync',?)", time.Now().Unix()); e != nil {
		return e
	}
	if e = tx.Commit(); e != nil {
		return e
	}
	fmt.Printf("channels=%d tasks_checked=%d\n", len(sites), len(rows))
	return totals(a.db)
}

func totals(db *sql.DB) error {
	var files, size, members, shares, jobs, unassigned, unknown, strict int64
	err := db.QueryRow(`select count(*),coalesce(sum(bytes),0),(select count(*) from members),(select count(*) from shares),
 (select count(*) from video),count(*) filter(where token_id=0),(select count(*) from video where token_id=0),
 (select count(*) from policies where mode='token') from files`).Scan(&files, &size, &members, &shares, &jobs, &unassigned, &unknown, &strict)
	if err == nil {
		fmt.Printf("files=%d bytes=%d members=%d shares=%d tasks=%d files_without_key=%d tasks_without_key=%d token_policies=%d\n", files, size, members, shares, jobs, unassigned, unknown, strict)
	}
	return err
}
