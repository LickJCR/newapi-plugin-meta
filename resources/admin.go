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
	actor, e := a.root(r)
	if e != nil {
		fail(w, 403)
		return
	}
	b, e := bounded(r.Body, 512)
	var input struct {
		User int64
		Mode string
		Sync bool
	}
	if e != nil || json.Unmarshal(b, &input) != nil {
		fail(w, 400)
		return
	}
	if input.Sync && input.User == 0 && input.Mode == "" {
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
body{font:16px/1.6 system-ui;margin:10vh auto;padding:0 20px;max-width:34em;color:#182234}input,select,button{font:inherit;padding:.45em .7em;border:1px solid #bac6d5;border-radius:6px}label,input,select{display:block;margin:.6em 0}button{background:#154fbb;color:white;cursor:pointer}button:disabled{background:#697889}p{color:#435369}output{display:block;margin:1.2em 0;font-weight:600}</style>
<h1>Meta 资源权限</h1><p>沿用本站 New API 站长登录。请先在同一域名的后台登录，再查询要设置的用户。</p>
<label>New API 用户 ID<input id="uid" type="number" min="1"></label>
<button id="load">查询用户</button><output id="status" aria-live="polite"></output>
<label>文件与视频历史<select id="mode" disabled><option value="account">账号级 · 同账号共享</option><option value="token">密钥级 · 仅创建该资源的 Key</option></select></label>
<p>密钥级会隐藏无法确认创建 Key 的旧资源，并暂停项目共享。恢复账号级后，同账号各把 Key 和原项目授权将重新生效。</p>
<button id="save" disabled>保存设置</button>
<h2>同步历史</h2><p>首次安装、修改渠道域名或补录旧任务时使用。只读取原版管理接口。不会发起生成请求。</p>
<button id="sync">同步渠道与历史</button><output id="counts" aria-live="polite"></output>
<script nonce="__NONCE__">
const el=id=>document.getElementById(id);
function reset(){el('mode').disabled=el('save').disabled=true;el('status').textContent=''}
el('uid').oninput=reset;
async function refresh(){
 const res=await fetch('/api/user/auth/refresh',{method:'POST',credentials:'same-origin',redirect:'error',cache:'no-store'});
 const result=await res.json();
 if(!res.ok||!result.success||result.data?.user?.role!==100||!result.data.access_token)throw Error();
 return result.data.access_token;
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
 }catch{output.textContent='操作未确认，请检查站长登录、用户 ID 和管理接口状态。'}
 finally{for(const id of ['load','sync','uid'])el(id).disabled=false}
}
for(const id of ['load','save','sync'])el(id).onclick=()=>run(id);
</script></html>`
