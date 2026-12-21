// SPDX-License-Identifier: MIT
package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"net/http"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode"
)

type channelCommand struct {
	Action, Name, Group, Models, Proxy, Secret, Proof, Revision string
	ID, Priority, Weight                                        int64
	Enable                                                      bool
}
type channelInfo struct {
	siteRow
	Name, Group, Models string
	Created             int64  `json:"created_time"`
	Test                string `json:"test_model"`
	Priority, Weight    int64
	Ban                 int `json:"auto_ban"`
	Multi               struct {
		Multi bool `json:"is_multi_key"`
	} `json:"channel_info"`
	Mapping            string `json:"model_mapping"`
	StatusMap          string `json:"status_code_mapping"`
	Header             string `json:"header_override"`
	Params             string `json:"param_override"`
	Tag, Remark, Other string
}

var groupName = regexp.MustCompile("^[a-zA-Z0-9_.-]{1,64}$")
var modelName = regexp.MustCompile("^(muse-[a-z0-9.-]+|sam-[0-9.]+)$")
var stale = errors.New("渠道状态有变化，请重新读取。没有自动重复提交")
var badGrant = errors.New("凭据无法验证，请检查权限及有效期")
var verifyOnly = errors.New("请检查原版站长会话、二次验证和渠道。未保存凭据")

func uniqueCSV(s string, pattern *regexp.Regexp, limit int) bool {
	if len(s) > limit {
		return false
	}
	seen := map[string]bool{}
	for _, item := range strings.Split(s, ",") {
		if !pattern.MatchString(item) || seen[item] {
			return false
		}
		seen[item] = true
	}
	return true
}
func (v *vault) official(ch channelInfo) bool {
	var s struct {
		Plugin string `json:"task_plugin_key"`
	}
	var settings struct {
		Config struct {
			Primary string `json:"primary_domain"`
			Compat  string `json:"compat_domain"`
		} `json:"plugin_config"`
	}
	return ch.ID > 0 && ch.Created > 0 && ch.Type == 61 && !ch.Multi.Multi &&
		(ch.BaseURL == "" || ch.BaseURL == "https://api.meta.ai" || ch.BaseURL == "https://api.meta.ai/") &&
		json.Unmarshal([]byte(ch.Setting), &s) == nil && s.Plugin == pluginKey &&
		json.Unmarshal([]byte(ch.Settings), &settings) == nil && settings.Config.Primary == v.main && settings.Config.Compat == v.compat
}
func (c channelInfo) revision() string {
	b, _ := json.Marshal(c)
	return modeHash(string(b))
}
func (a *app) inventory(r *http.Request) (map[int64]channelInfo, error) {
	rows := map[int64]channelInfo{}
	e := pages(a, r, "channel/?type=61", func(ch channelInfo) error {
		if a.vault.official(ch) {
			if _, seen := rows[ch.ID]; seen {
				return stale
			}
			rows[ch.ID] = ch
		}
		return nil
	})
	if e != nil {
		return nil, stale
	}
	return rows, nil
}
func channelPath(id int64) string { return "channel/" + strconv.FormatInt(id, 10) }
func (a *app) checked(r *http.Request, id int64, rev string) (channelInfo, error) {
	var ch channelInfo
	if id <= 0 || a.api(r, channelPath(id), &ch) != nil || ch.ID != id || !a.vault.official(ch) || rev != "" && rev != ch.revision() {
		return channelInfo{}, stale
	}
	return ch, nil
}

// Only predefined relative routes below; never relay arbitrary paths or raw
// management replies to the browser. HTTP 200 does not imply business success.
func (a *app) managementPost(r *http.Request, path string, data dict, proof string, out any) error {
	b, e := json.Marshal(data)
	if e != nil {
		return stale
	}
	req := r.Clone(r.Context())
	req.Header.Del("X-Security-Proof")
	if proof != "" {
		req.Header.Set("X-Security-Proof", proof)
	}
	raw, n := a.internal(req, "POST", "/api/"+path, b)
	defer clear(raw)
	var response struct {
		Success bool
		Data    json.RawMessage
	}
	if n != 200 || json.Unmarshal(raw, &response) != nil || !response.Success || out != nil && json.Unmarshal(response.Data, out) != nil {
		return stale
	}
	return nil
}
func (a *app) channelStore(r *http.Request, ch channelInfo, secret string, previous int64) error {
	if !a.vault.official(ch) || !validStaticKey(secret) {
		return verifyOnly
	}
	old, found := a.vault.snapshot().Channels[ch.ID]
	// A different Key at the same ID cannot safely explain old task origins.
	if found && (old.Created != ch.Created || old.Key != secret) {
		return errors.New("该编号已有其他凭据，请使用接替渠道，禁止覆盖历史关联")
	}
	if previous == 0 {
		previous = old.Previous
	}
	if err := a.vault.change(func(d *grants) {
		d.Channels[ch.ID] = grant{Key: secret, Created: ch.Created, Previous: previous, Blocked: ch.Status != 1}
	}); err != nil {
		return badVault
	}
	return a.siteBinding(r, ch)
}
func (a *app) siteBinding(r *http.Request, ch channelInfo) error {
	v := a.vault
	// Do not rewrite existing owners or collapse a multi-site configuration.
	_, err := a.db.ExecContext(r.Context(), "insert into sites(channel_id,main,compat) values(?,?,?) on conflict(channel_id) do update set main=excluded.main,compat=excluded.compat", ch.ID, v.main, v.compat)
	if err != nil {
		return stale
	}
	return nil
}
func (a *app) reconcile(r *http.Request, rows map[int64]channelInfo) error {
	v := a.vault
	changes := map[int64]grant{}
	for id, g := range v.snapshot().Channels {
		ch, ok := rows[id]
		blocked := !ok || ch.Status != 1 || ch.Created != g.Created
		if blocked != g.Blocked || g.HistoryAt > 0 && (!ok || ch.Status != 2 || ch.Created != g.Created) {
			g.HistoryAt = 0
			g.Blocked = blocked
			changes[id] = g
		}
	}
	// Suspend externally mounted credentials as well, including deleted channels.
	if a.playback != nil && a.playback.origin != nil {
		for id := range fileIDs(a.playback.origin.folder) {
			if _, ok := v.snapshot().Channels[id]; ok {
				continue
			}
			ch, ok := rows[id]
			if key := readChannelFile(a.playback.origin.folder, id); validStaticKey(key) {
				changes[id] = grant{Key: key, Blocked: !ok || ch.Status != 1, Created: ch.Created}
			}
		}
	}
	if len(changes) > 0 {
		if err := v.change(func(d *grants) {
			for id, item := range changes {
				d.Channels[id] = item
			}
		}); err != nil {
			return err
		}
	}
	for id, ch := range rows {
		if g, ok := v.snapshot().Channels[id]; ok && g.Created == ch.Created {
			if err := a.siteBinding(r, ch); err != nil {
				return err
			}
		}
	}
	return nil
}
func (a *app) listChannels(r *http.Request) (dict, error) {
	rows, e := a.inventory(r)
	if e != nil {
		return nil, e
	}
	if e = a.reconcile(r, rows); e != nil {
		return nil, e
	}
	v := a.vault
	d := v.snapshot()
	ids := []int64{}
	for id := range rows {
		ids = append(ids, id)
	}
	slices.Sort(ids)
	list := []dict{}
	for _, id := range ids {
		row := rows[id]
		g, ok := d.Channels[id]
		state := "待授权"
		if ok {
			switch {
			case g.Created != row.Created:
				state = "编号冲突，已锁定"
			case g.Blocked && g.HistoryAt > 0:
				state = "退役 · 历史只读"
			case g.Blocked:
				state = "已封存"
			default:
				state = "已同步"
			}
		}
		list = append(list, dict{"id": id, "name": row.Name, "group": row.Group, "status": row.Status, "state": state, "historical": g.Blocked && g.HistoryAt > 0, "previous": g.Previous, "revision": row.revision(), "models": row.Models})
	}
	missing := 0
	for id := range d.Channels {
		if _, ok := rows[id]; !ok {
			missing++
		}
	}
	backend := a.playback != nil && a.playback.origin != nil
	enabled := backend && a.playback.resolver != nil
	return dict{"channels": list, "blocked": missing, "probe": backend, "lookup": enabled, "grant": a.grantHealth(r)}, nil
}

type grantInfo struct {
	ID       int64
	Ref      string `json:"token_ref"`
	Scopes   []string
	Deadline int64 `json:"expires_at"`
}

func (a *app) verifyGrant(r *http.Request, key string) (grantInfo, error) {
	var all struct{ Items []grantInfo }
	if !scopedCredential.MatchString(key) || a.api(r, "user/access_tokens", &all) != nil {
		return grantInfo{}, badGrant
	}
	for _, row := range all.Items {
		if row.Ref != modeHash(key) {
			continue
		}
		if row.ID <= 0 || !slices.Equal(row.Scopes, []string{"log:read"}) || row.Deadline != 0 && row.Deadline <= time.Now().Unix() {
			break
		}
		var res struct{ Total *int }
		if a.routeAPI(r.Context(), key, "task?platform="+pluginKey+"&page_size=1", &res) == nil && res.Total != nil {
			return row, nil
		}
	}
	return grantInfo{}, badGrant
}
func (a *app) grantHealth(r *http.Request) dict {
	file := ""
	if a.playback != nil && a.playback.resolver != nil {
		file = a.playback.resolver.file
	}
	t := a.vault.task(file)
	if t == "" {
		return dict{"state": "未授权"}
	}
	row, e := a.verifyGrant(r, t)
	if e != nil {
		return dict{"state": "检查失败，请核对签发账号、权限或是否失效"}
	}
	return dict{"state": "可用", "id": row.ID, "deadline": row.Deadline}
}
func (a *app) rotateGrant(r *http.Request, secret string) (dict, error) {
	row, e := a.verifyGrant(r, secret)
	if e != nil {
		return nil, e
	}
	if e = a.vault.change(func(d *grants) { d.Task = secret; d.TokenID = row.ID; d.Deadline = row.Deadline }); e != nil {
		return nil, e
	}
	return dict{"id": row.ID, "deadline": row.Deadline, "message": "已验证并保存专用只读令牌。请确认任务核对正常后在原版后台撤销旧令牌"}, nil
}

func (a *app) catalog(r *http.Request, ch channelInfo) bool {
	var list []string
	if a.api(r, "channel/fetch_models/"+strconv.FormatInt(ch.ID, 10), &list) != nil {
		return false
	}
	for _, m := range strings.Split(ch.Models, ",") {
		if !slices.Contains(list, m) {
			return false
		}
	}
	return len(list) > 0
}
func (a *app) setChannelStatus(r *http.Request, row channelInfo, status int) error {
	// rc.53 may report HTTP 200 with data=false before its new channel is
	// loaded into the route cache. Retry only a confirmed no-op on the same
	// unchanged disabled row. Never retry creation or an ambiguous write.
	for turn, pause := range []time.Duration{0, 1, 2, 3, 4, 5} {
		if pause > 0 {
			select {
			case <-r.Context().Done():
				return stale
			case <-time.After(pause * time.Second):
			}
		}
		if _, err := a.checked(r, row.ID, row.revision()); err != nil {
			return err
		}
		changed := false
		err := a.managementPost(r, channelPath(row.ID)+"/status", dict{"status": status}, "", &changed)
		latest, re := a.checked(r, row.ID, "")
		if re != nil || latest.Created != row.Created {
			return stale
		}
		if latest.Status == status {
			break
		}
		if err != nil || changed || status != 1 || turn == 5 || latest.revision() != row.revision() {
			return stale
		}
		if turn == 0 {
			log.Printf("meta admin channel=%d waiting for native route cache", row.ID)
		}
	}
	defer a.stopChannelReads(row.ID)
	return a.vault.change(func(d *grants) {
		if g, ok := d.Channels[row.ID]; ok {
			g.Blocked = status != 1
			g.HistoryAt = 0
			d.Channels[row.ID] = g
		}
	})
}
func (a *app) createChannel(r *http.Request, cmd channelCommand) (dict, error) {
	name := strings.TrimSpace(cmd.Name)
	if !validStaticKey(cmd.Secret) || name == "" || len(name) > 128 || strings.IndexFunc(name, unicode.IsControl) >= 0 || strings.Contains(name, cmd.Secret) {
		return nil, badGrant
	}
	rows, err := a.inventory(r)
	if err != nil {
		return nil, err
	}
	for _, row := range rows {
		if row.Name == name {
			return nil, errors.New("名称已存在，请先检查该渠道，避免重复添加")
		}
	}
	p, err := a.runningPlugin(r)
	if err != nil || p.Meta.effective() != "provider" {
		return nil, errors.New("请在原版 rc.53 激活完整转发模式")
	}
	v := a.vault
	var previous channelInfo
	setting, _ := json.Marshal(dict{"task_plugin_key": pluginKey, "pass_through_body_enabled": true, "proxy": cmd.Proxy})
	settings, _ := json.Marshal(dict{"plugin_config": dict{"primary_domain": v.main, "compat_domain": v.compat}})
	payload := dict{"name": name, "key": cmd.Secret, "type": 61, "status": 2, "base_url": "https://api.meta.ai", "setting": string(setting), "settings": string(settings),
		"models": cmd.Models, "group": cmd.Group, "test_model": "muse-catalog-check", "priority": cmd.Priority, "weight": cmd.Weight, "auto_ban": 0}
	if cmd.Action == "rotate" {
		previous, err = a.checked(r, cmd.ID, cmd.Revision)
		if err != nil || cmd.Revision == "" || previous.Status != 1 {
			return nil, stale
		}
		if older, ok := v.snapshot().Channels[previous.ID]; ok && (older.Key == cmd.Secret || older.Created != previous.Created) {
			return nil, errors.New("旧凭据与新凭据相同或渠道身份变化，未执行换钥")
		}
		// Preserve native channel options; never copy a key, usage, stale test
		// result, channel ID, health state, or billing counter into the successor.
		for k, value := range (dict{"group": previous.Group, "priority": previous.Priority, "weight": previous.Weight, "auto_ban": previous.Ban,
			"models": previous.Models, "test_model": previous.Test, "setting": previous.Setting, "settings": previous.Settings, "model_mapping": previous.Mapping,
			"status_code_mapping": previous.StatusMap, "param_override": previous.Params, "header_override": previous.Header, "tag": previous.Tag, "remark": previous.Remark, "other": previous.Other}) {
			if value != "" {
				payload[k] = value
			}
		}
		payload["test_model"] = previous.Test
		cmd.Enable = true
	} else {
		if cmd.ID != 0 || !uniqueCSV(cmd.Group, groupName, 64) || !uniqueCSV(cmd.Models, modelName, 2048) || cmd.Weight < 0 || cmd.Weight > 1000000 || cmd.Priority < 0 || cmd.Priority > 1000000 {
			return nil, errors.New("请核对渠道名称、分组、模型和优先级")
		}
		if cmd.Proxy != "" {
			if _, e := proxyAddress(cmd.Proxy); e != nil {
				return nil, errors.New("仅支持合法的 SOCKS5H 代理地址")
			}
		}
	}
	var saved struct {
		ID  int64
		IDs []int64
	}
	if e := a.managementPost(r, "channel/", dict{"mode": "single", "channel": payload}, "", &saved); e != nil || saved.ID <= 0 || !slices.Equal(saved.IDs, []int64{saved.ID}) || rows[saved.ID].ID != 0 {
		return nil, errors.New("创建未确认。请先刷新原版后台，勿重复提交")
	}
	id := saved.ID
	incomplete := fmt.Errorf("原版已返回渠道 %d，尚未确认同步，请核对此编号，勿重复创建", id)
	ch, err := a.checked(r, id, "")
	if err != nil || ch.Status != 2 || ch.Name != name || ch.Models != payload["models"] || ch.Group != payload["group"] {
		return nil, incomplete
	}
	if a.channelStore(r, ch, cmd.Secret, previous.ID) != nil {
		return nil, fmt.Errorf("渠道 %d 已创建，独立凭据或站点关联未写入，请核对存储", id)
	}
	if !cmd.Enable {
		return dict{"id": id, "message": "凭据已加密保存，渠道保留停用。启用前请先检查模型与价格"}, nil
	}
	if !a.catalog(r, ch) {
		return nil, fmt.Errorf("渠道 %d 已封存。无法确认所有模型可见，原渠道未改变", id)
	}
	if previous.ID != 0 {
		if _, e := a.checked(r, previous.ID, previous.revision()); e != nil {
			return nil, stale
		}
	}
	if e := a.setChannelStatus(r, ch, 1); e != nil {
		return nil, fmt.Errorf("渠道 %d 已同步，原版启用状态未确认，请刷新检查，勿重复添加", id)
	}
	if previous.ID != 0 {
		if err = a.setChannelStatus(r, previous, 2); err != nil {
			// Only undo the new grant after observing that the old channel is
			// still active. An uncertain status is never grounds to cut both.
			old, oe := a.checked(r, previous.ID, "")
			live, ne := a.checked(r, id, "")
			if oe == nil && ne == nil && old.Status == 1 && live.Status == 1 && live.Created == ch.Created {
				if a.setChannelStatus(r, live, 2) == nil {
					return nil, fmt.Errorf("旧渠道仍启用，接替渠道 %d 已回退为停用", id)
				}
			}
			return nil, fmt.Errorf("请立即核对渠道 %d 与 %d 的实际状态，不要重复换钥", previous.ID, id)
		}
		return dict{"id": id, "message": fmt.Sprintf("渠道 %d 已接替 %d。旧渠道保留供历史任务使用，请勿删除或覆盖", id, previous.ID)}, nil
	}
	return dict{"id": id, "message": "已核对模型目录、启用并同步渠道"}, nil
}
func (a *app) manageChannel(r *http.Request, cmd channelCommand) (dict, error) {
	switch cmd.Action {
	case "list":
		return a.listChannels(r)
	case "task":
		return a.rotateGrant(r, cmd.Secret)
	case "create", "rotate":
		return a.createChannel(r, cmd)
	case "authorize", "check", "disable", "enable", "history", "seal":
	default:
		return nil, stale
	}
	ch, err := a.checked(r, cmd.ID, cmd.Revision)
	if err != nil || cmd.Revision == "" {
		return nil, stale
	}
	switch cmd.Action {
	case "history", "seal":
		// A separate, explicit root action. Never change host routing or expose a key.
		g, ok := a.vault.snapshot().Channels[ch.ID]
		if !ok || !g.Blocked || ch.Status != 2 || g.Created != ch.Created {
			return nil, stale
		}
		message := "渠道保持停用，独立历史读取已封存"
		if cmd.Action == "history" {
			if g.HistoryAt != 0 || !validStaticKey(g.Key) || a.playback == nil || a.playback.origin == nil || !slices.Contains(strings.Split(ch.Models, ","), model) {
				return nil, stale
			}
			if rt := a.playback.routes; rt != nil {
				copy := ch.siteRow
				copy.Status = 1
				o, e := rt.client(ch.ID, copy)
				if e != nil || o == nil {
					return nil, errors.New("请先明确原渠道代理或可信出口，未授权历史读取")
				}
				if rt.lookup(ch.ID) != o {
					o.close()
				}
			}
			g.HistoryAt = time.Now().Unix()
			message = "仅允许原渠道已有成片只读探测。渠道保持停用，不能提交新任务"
		} else {
			g.HistoryAt = 0
		}
		if e := a.vault.change(func(d *grants) { d.Channels[ch.ID] = g }); e != nil {
			return nil, badVault
		}
		a.stopChannelReads(ch.ID)
		return dict{"message": message}, nil
	case "authorize":
		var result struct{ Key string }
		if cmd.Proof == "" || strings.ContainsAny(cmd.Proof, "\n\r ") || a.managementPost(r, channelPath(ch.ID)+"/key", dict{}, cmd.Proof, &result) != nil {
			return nil, verifyOnly
		}
		// Do not accept the key shown by arbitrary callers or from another site.
		if _, e := a.checked(r, ch.ID, cmd.Revision); e != nil {
			return nil, stale
		}
		if e := a.channelStore(r, ch, result.Key, 0); e != nil {
			return nil, e
		}
		return dict{"message": "已通过原版逐渠道验证并加密同步"}, nil
	case "check":
		if !a.catalog(r, ch) {
			return nil, errors.New("原版渠道目录验证失败，请检查上游权限、模型和网络")
		}
		return dict{"message": "原版上游目录包含所选模型，未调用生成接口"}, nil
	case "enable":
		if ch.Status != 2 || !a.catalog(r, ch) {
			return nil, errors.New("无法确认停用状态或模型目录，未启用")
		}
		if err := a.setChannelStatus(r, ch, 1); err != nil {
			return nil, err
		}
	case "disable":
		if ch.Status != 1 {
			return nil, stale
		}
		if err := a.setChannelStatus(r, ch, 2); err != nil {
			return nil, err
		}
	}
	return dict{"message": "已核对原版渠道状态"}, nil
}
func (a *app) channelAdmin(w http.ResponseWriter, r *http.Request, actor int64, cmd channelCommand) {
	if a.vault == nil || r.Host != a.vault.main || actor <= 0 {
		fail(w, 403)
		return
	}
	if !switchLock.TryLock() {
		jsonReply(w, 409, dict{"message": "站长操作进行中，请稍后刷新"})
		return
	}
	defer switchLock.Unlock()
	result, err := a.manageChannel(r, cmd)
	if err != nil {
		jsonReply(w, 409, dict{"message": err.Error()})
		return
	}
	if cmd.Action != "list" && cmd.Action != "check" {
		log.Printf("meta admin actor=%d action=%s target=%d saved=%v", actor, cmd.Action, cmd.ID, result["id"])
	}
	if cmd.Action != "check" && cmd.Action != "task" && a.playback != nil && a.playback.routes != nil {
		if a.playback.routes.refresh(r.Context(), a, strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")) != nil {
			result["warning"] = "代理同步未确认，请检查渠道代理及读取权限"
		}
	}
	jsonReply(w, 200, result)
}
