// SPDX-License-Identifier: MIT
package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"strings"
	"sync"
	"time"
)

// Only the mode literal can vary. No arbitrary source, URL, version, channel
// edits or price writes from the browser. Keep this pin in sync with plugin.js.
const pluginRelease = "2.3.13"
const pluginDigest = "94d27bd5bd990112dd89445d5bc968f9d1305b33dd4a8b05e560e29e23839901"
const pluginPath = "plugin/task/" + pluginKey

var switchLock sync.Mutex
var runModes = []string{"auto", "provider", "images", "video"}

type modeCommand struct{ Action, Target, Snapshot string }
type registration struct {
	Key, Version string
	Models       []string
	Relay        []json.RawMessage
}
type pluginStatus struct {
	Meta            registration
	Active, Enabled bool
	Hash            string   `json:"source_hash"`
	State           string   `json:"runtime_status"`
	Pending         int      `json:"in_flight_count"`
	Skipped         []string `json:"skipped_routes"`
	Channels        int      `json:"channel_count"`
}
type modeReport struct {
	Version   string `json:"version"`
	Selected  string `json:"selected"`
	Effective string `json:"effective"`
	Target    string `json:"target"`
	Expected  string `json:"expected"`
	Snapshot  string `json:"snapshot"`
	Active    int    `json:"channels"`
	Block     string `json:"block"`
	Note      string `json:"note"`
}

func modeHash(s string) string { return fmt.Sprintf("%x", sha256.Sum256([]byte(s))) }
func modeVersion(m string) string {
	if m == "auto" {
		return pluginRelease
	}
	return pluginRelease + "-" + m + ".1"
}
func modeLiteral(m string) string { return `const RUN_MODE = "` + m + `";` }
func (m registration) effective() string {
	if len(m.Relay) == 7 && slices.Equal(m.Models, []string{model}) {
		return "provider"
	}
	if len(m.Relay) == 0 {
		if slices.Equal(m.Models, []string{model}) {
			return "video"
		}
		if slices.Equal(m.Models, []string{model, "muse-image-2.0", "muse-image-1.0"}) {
			return "images"
		}
	}
	return ""
}
func modeSource(source string, p pluginStatus, target string) (string, string, error) {
	if slices.Contains(runModes, target) && modeHash(source) == p.Hash && p.Meta.Key == pluginKey {
		for _, m := range runModes {
			if p.Meta.Version != modeVersion(m) || !strings.Contains(source, modeLiteral(m)) {
				continue
			}
			canonical := strings.Replace(source, modeLiteral(m), modeLiteral("auto"), 1)
			if modeHash(canonical) == pluginDigest {
				return strings.Replace(canonical, modeLiteral("auto"), modeLiteral(target), 1), m, nil
			}
		}
	}
	return "", "", errors.New("插件版本或源码摘要不匹配。请核对原始安装文件，禁止自动覆盖")
}
func (a *app) pluginRow(r *http.Request) (pluginStatus, error) {
	var rows []pluginStatus
	if a.api(r, "plugin/task", &rows) == nil {
		for _, row := range rows {
			if row.Meta.Key == pluginKey && row.Active && row.Enabled {
				return row, nil
			}
		}
	}
	return pluginStatus{}, errors.New("请先在 New API 激活匹配的 Meta 插件，核对路由及状态")
}

func (a *app) runningPlugin(r *http.Request) (pluginStatus, error) {
	row, e := a.pluginRow(r)
	if e == nil && (row.State != "registered" || len(row.Skipped) != 0 || row.Meta.effective() == "") {
		e = errors.New("当前 Meta 注册或路由异常，请在插件管理中回退")
	}
	return row, e
}

type boundChannel struct {
	ID                        int64
	Type, Status              int
	Models, Setting, Settings string
	Test                      string `json:"test_model"`
	Mapping                   string `json:"model_mapping"`
}

func incompatible(ch boundChannel, from, to string) string {
	if ch.Status != 1 || from == to {
		return ""
	}
	if to != "provider" && ch.Test == "muse-catalog-check" {
		return "渠道的免费目录检查依赖转发模式"
	}
	if ch.Mapping != "" && ch.Mapping != "{}" {
		return "启用渠道存在模型重定向，请先手工核对"
	}
	for _, name := range strings.Split(ch.Models+","+ch.Test, ",") {
		switch strings.TrimSpace(name) {
		case "", model:
		case "muse-image-1.0", "muse-image-2.0":
			if to == "video" {
				return "仅视频模式无法处理已开放的图片模型"
			}
			if from == "provider" || to == "provider" {
				return "图片转发与图片任务使用不同定价，请先隔离相关流量并核对两款图片的价格"
			}
		default:
			if to != "provider" {
				return "该渠道正在使用转发或其他模型"
			}
		}
	}
	return ""
}

// Include the native row versions in a short-lived optimistic check, never
// expose channel settings or price data. Only inspect this plugin's models.
func (a *app) planMode(r *http.Request, target string) (modeReport, pluginStatus, string, error) {
	var out modeReport
	p, e := a.runningPlugin(r)
	if e != nil {
		return out, p, "", e
	}
	var detail struct{ Source string }
	if a.api(r, pluginPath, &detail) != nil {
		return out, p, "", errors.New("未能读取已激活版本")
	}
	src, selected, e := modeSource(detail.Source, p, target)
	if e != nil {
		return out, p, "", e
	}
	out = modeReport{Selected: selected, Effective: p.Meta.effective(), Version: p.Meta.Version, Target: target, Expected: target}
	if target == "auto" {
		// The full kit targets stock rc.53. The upload response is checked again
		// before activation, including when a fork has backported partial APIs.
		out.Expected = "provider"
		if selected == "auto" {
			out.Expected = out.Effective
		}
	}
	if p.Pending != 0 {
		out.Block = "仍有在途任务，请等任务结束后重试"
	}
	var channels []boundChannel
	e = pages(a, r, "channel/?type=61", func(c boundChannel) error {
		var s struct {
			Key string `json:"task_plugin_key"`
		}
		if c.Type != 61 {
			return nil
		}
		if c.Setting != "" && json.Unmarshal([]byte(c.Setting), &s) != nil {
			return errors.New("invalid channel settings")
		}
		if s.Key != pluginKey {
			return nil
		}
		channels = append(channels, c)
		if c.Status == 1 {
			out.Active++
		}
		if why := incompatible(c, out.Effective, out.Expected); why != "" && out.Block == "" {
			out.Block = fmt.Sprintf("渠道 %d · %s", c.ID, why)
		}
		return nil
	})
	if e != nil || out.Active != p.Channels {
		return out, p, "", errors.New("绑定渠道数量或设置不一致，请重新检查")
	}
	slices.SortFunc(channels, func(x, y boundChannel) int { return int(x.ID - y.ID) })
	served := map[string]bool{}
	for _, ch := range channels {
		if ch.Status != 1 {
			continue
		}
		for _, n := range strings.Split(ch.Models, ",") {
			served[strings.TrimSpace(n)] = true
		}
	}
	var issues []struct {
		Plugin string `json:"plugin_key"`
		Name   string `json:"model_name"`
		Reason string
	}
	if a.api(r, "option/model_pricing/issues", &issues) != nil {
		return out, p, "", errors.New("无法核对原版任务价格告警")
	}
	for _, issue := range issues {
		if issue.Plugin == pluginKey && served[issue.Name] && issue.Reason != "stale" && out.Block == "" {
			out.Block = "原版报告任务价格缺失或不兼容，请检查 " + issue.Name
		}
	}
	prices := []string{}
	for _, n := range []string{model, "muse-image-1.0", "muse-image-2.0"} {
		var pricing struct {
			Entries []struct {
				Name       string `json:"model_name"`
				Version    string
				Configured map[string]json.RawMessage
			}
		}
		if a.api(r, "option/model_pricing?model="+n, &pricing) != nil || len(pricing.Entries) != 1 || pricing.Entries[0].Name != n {
			return out, p, "", errors.New("未能核对定价，请在模型定价中检查 " + n)
		}
		row := pricing.Entries[0]
		prices = append(prices, row.Version)
		if served[n] && len(row.Configured) == 0 && out.Block == "" {
			out.Block = "请先在模型定价中核对 " + n
		}
	}
	if out.Expected != out.Effective {
		out.Note = "注册接口将变化。停用渠道重新启用前须复核模型、测试项和图片价格。任务模式不提供文字、动态目录和转发专属设置，请勿重存原渠道。"
	} else {
		out.Note = "接口类型不变，沿用当前定价。"
	}
	b, _ := json.Marshal([]any{p.Hash, target, out.Expected, channels, prices})
	out.Snapshot = modeHash(string(b))
	return out, p, src, nil
}

type installedMode struct {
	Meta    registration
	Skipped []string                  `json:"skipped_routes"`
	Issues  []struct{ Reason string } `json:"pricing_issues"`
}

func (a *app) modePost(r *http.Request, path string, data dict) (installedMode, error) {
	body, _ := json.Marshal(data)
	b, status := a.internal(r, "POST", "/api/"+path, body)
	var envelope struct {
		Success bool
		Data    *installedMode
	}
	if status != 200 || json.Unmarshal(b, &envelope) != nil || !envelope.Success || envelope.Data == nil {
		return installedMode{}, errors.New("New API 未确认操作，请核对版本、宿主能力和路由")
	}
	return *envelope.Data, nil
}

func (a *app) applyMode(r *http.Request, cmd modeCommand) (modeReport, error) {
	if !switchLock.TryLock() {
		return modeReport{}, errors.New("其他管理员正在操作，请稍后检查")
	}
	defer switchLock.Unlock()
	out, prev, source, e := a.planMode(r, cmd.Target)
	if e != nil || cmd.Action == "check" {
		return out, e
	}
	if cmd.Action != "apply" || cmd.Snapshot != out.Snapshot || out.Block != "" {
		return out, errors.New("检查结果已变化或存在阻止项，请重新检查")
	}
	if cmd.Target == out.Selected {
		return out, nil
	}
	hash := modeHash(source)
	// Once a confirmed write starts, a browser disconnect must not strand the
	// site between activation and verification/rollback.
	ctx, cancel := context.WithTimeout(context.WithoutCancel(r.Context()), 75*time.Second)
	defer cancel()
	r = r.WithContext(ctx)
	// Same key + same version + same source is idempotent. Do not overwrite
	// an existing remark or re-enable a stored version just to inspect it.
	var versions []struct {
		Version string
		Hash    string `json:"source_hash"`
	}
	if a.api(r, pluginPath+"/versions", &versions) != nil {
		return out, errors.New("无法核对版本历史")
	}
	version := modeVersion(cmd.Target)
	known := false
	for _, v := range versions {
		if v.Version == version {
			if v.Hash != hash {
				return out, errors.New("同版本已存在不同源码，请检查版本历史")
			}
			known = true
		}
	}
	var candidate installedMode
	if known {
		e = a.api(r, pluginPath+"?version="+version, &candidate)
	} else {
		candidate, e = a.modePost(r, "plugin/task", dict{"source": source, "sourceSha256": hash, "remark": "Meta · " + cmd.Target})
	}
	if e != nil || candidate.Meta.Key != pluginKey || candidate.Meta.Version != version || candidate.Meta.effective() != out.Expected || len(candidate.Skipped) > 0 {
		return out, errors.New("候选模式未通过原版注册或路由检查，未发起激活")
	}
	again, _, _, e := a.planMode(r, cmd.Target)
	if e != nil || again.Block != "" || again.Snapshot != out.Snapshot {
		return out, errors.New("插件、任务、渠道或价格有变化，未发起激活")
	}
	activate := func(version string) (installedMode, error) {
		return a.modePost(r, pluginPath+"/activate", dict{"version": version})
	}
	active, activateErr := activate(version)
	live, readErr := a.pluginRow(r)
	var stale bool
	for _, issue := range active.Issues {
		if issue.Reason == "stale" {
			stale = true
		} else {
			activateErr = errors.New("定价不兼容")
		}
	}
	if activateErr == nil && readErr == nil && live.State == "registered" && len(live.Skipped) == 0 && live.Hash == hash && live.Meta.effective() == out.Expected {
		out.Version = version
		out.Selected = cmd.Target
		out.Effective = out.Expected
		if stale {
			out.Note += " 已保留未使用的任务价格，后台可能显示旧定价提示。"
		}
		out.Snapshot = ""
		return out, nil
	}
	if readErr == nil && live.Hash == prev.Hash {
		return out, errors.New("未完成激活，已确认原版本保持运行")
	}
	if readErr == nil && live.Hash == hash && live.Pending == 0 {
		if _, e = activate(prev.Meta.Version); e == nil {
			if old, err := a.runningPlugin(r); err == nil && old.Hash == prev.Hash {
				return out, errors.New("激活或价格校验失败，已切回原模式，定价未写入")
			}
		}
	}
	return out, errors.New("无法确认安全回退，请立即在 New API 核对活动版本与在途任务")
}

func (a *app) modeAdmin(w http.ResponseWriter, r *http.Request, cmd modeCommand) {
	if !slices.Contains(runModes, cmd.Target) || (cmd.Action != "check" && cmd.Action != "apply") {
		fail(w, 400)
		return
	}
	out, e := a.applyMode(r, cmd)
	if e != nil {
		jsonReply(w, 409, dict{"problem": e.Error()})
		return
	}
	jsonReply(w, 200, out)
}
