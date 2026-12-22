// SPDX-License-Identifier: MIT
package main

import (
	"encoding/json"
	"net/http"
	"strconv"
)

// The stock task list omits both data and private plugin_state. Match a
// submission receipt to the task and surface unchanged 30s reserves. The
// owner can verify them against the exact plugin marker and vendor receipt.
type reviewQuery struct {
	Action string
	Page   int
}
type reviewTask struct {
	taskRow
	Quota     *int64
	Submitted int64 `json:"submit_time"`
}
type reviewLog struct {
	logRow
	Quota *int64
}

func reviewReason(t reviewTask, logs []reviewLog) string {
	const unknown = "凭证不足"
	var found *reviewLog
	for i, l := range logs {
		if matchLog(t.taskRow, l.logRow) == 0 {
			continue
		}
		var meta struct {
			Actual *int64 `json:"actual_quota"`
		}
		if json.Unmarshal([]byte(l.Other), &meta) == nil && meta.Actual != nil {
			continue
		}
		if found != nil {
			return unknown
		}
		found = &logs[i]
	}
	var entry struct {
		Facts struct {
			Input *float64 `json:"input_video_seconds"`
		} `json:"usage_facts"`
	}
	if found == nil || found.Quota == nil || *found.Quota < 0 || json.Unmarshal([]byte(found.Other), &entry) != nil ||
		entry.Facts.Input == nil || *entry.Facts.Input < 0 || *entry.Facts.Input > 30 {
		return unknown
	}
	if *entry.Facts.Input == 30 && *found.Quota == *t.Quota {
		return "30 秒预扣未变"
	}
	return ""
}

// Bound each click to one task page and at most one receipt page. Missing
// or ambiguous evidence is never proof of either settlement or a refund.
func (a *app) billingReview(w http.ResponseWriter, r *http.Request, q reviewQuery) {
	if (q.Action != "video_edit" && q.Action != "video_extension") || q.Page < 1 || q.Page > 100000 {
		fail(w, 400)
		return
	}
	const size = 20
	var res struct {
		Page  int
		Total *int
		Items []reviewTask
	}
	path := "task?platform=" + pluginKey + "&status=SUCCESS&action=" + q.Action + "&page_size=20&p=" + strconv.Itoa(q.Page)
	if a.api(r, path, &res) != nil || res.Page != q.Page || res.Total == nil || *res.Total < 0 ||
		len(res.Items) != min(size, max(0, *res.Total-(q.Page-1)*size)) {
		fail(w, 502)
		return
	}
	seen := map[string]bool{}
	var start, end int64
	for _, t := range res.Items {
		if t.Platform != pluginKey || t.Status != "SUCCESS" || t.Action != q.Action || !taskID.MatchString(t.Task) ||
			seen[t.Task] || t.Channel <= 0 || t.User <= 0 || t.Quota == nil || *t.Quota < 0 || t.Submitted <= 0 {
			fail(w, 502)
			return
		}
		seen[t.Task] = true
		if start == 0 || start > t.Submitted {
			start = t.Submitted
		}
		end = max(end, t.Submitted)
	}
	var logs struct {
		Page  int
		Total *int
		Items []reviewLog
	}
	if len(res.Items) > 0 {
		path = "log/?type=2&model_name=" + model + "&page_size=100&p=1&start_timestamp=" + strconv.FormatInt(max(1, start-120), 10) + "&end_timestamp=" + strconv.FormatInt(end+120, 10)
		if a.api(r, path, &logs) != nil || logs.Page != 1 || logs.Total == nil || *logs.Total < len(logs.Items) || len(logs.Items) > 100 {
			fail(w, 502)
			return
		}
	}
	items := []dict{}
	for _, t := range res.Items {
		if reason := reviewReason(t, logs.Items); reason != "" {
			items = append(items, dict{"task_id": t.Task, "channel": t.Channel, "quota": *t.Quota, "reason": reason})
		}
	}
	w.Header().Set("Cache-Control", "private, no-store")
	jsonReply(w, 200, dict{"items": items, "scanned": len(res.Items), "total": *res.Total, "more": *res.Total > q.Page*size})
}
