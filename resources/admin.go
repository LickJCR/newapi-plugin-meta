// SPDX-License-Identifier: MIT
package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"time"
)

// This independent page is deliberately outside the New API frontend. No
// observation of its DOM, no custom user fields and no persistent admin session.
func (a *app) admin(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Referrer-Policy", "no-referrer")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	if r.Method == "GET" {
		var raw [16]byte
		if _, e := rand.Read(raw[:]); e != nil {
			fail(w, 503)
			return
		}
		nonce := hex.EncodeToString(raw[:])
		w.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'nonce-"+nonce+"'; style-src 'nonce-"+nonce+"'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
		w.Header().Set("Content-Type", "text/html; charset=utf-8")
		fmt.Fprint(w, strings.ReplaceAll(adminPage, "__NONCE__", nonce))
		return
	}
	if r.Method != "POST" || r.Header.Get("Origin") != "https://"+r.Host || r.Header.Get("Content-Type") != "application/json" || len(r.Header.Values("Authorization")) != 1 {
		fail(w, 403)
		return
	}
	// Require the native interactive dashboard session. A scoped API key
	// with read-only access must not gain policy write access through us.
	auth := r.Header.Get("Authorization")
	if !strings.HasPrefix(auth, "Bearer ") || strings.Count(auth, ".") != 2 {
		fail(w, 403)
		return
	}
	checkedAt := time.Now()
	actor, e := a.root(r)
	if e != nil {
		fail(w, 403)
		return
	}
	b, e := bounded(r.Body, 12288)
	var input struct {
		User     int64
		Mode     string
		Sync     bool
		Preview  string
		Bytes    int
		Config   previewConfig
		Plugin   *modeCommand
		Channels *channelCommand
		Review   *reviewQuery
	}
	if e != nil || json.Unmarshal(b, &input) != nil {
		fail(w, 400)
		return
	}
	if input.Review != nil {
		var request struct{ Review *reviewQuery }
		if !strictBody(b, &request) || request.Review == nil {
			fail(w, 400)
			return
		}
		a.billingReview(w, r, *request.Review)
		return
	}
	if input.Channels != nil {
		var request struct{ Channels *channelCommand }
		if !strictBody(b, &request) || request.Channels == nil {
			fail(w, 400)
			return
		}
		a.channelAdmin(w, r, actor, *request.Channels)
		return
	}
	if len(b) > 512 {
		fail(w, 400)
		return
	}
	if input.Plugin != nil {
		if input.Sync || input.User != 0 || input.Mode != "" || input.Preview != "" || input.Bytes != 0 {
			fail(w, 400)
			return
		}
		a.modeAdmin(w, r, *input.Plugin)
		return
	}
	if input.Preview != "" {
		if input.Preview == "diagnose" {
			if input.User != 0 || (input.Bytes != 2 && input.Bytes != 65536 && input.Bytes != 196608) {
				fail(w, 400)
				return
			}
			// Admin only. Fixed sizes and random bytes prevent arbitrary reflection,
			// compression bias and any dependency on a user's actual media.
			buf := make([]byte, input.Bytes)
			if _, err := rand.Read(buf); err != nil {
				fail(w, 503)
				return
			}
			w.Header().Set("Content-Type", "application/octet-stream")
			w.Header().Set("Cache-Control", "private, no-store, no-transform")
			w.Header().Set("Content-Length", strconv.Itoa(len(buf)))
			w.Header().Set("Server-Timing", fmt.Sprintf("diagnosis;dur=%.3f", float64(time.Since(checkedAt).Microseconds())/1000))
			_, _ = w.Write(buf)
			return
		}
		v := a.variants()
		if input.Sync || input.Mode != "" || input.User < 0 {
			fail(w, 400)
			return
		}
		if v == nil {
			jsonReply(w, 200, v.summary(0))
			return
		}
		if input.User > 0 {
			var target managementUser
			if a.api(r, "user/"+strconv.FormatInt(input.User, 10), &target) != nil || target.ID != input.User {
				fail(w, 404)
				return
			}
		}
		switch input.Preview {
		case "read":
		case "save":
			if v.save(actor, input.User, input.Config) != nil {
				fail(w, 400)
				return
			}
		case "clear":
			v.clear(input.User)
		default:
			fail(w, 400)
			return
		}
		stats := v.summary(input.User)
		pool := a.playback.snapshot()
		stats["origin_bytes"] = pool["origin_bytes"]
		stats["timing_ms"] = pool["timing_ms"]
		jsonReply(w, 200, stats)
		return
	}
	if input.Sync && input.User == 0 && input.Mode == "" {
		if !switchLock.TryLock() {
			fail(w, 409)
			return
		}
		defer switchLock.Unlock()
		if a.vault != nil {
			rows, err := a.inventory(r)
			if err != nil || a.reconcile(r, rows) != nil {
				fail(w, 503)
				return
			}
		}
		if e := a.sync(r.Context(), strings.NewReader(strings.TrimPrefix(auth, "Bearer "))); e != nil {
			fail(w, 503)
			return
		}
		if a.playback != nil && a.playback.routes != nil {
			if a.playback.routes.refresh(r.Context(), a, strings.TrimPrefix(auth, "Bearer ")) != nil {
				fail(w, 503)
				return
			}
		}
		var count, unknown int
		if a.db.QueryRowContext(r.Context(), "select count(*),count(*) filter(where token_id=0) from video").Scan(&count, &unknown) != nil {
			fail(w, 503)
			return
		}
		jsonReply(w, 200, dict{"tasks": count, "unassigned": unknown})
		return
	}
	if input.Sync || input.User <= 0 || (input.Mode != "" && input.Mode != "account" && input.Mode != "token") {
		fail(w, 400)
		return
	}
	var target managementUser
	if a.api(r, "user/"+strconv.FormatInt(input.User, 10), &target) != nil || target.ID != input.User {
		fail(w, 404)
		return
	}
	if input.Mode != "" && setMode(r.Context(), a.db, actor, input.User, input.Mode) != nil {
		fail(w, 503)
		return
	}
	m, e := mode(r.Context(), a.db, input.User)
	if e != nil {
		fail(w, 503)
		return
	}
	jsonReply(w, 200, dict{"user": target.ID, "username": target.Username, "mode": m})
}

const adminPage = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Meta 资源权限</title><style nonce="__NONCE__">
body{font:16px/1.6 system-ui;margin:4vh auto;padding:0 20px 60px;max-width:48em;color:#182234}input,select,button{font:inherit;padding:.45em .7em;border:1px solid #bac6d5;border-radius:6px}label,input,select{display:block;margin:.6em 0}button{background:#154fbb;color:white;cursor:pointer}button:disabled{background:#697889}p{color:#435369}output{display:block;margin:1.2em 0;font-weight:600}section{border-top:1px solid #dce2ed;margin-top:2em;padding-top:.4em}h2{margin:.8em 0 .3em}
#pluginReport{font-weight:400;white-space:pre-line;overflow-wrap:anywhere;background:#f1f6fd;border-left:3px solid #154fbb;padding:1em}
#pluginReport[data-blocked=true]{border-color:#b14715;background:#fff6ed}
#reviewOut{white-space:pre-line;overflow-wrap:anywhere}#reviewOut[data-alert=yes]{color:#932d00;background:#fff6ed}
#pluginMode{width:100%;max-width:24em}
.settings{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:0 1.25em}
.settings input,.settings select{width:100%;box-sizing:border-box}fieldset{padding:0;border:none;margin:1em 0}
button{margin:.2em .35em .2em 0}button.secondary{background:white;color:#244563}
#summary,#diagText{white-space:pre-line;font-variant-numeric:tabular-nums;background:#f1f6fd;padding:1em;border-radius:8px}
#summary:empty,#diagText:empty{display:none}small{color:#47566d}
#channels{margin:2em 0;border-block:1px solid #dae1eb;padding:0 0 1em;overflow-wrap:anywhere}
#chRows article{padding:1em;margin:0 0 .75em;border:1px solid #d6e0ef;border-radius:10px}
#chRows article div,#chHealth{color:#50617b;font-size:.93em}
#channels details{padding:.9em 0}#channels summary{cursor:pointer;color:#244563}
#chForm{border-radius:10px;background:#f1f6fd;padding:1em}
#chForm legend{font-weight:650}#channels input:not([type=checkbox]){box-sizing:border-box;width:100%}
#channels input[type=checkbox]{display:inline;width:auto}#channels [hidden]{display:none}
#chResult{white-space:normal}#channels button{cursor:pointer}
</style>
<h1>Meta 资源权限</h1><p>沿用本站 New API 站长登录。请先在同一域名的后台登录，再查询要设置的用户。</p>
<label>New API 用户 ID<input id="uid" type="number" min="1"></label>
<button id="load">查询用户</button><output id="status" aria-live="polite"></output>
<label>文件与视频历史<select id="mode" disabled><option value="account">账号级 · 同账号共享</option><option value="token">密钥级 · 仅创建该资源的 Key</option></select></label>
<p>密钥级会隐藏无法确认创建 Key 的旧资源，并暂停项目共享。恢复账号级后，同账号各把 Key 和原项目授权将重新生效。</p>
<button id="save" disabled>保存设置</button>
` + channelPage + `
<h2>同步历史</h2><p>首次安装、修改渠道域名或补录旧任务时使用。只读取原版管理接口。不会发起生成请求。</p>
<button id="sync">同步渠道与历史</button><output id="counts" aria-live="polite"></output>
<section id="billing">
<h2>视频用量核对</h2>
<p>只读筛查成功任务，每页 20 条。对照最近的提交日志，标出 30 秒输入预扣未变或凭证不足的任务。实际用满、等额结算和旧任务也可能入列。请用站内任务号核对预扣、官方用量和历史退款，勿重复提交或直接按列表退款。</p>
<label>任务类型<select id="reviewKind"><option value="video_edit">视频编辑</option><option value="video_extension">视频续写</option></select></label>
<button id="reviewStart">检查最新一页</button><button id="reviewNext" disabled>检查下一页</button>
<output id="reviewOut" aria-live="polite"></output>
</section>
<section id="plugin">
<h2>插件运行模式</h2>
<p>适用于本站全部 Meta 渠道。正常站点保持自动识别。手动指定会跳过能力探测，不能添加宿主缺少的协议。</p>
<label>目标模式<select id="pluginMode">
<option value="auto">自动识别（推荐）</option>
<option value="images">图片和视频任务</option>
<option value="video">仅视频任务</option>
<option value="provider">完整转发</option>
</select></label>
<button id="pluginCheck" class="secondary">检查兼容性</button>
<button id="pluginApply" disabled>确认切换</button>
<button id="pluginUndo" class="secondary" disabled>检查上一模式</button>
<output id="pluginReport" aria-live="polite">点击检查可查看实际生效模式、绑定渠道与定价提示。检查不会发起生成或切换插件。</output>
<small>需要恢复默认时，选择「自动识别」并重新检查。切换不会修改价格或渠道，若曾手动调整定价，回退时请一并核对。</small>
</section>
<section>
<h2>播放网络诊断</h2>
<p>使用当前主站线路，测量小请求和媒体大小的数据传输，约 0.5 MiB。只需站长登录，不读取用户视频或调用生成模型。</p>
<button type="button" id="diag">开始诊断</button>
<output aria-live="polite" id="diagText"></output>
<small>线路估算包含浏览器、代理和往返。任务、身份与原片检查取本站最近的实际播放统计。两域名真实画面和代理节点需另做浏览器测试。</small>
<h2>视频播放优化</h2>
<p>先读取站点设置。原片用于下载及编辑。浏览器明确发起播放时，优先使用已生成的副本。</p>
<button id="pRead" class="secondary">读取设置与统计</button>
<fieldset id="prefs" disabled>
<div class="settings">
<label>站点默认模式<select id="pMode"><option value="off">关闭</option><option value="demand">按需生成</option><option value="early">提前生成</option></select></label>
<label>播放画质<select id="pQuality"><option value="720">720p 标准</option><option value="540">540p 节省空间</option></select></label>
<label>缓存上限（MiB）<input type="number" min="128" max="51200" id="pLimit"></label>
<label>保留时间（小时）<input type="number" min="1" max="168" id="pHours"></label>
<label>编码方式<select id="codec"><option value="">自动 · 快速定位</option><option value="seek">半秒关键帧 · 无 B 帧</option><option value="linear">一秒关键帧 · 无 B 帧</option><option value="half">半秒关键帧 · 标准</option><option value="legacy">一秒关键帧 · 旧版</option></select></label>
<label>首次刷新<select id="burst"><option value="0">按索引自动</option><option value="32">32 KiB</option><option value="64">64 KiB</option><option value="128">128 KiB</option></select></label>
<label>原片 HEAD 核验<select id="lease"><option value="0">严格 · 每次核验</option><option value="1">1 秒内复用成功核验</option><option value="2">实验 · 2 秒内复用成功结果</option></select></label>
<label>已就绪副本链接<select id="readyLinks"><option value="0">保留原地址及 307</option><option value="1">直接使用带版本的 data.url</option></select></label>
<label>跳转发送策略<select id="flow"><option value="">自动 · 连续拖动时分批发送</option><option value="flush">首批优先 · 余量立即发送</option><option value="off">保留原分段策略</option></select></label>
<label>播放明细<select id="trace"><option value="0">关闭</option><option value="1">开启 · 最近 64 次，仅内存</option></select></label>
</div>
<small>自动模式先发关键帧附近的数据。开启明细可按响应头 X-Meta-Trace 核对请求。关闭会清空内存明细。Caddy 的播放统计可能保留匿名编号。</small><p></p>
<small>短时复用可能延后感知原片撤回。仍逐次校验用户、Key 和任务。版本链接失效时需要重新查任务。切换编码或画质会清理可再生成的副本。</small><p></p>
<small>按需模式复用完整读取的原片。提前模式会在查询到任务成功后取回原片，未观看也会产生流量。同一时间仅转码一条，内存压力达 70% 暂停开工。</small><p></p>
<button id="pSave">保存站点设置</button><button id="pClear" class="secondary">清理播放副本</button>
<h3>按用户覆盖模式</h3>
<div class="settings"><label>用户 ID<input id="pUser" type="number" min="1" placeholder="输入用户编号"></label>
<label>播放模式<select id="pOverride" disabled><option value="inherit">跟随站点</option><option value="off">关闭</option><option value="demand">按需生成</option><option value="early">提前生成</option></select></label></div>
<button id="pQuery" class="secondary">读取用户设置</button><button id="pApply" disabled>保存用户设置</button>
</fieldset>
<output id="pResult" aria-live="polite"></output><div id="summary"></div></section>
<script nonce="__NONCE__">
const el=id=>document.getElementById(id);
function reset(){el('mode').disabled=el('save').disabled=true;el('status').textContent=''}
el('uid').oninput=reset;
// Never persist dashboard credentials. The server still verifies each action.
let cachedAuth='',until=0;
function forget(){cachedAuth='';until=0}
window.addEventListener('pagehide',forget);
document.addEventListener('visibilitychange',()=>{if(document.hidden)forget()});
` + channelScript + `
async function refresh(){
 if(cachedAuth&&Date.now()<until)return cachedAuth;
 const res=await fetch('/api/user/auth/refresh',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store'});
 const result=await res.json();
 if(!res.ok||!result.success||result.data?.user?.role!==100||!result.data.access_token)throw Error();
 cachedAuth=result.data.access_token;until=Date.now()+45000;
 setTimeout(()=>{if(Date.now()>=until)forget()},45100);
 return cachedAuth;
}
async function run(action){
 const write=action==='save',sync=action==='sync';
 const user=Number(el('uid').value),mode=write?el('mode').value:'';
 if(!sync&&(!Number.isSafeInteger(user)||user<=0))return;
 if(write&&!confirm('确认变更用户 '+user+' 的资源权限？'))return;
 reset();
 for(const id of ['load','sync','uid'])el(id).disabled=true;
 const output=el(sync?'counts':'status');output.textContent='正在核对…';
 try{
 const auth=await (navigator.locks?navigator.locks.request('new-api:auth-refresh',refresh):refresh());
 const res=await fetch('/meta-admin/users',{method:'POST',credentials:'omit',redirect:'error',headers:{Authorization:'Bearer '+auth,'Content-Type':'application/json'},body:JSON.stringify(sync?{sync:true}:{user,mode})});
 if(!res.ok)throw Error();
 const data=await res.json();
 if(sync){output.textContent='历史任务 '+data.tasks+' 条，未确认创建 Key '+data.unassigned+' 条';return}
 if(data.user!==user)throw Error();
 el('mode').value=data.mode;el('mode').disabled=el('save').disabled=false;
 output.textContent=(write?'已保存 · ':'')+data.username+' · '+user+' · '+(data.mode==='token'?'密钥级':'账号级')
 }catch{forget();output.textContent='操作未确认，请检查站长登录、用户 ID 和管理接口状态。'}
 finally{for(const id of ['load','sync','uid'])el(id).disabled=false}
}
for(const id of ['load','save','sync'])el(id).onclick=()=>run(id);
let reviewPage=0;
const reviewOut=el('reviewOut'),reviewKind=el('reviewKind'),first=el('reviewStart'),nextReview=el('reviewNext');
reviewKind.onchange=()=>{reviewPage=0;reviewOut.textContent='';nextReview.disabled=true};
async function review(page){
 first.disabled=nextReview.disabled=reviewKind.disabled=true;
 reviewOut.textContent='正在检查第 '+page+' 页…';
 try{
  const auth=await (navigator.locks?navigator.locks.request('new-api:auth-refresh',refresh):refresh());
  const res=await fetch('/meta-admin/users',{method:'POST',credentials:'omit',redirect:'error',cache:'no-store',
   headers:{Authorization:'Bearer '+auth,'Content-Type':'application/json'},
   body:JSON.stringify({review:{action:reviewKind.value,page}})});
  if(!res.ok)throw Error();
  const d=await res.json();
  reviewOut.textContent=['成功任务共 '+d.total+' 条，第 '+page+' 页检查 '+d.scanned+' 条，本页待核对 '+d.items.length+' 条。',
   ...d.items.map(t=>t.task_id+'　渠道 '+t.channel+'　任务额度 '+t.quota+'　'+t.reason)].join('\n');
  reviewOut.dataset.alert=d.items.length?'yes':'no';
  reviewPage=page;nextReview.disabled=!d.more;
 }catch{forget();reviewOut.textContent='本页未完成，请核对站长权限和任务接口。未改动账单。'}
 finally{first.disabled=reviewKind.disabled=false}
}
first.onclick=()=>review(1);nextReview.onclick=()=>review(reviewPage+1);
const registrationNames={auto:'自动识别',images:'图片和视频任务',video:'仅视频任务',provider:'完整转发'};
let plan=null,priorMode='';
const pluginSelect=el('pluginMode'),pluginApply=el('pluginApply'),pluginReport=el('pluginReport');
function invalidatePlan(){plan=null;pluginApply.disabled=true;pluginReport.textContent='目标模式已变化，请重新检查。'}
pluginSelect.onchange=invalidatePlan;
async function registration(action){
 const target=pluginSelect.value,write=action==='apply',previous=plan;
 if(write&&(!previous||previous.block||!previous.snapshot||previous.target!==target||
    !confirm('确认切换所有 Meta 渠道到「'+registrationNames[target]+'」？如有在途任务或配置变化将停止。')))return;
 plan=null;
 for(const id of ['pluginCheck','pluginMode','pluginApply','pluginUndo'])el(id).disabled=true;
 pluginReport.textContent=write?'正在激活并核对结果…':'正在核对插件、渠道和价格…';
 try{
  const auth=await (navigator.locks?navigator.locks.request('new-api:auth-refresh',refresh):refresh());
  const res=await fetch('/meta-admin/users',{method:'POST',credentials:'omit',redirect:'error',cache:'no-store',
    headers:{Authorization:'Bearer '+auth,'Content-Type':'application/json'},
    body:JSON.stringify({plugin:{action,target,snapshot:write?previous.snapshot:''}})});
  const x=await res.json();
  if(!res.ok){if(!x.problem)throw Error();pluginReport.textContent=x.problem;pluginReport.dataset.blocked='true';return}
  if(write)priorMode=previous.selected;
  const lines=['Meta '+x.version+' · '+(x.selected==='auto'?'自动识别':'手动指定')+' · 当前生效 '+registrationNames[x.effective],
   '启用渠道 '+x.channels+' 个 · 目标 '+registrationNames[target]+'（'+registrationNames[x.expected]+'）'];
  if(x.note)lines.push(x.note);
  if(x.block)lines.push('暂不能切换。'+x.block);
  else if(write)lines.push('切换成功，已回读活动版本。');
  else if(target===x.selected)lines.push('当前已使用该设置。');
  else {lines.push('初步检查通过，应用时由 New API 最终校验。');plan=x}
  pluginReport.textContent=lines.join(String.fromCharCode(10));pluginReport.dataset.blocked=String(!!x.block);
 }catch{forget();pluginReport.dataset.blocked='true';pluginReport.textContent='结果未确认，请核对站长登录及活动版本，再重新检查。'}
 finally{el('pluginCheck').disabled=pluginSelect.disabled=false;pluginApply.disabled=!plan;el('pluginUndo').disabled=!priorMode}
}
el('pluginCheck').onclick=()=>registration('check');
pluginApply.onclick=()=>registration('apply');
el('pluginUndo').onclick=()=>{pluginSelect.value=priorMode;invalidatePlan();registration('check')};
const resetPreview=()=>{el('pOverride').disabled=el('pApply').disabled=true};
el('pUser').oninput=resetPreview;
let busy=false;
el('diag').onclick=async()=>{
 const btn=el('diag'),result=el('diagText');
 btn.disabled=true;result.textContent='测量中…';
 const median=a=>{a.sort((x,y)=>x-y);return (a[Math.floor(a.length/2)]+a[Math.floor((a.length-1)/2)])/2};
 try{
  const auth=await(navigator.locks?navigator.locks.request('new-api:auth-refresh',refresh):refresh());
  const request=async body=>{
   const res=await fetch('/meta-admin/users',{method:'POST',credentials:'omit',cache:'no-store',redirect:'error',headers:{Authorization:'Bearer '+auth,'Content-Type':'application/json'},body:JSON.stringify(body),signal:AbortSignal.timeout(20000)});
   if(!res.ok)throw Error();return res
  };
  const stats=await (await request({preview:'read'})).json();
  const samples={2:[],65536:[],196608:[]},wire=[];
  for(const bytes of [2,65536,2,196608,2,65536,196608]){
   const start=performance.now();
   const res=await request({preview:'diagnose',bytes});
   if((await res.arrayBuffer()).byteLength!==bytes)throw Error();
   const elapsed=performance.now()-start;
   samples[bytes].push(elapsed);
   const t=/diagnosis;dur=([0-9.]+)/.exec(res.headers.get('server-timing')||'');
   if(bytes===2&&t)wire.push(Math.max(0,elapsed-Number(t[1])))
  }
  const ms=k=>stats.timing_ms?.[k]?.p50;
  const value=n=>n==null?'暂无样本':Math.round(n)+' ms';
  const path=wire.length?median(wire):null;
  const head=ms('preview_head'),task=ms('preview_task'),authMs=ms('auth');
  const parts=[['入站线路',path],['原片核验',head],['任务读取',task],['身份校验',authMs]].filter(x=>x[1]!=null).sort((a,b)=>b[1]-a[1]);
  result.innerText=['当前域名 '+location.host+' · 各组中位数','2 字节 '+value(median(samples[2]))+'，线路估算 '+value(path),
   '64 KiB '+value(median(samples[65536]))+'，192 KiB '+value(median(samples[196608])),
   '最近全站播放 · 身份 '+value(authMs)+'，任务 '+value(task)+'，原片 HEAD '+value(head),
   parts.length===4?'建议优先检查'+parts[0][0]+'。任务和 HEAD 同时进行，勿相加。':'站内样本不足，暂不判定瓶颈。'].join(String.fromCharCode(10))
 }catch{forget();result.textContent='诊断未完成，请核对站长登录和网络。'}finally{btn.disabled=false}
};

async function preview(action,personal){
 if(busy)return;
 const user=personal?Number(el('pUser').value):0;
 if(personal&&(!Number.isSafeInteger(user)||user<1))return;
 const config=personal?{mode:el('pOverride').value}:{mode:el('pMode').value,quality:+el('pQuality').value,hours:+el('pHours').value,mib:+el('pLimit').value,tuning:{profile:el('codec').value,burst_kib:+el('burst').value,check_seconds:+el('lease').value,ready_links:el('readyLinks').value==='1',flow:el('flow').value,trace:el('trace').value==='1'}};
 if(action==='save'&&!personal&&(!el('pHours').reportValidity()||!el('pLimit').reportValidity()))return;
 if(action!=='read'&&!confirm(action==='clear'?'仅清理可再生成的播放副本？':'确认保存'+(user?'用户 '+user:'全站')+' 的播放设置？提前生成会增加回源流量。'))return;
 busy=true;el('prefs').disabled=true;
 const out=el('pResult');out.textContent='正在核对…';
 try{
 const auth=await(navigator.locks?navigator.locks.request('new-api:auth-refresh',refresh):refresh());
 const res=await fetch('/meta-admin/users',{method:'POST',credentials:'omit',redirect:'error',headers:{Authorization:'Bearer '+auth,'Content-Type':'application/json'},body:JSON.stringify({preview:action,user,config})});
 if(!res.ok)throw Error();
 const d=await res.json();
 if(!d.available){out.textContent='当前服务未启用播放缓冲或缺少编码器。';return}
 if(personal){el('pOverride').value=d.override||'inherit';el('pApply').disabled=el('pOverride').disabled=false}
 else{el('pMode').value=d.config.mode; el('pQuality').value=d.config.quality;el('pLimit').value=d.config.mib;el('pHours').value=d.config.hours;
 const t=d.config.tuning||{};el('codec').value=t.profile||'';el('burst').value=t.burst_kib||0;el('lease').value=t.check_seconds||0;el('readyLinks').value=Number(!!t.ready_links);el('flow').value=t.flow||'';el('trace').value=Number(!!t.trace)}
 el('prefs').disabled=false;
 out.textContent=(action==='save'?'已保存':action==='clear'?'已清理，正在读取的文件将延后移除':'已读取')+(user?' · 用户 '+user:' · 站点');
 const mib=n=>(Number(n||0)/1048576).toFixed(2);
 const ms=k=>d.timing_ms?.[k]?.p50==null?'—':d.timing_ms[k].p50.toFixed(1)+' ms';
 el('summary').textContent=[
  '缓存 '+d.entries+' 条，已用 '+mib(d.cached_bytes)+' / '+d.config.mib+' MiB',
  '运行 '+Number(d.running)+'，排队 '+d.queue+'，预取 '+d.warming,
  '本次启动后全站生成 '+(d.generated||0)+' 条，失败 '+(d.errors||0)+' 条，命中 '+(d.hits||0)+' 次',
  '累计 CPU '+((d.cpu_ms||0)/1000).toFixed(2)+' 核秒，峰值 '+((d.peak_rss_kib||0)/1024).toFixed(1)+' MiB',
  '副本分段 '+(d.range_requests||0)+' 次，首段 '+(d.intro_ranges||0)+'，跳转 '+(d.jump_ranges||0)+'，快速跳转 '+(d.rapid_ranges||0)+'，续读 '+(d.continuous_ranges||0),
  '成功索引 '+(d.indexed||0)+'，关键帧 '+(d.keyframes||0)+'，索引分段 '+(d.indexed_ranges||0)+'，索引降级 '+(d.index_fallbacks||0),
  '首批刷新 '+(d.first_flushes||0)+'，原片核验复用 '+(d.head_reused||0)+'，版本直读 '+(d.direct_reads||0)+'，跳转 '+(d.redirects||0),
  '校验期间取消 '+(d.check_stops||0)+' 次，正文中止 '+(d.body_stops||0)+' 次',
  '源文件 HEAD '+(d.head_checks||0)+' 次，并发合并 '+(d.head_joins||0)+' 次，失败 '+(d.head_failures||0)+' 次',
  '快速起播 '+(d.fast_starts||0)+' 次，分批发送 '+(d.paced_tails||0)+' 次，中途停止 '+(d.paced_stops||0)+' 次，停止后未写出 '+mib(d.unsent_bytes)+' MiB',
  '跳转后首次续读保护 '+(d.resume_windows||0)+' 次，提前中止 '+(d.resume_stops||0)+' 次',
  '最近 128 次各阶段中位数 · HEAD '+ms('preview_head')+'，任务 '+ms('preview_task')+'，身份 '+ms('auth')+'，副本校验 '+ms('preview_check'),
  '播放池回源正文 '+mib(d.origin_bytes)+' MiB，提前预取 '+mib(d.warm_body_bytes)+' MiB',
  'Resources 向代理写出副本 '+mib(d.served_bytes)+' MiB。浏览器收到的字节和目标画面耗时需在客户端测量。'
 ].join(String.fromCharCode(10));
 if(!personal&&d.receipts?.length){
  const labels={jump:'跳转',intro:'开头',stream:'顺播',resume:'跳转后首次续读',scrub:'连续拖动',exact:'指定区间',check:'核验'};
  const lines=d.receipts.slice(0,10).map(x=>new Date(x.at_ms).toLocaleTimeString()+' '+x.id+' '+(labels[x.kind]||x.kind)+' '+(x.stopped?'已停止':x.status)+' · 起点 '+x.offset+' · '+x.bytes+' 字节 · '+(x.reused?'已复用':'核验 '+(x.origin_us/1000).toFixed(1))+' / 首写 '+(x.first_us/1000).toFixed(1)+' / 总计 '+(x.elapsed_us/1000).toFixed(1)+' ms');
  el('summary').textContent+=String.fromCharCode(10)+'最近播放明细（毫秒）'+String.fromCharCode(10)+lines.join(String.fromCharCode(10));
 }
 }catch{forget();out.textContent='未能完成操作。请核对登录状态、用户编号及设置，再重新读取。'}
 finally{busy=false}
}
el('pRead').onclick=()=>preview('read',false);el('pSave').onclick=()=>preview('save',false);
el('pClear').onclick=()=>preview('clear',false);el('pQuery').onclick=()=>preview('read',true);el('pApply').onclick=()=>preview('save',true);
</script></html>`
