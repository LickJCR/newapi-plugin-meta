// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"fmt"
	"net/url"
	"sync"
	"time"

	"golang.org/x/sync/singleflight"
)

// This is an index of verified task origins, never a grant to view a task.
// Only the positive channel id survives a lookup. No dashboard session or
// customer headers are reused. A fixed IPv6 origin needs no channel:read.
type taskResolver struct {
	file    string
	flights singleflight.Group
	slots   chan struct{}
	pending chan playKey
	mu      sync.Mutex
	retry   map[string]time.Time
}

func newTaskResolver(file string) *taskResolver {
	return &taskResolver{file: file, slots: make(chan struct{}, 4), pending: make(chan playKey, 64), retry: make(map[string]time.Time)}
}

func videoAction(action string) bool {
	switch action {
	case "text_to_video", "image_to_video", "video_extension", "audio_to_video", "video_edit":
		return true
	}
	return false
}

func (a *app) queueTaskChannel(ctx context.Context, id string) {
	p := a.playback
	if p == nil || p.resolver == nil {
		return
	}
	k := playKey{task: id, kind: "video"}
	if a.db.QueryRowContext(ctx, "select owner_id from video where id=? and kind='video' and channel_id=0 and status='SUCCESS'", id).Scan(&k.user) != nil {
		return
	}
	select {
	case p.resolver.pending <- k:
	default:
		p.count("lookup_queue_full", 1)
	}
}

// Collect missing history and newly completed jobs even if the submitter
// never polled. Scan in small pages, outside the request path. Failed lookups
// back off; they never trigger a second generation, proxy or credential.
func (a *app) runTaskResolver(ctx context.Context) {
	p := a.playback
	timer := time.NewTimer(4 * time.Second)
	defer timer.Stop()
	var seq int64
	for {
		select {
		case <-ctx.Done():
			return
		case k := <-p.resolver.pending:
			a.resolveRoute(ctx, k)
		case <-timer.C:
			rows, err := a.db.QueryContext(ctx, `select seq,id,owner_id from video
                where seq>? and channel_id=0 and kind='video' and
                (status='SUCCESS' or (status!='FAILURE' and created_at>unixepoch()-3600))
                order by seq limit 4`, seq)
			if err == nil {
				var batch []playKey
				for rows.Next() {
					k := playKey{kind: "video"}
					if rows.Scan(&seq, &k.task, &k.user) == nil {
						batch = append(batch, k)
					}
				}
				rows.Close()
				if len(batch) < 4 {
					seq = 0
				}
				for _, k := range batch {
					if ctx.Err() == nil {
						a.resolveRoute(ctx, k)
					}
				}
			}
			timer.Reset(30 * time.Second)
		}
	}
}

func (a *app) resolveRoute(ctx context.Context, k playKey) int64 {
	if k.channel > 0 {
		return k.channel
	}
	p := a.playback
	l := p.resolver
	if l == nil {
		if p.routes != nil {
			return 0
		}
		return a.probeChannel(ctx, k)
	}
	if !taskID.MatchString(k.task) || k.user <= 0 || ctx.Err() != nil {
		return 0
	}
	// Account sharing may authorize a viewer other than the original Key.
	// Coalesce only the owner-scoped channel fact, never access decisions.
	id := fmt.Sprintf("%d/%s", k.user, k.task)
	result := l.flights.DoChan(id, func() (any, error) {
		tc, cancel := context.WithTimeout(p.ctx, 3*time.Second)
		defer cancel()
		var saved, creator int64
		if a.db.QueryRowContext(tc, `select channel_id,token_id from video
           where id=? and owner_id=? and kind='video' and status!='FAILURE'`, k.task, k.user).Scan(&saved, &creator) != nil {
			return int64(0), nil
		}
		if saved > 0 {
			return saved, nil
		}
		l.mu.Lock()
		skip := time.Now().Before(l.retry[id])
		l.mu.Unlock()
		if skip {
			p.count("lookup_backoff", 1)
			return int64(0), nil
		}
		select {
		case l.slots <- struct{}{}:
			defer func() { <-l.slots }()
		default:
			p.count("lookup_busy", 1)
			return int64(0), nil
		}
		defer p.elapsed("resolve_route", time.Now())
		channel, delay := a.lookupTask(tc, k, creator)
		l.mu.Lock()
		if delay > 0 {
			if len(l.retry) >= 1024 {
				for key, until := range l.retry {
					if time.Now().After(until) {
						delete(l.retry, key)
					}
				}
			}
			if len(l.retry) < 1024 {
				l.retry[id] = time.Now().Add(delay)
			}
		} else {
			delete(l.retry, id)
		}
		l.mu.Unlock()
		return channel, nil
	})
	select {
	case <-ctx.Done():
		return 0
	case got := <-result:
		if got.Shared {
			p.count("lookup_shared", 1)
		}
		n, _ := got.Val.(int64)
		return n
	}
}

func (a *app) lookupTask(ctx context.Context, k playKey, creator int64) (int64, time.Duration) {
	p := a.playback
	token := readCredential(p.resolver.file)
	if !scopedCredential.MatchString(token) {
		p.count("lookup_no_auth", 1)
		return 0, 15 * time.Second
	}
	var answer struct {
		Total int
		Items []taskRow
	}
	path := "task?platform=" + pluginKey + "&page_size=2&task_id=" + url.QueryEscape(k.task)
	p.count("lookup_requests", 1)
	if a.routeAPI(ctx, token, path, &answer) != nil {
		p.count("lookup_errors", 1)
		return 0, 10 * time.Second
	}
	if answer.Total != 1 || len(answer.Items) != 1 {
		p.count("lookup_not_unique", 1)
		return 0, 5 * time.Second
	}
	row := answer.Items[0]
	if row.Task != k.task || row.Platform != pluginKey || row.User != k.user || row.Channel <= 0 || !videoAction(row.Action) {
		p.count("lookup_mismatch", 1)
		return 0, time.Minute
	}
	if row.Status != "SUCCESS" {
		p.count("lookup_pending", 1)
		return 0, 2 * time.Second
	}
	// Refuse concurrent reassignment, cross-site records or a changed creator.
	// Never grant or rebind a token using this management response.
	res, e := a.db.ExecContext(ctx, `update video set channel_id=?,status='SUCCESS'
       where id=? and owner_id=? and token_id=? and kind='video' and status!='FAILURE'
       and channel_id in (0,?) and exists (select 1 from sites s join sites z
       on z.channel_id=0 and z.main=s.main and z.compat=s.compat where s.channel_id=?)`,
		row.Channel, k.task, k.user, creator, row.Channel, row.Channel)
	if e != nil {
		p.count("lookup_errors", 1)
		return 0, 5 * time.Second
	}
	if n, e := res.RowsAffected(); e != nil || n != 1 {
		p.count("lookup_mismatch", 1)
		return 0, time.Minute
	}
	p.count("lookup_bound", 1)
	return row.Channel, 0
}
