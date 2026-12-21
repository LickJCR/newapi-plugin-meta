// SPDX-License-Identifier: MIT
package main

const channelPage = `
<section id="channels">
<h2>Meta 官方渠道</h2>
<p>仅管理本站绑定的单密钥渠道。渠道、分组、价格和用户权限仍由 New API 管理。同步的密钥只供本站视频探测使用。</p>
<button id="chList">读取渠道与授权</button> <button id="chNew" class="secondary">＋ 新增渠道</button>
<p id="chHealth" aria-live="polite"></p>
<div id="chRows"></div>
<fieldset hidden id="chForm">
<legend id="chHeading">新增官方渠道</legend>
<label>渠道名称<input id="chName" maxlength="100" autocomplete="off"></label>
<div id="chOptions">
<div class="settings">
<label>分组<input id="chGroup" value="default"></label>
<label>模型<input id="chModels" value="muse-video-2.0"></label>
<label>优先级<input id="chPriority" type="number" value="0" min="0"></label>
<label>权重<input id="chWeight" type="number" value="0" min="0"></label>
</div>
<small>多个分组或模型用英文逗号分隔。只填写已定价的模型。官方地址固定为 https://api.meta.ai。</small>
<label>渠道代理（选填）<input type="password" id="chProxy" placeholder="socks5h://" autocomplete="off"></label>
<label><input type="checkbox" id="chEnable">核对目录后立即启用，允许接收客户请求</label>
</div>
<p id="chRotate" hidden>系统会生成新渠道编号并复制原路由设置。新渠道通过模型检查并启用后，旧渠道将停用。请保留原渠道和原官方 Key，以便访问历史任务。</p>
<label>Meta 官方 Key<input id="chKey" type="password" autocomplete="off" spellcheck="false"></label>
<button id="chSave">保存并同步</button><button id="chCancel" class="secondary">取消</button>
</fieldset>
<details><summary>任务归属 · 更新只读管理令牌</summary>
<p>在 New API 个人安全设置新建专用管理访问令牌，只选 log:read。可选永不过期，或定期轮换。此权限也可读取部分日志，请勿共用。</p>
<label>本次新建的管理令牌<input id="chToken" type="password" autocomplete="off"></label>
<button id="chGrant">验证并替换令牌</button>
<small>验证失败会保留原授权。旧令牌需在 New API 安全设置中单独撤销。</small>
</details>
<output id="chResult" role="status" aria-live="polite"></output>
</section>`

const channelScript = `
(()=>{
 const box=el('channels'), result=el('chResult');
 let replacing=null, busy=false;
 const wipe=()=>{for(const name of ['chToken','chKey','chProxy'])el(name).value=''};
 const close=()=>{wipe();el('chForm').hidden=true;replacing=null};
 const show=row=>{
  close();replacing=row;
  el('chHeading').textContent=row?'更换渠道 '+row.id+' 的密钥':'新增官方渠道';
  el('chName').value=row?row.name+' · 接替 '+row.id:'';
  el('chOptions').hidden=!!row;el('chRotate').hidden=!row;
  el('chEnable').checked=false;el('chForm').hidden=false;el('chName').focus()
 };
 el('chNew').onclick=()=>show(null);el('chCancel').onclick=close;
 window.addEventListener('pagehide',close);
 function paint(d){
  const g=d.grant;let ttl=g.state;
  if(g.id){
   const left=Math.ceil((g.deadline*1000-Date.now())/86400000);
   ttl+=' #'+g.id+(g.deadline?' · '+new Date(g.deadline*1000).toLocaleDateString()+' 到期':' · 永不过期');
   if(g.deadline&&left<=30)ttl+=(left<=1?' · 今天请立即轮换':left<=7?' · 本周请轮换':' · 请在 30 天内轮换')
  }
  el('chHealth').textContent='管理令牌 '+ttl+' ｜ 任务核对'+(d.lookup?'已配置':'未开启')+' ｜ 独立探测'+(d.probe?'已配置':'未开启')+(d.blocked?' ｜ '+d.blocked+' 条已移除或不匹配的关联已锁定':'');
  const rows=el('chRows');rows.replaceChildren();
  for(const row of d.channels){
   const card=document.createElement('article'),title=document.createElement('strong'),sub=document.createElement('div');
   title.textContent='#'+row.id+'  '+row.name;
   sub.textContent=(row.status===1?'启用':'停用')+' · '+row.state+' · '+row.group+(row.previous?' · 接替 #'+row.previous:'');
   card.append(title,sub);
   function action(label,fn){const b=document.createElement('button');b.className='secondary';b.textContent=label;b.onclick=fn;card.append(b)}
   const act=(kind,more={})=>runChannel({action:kind,id:row.id,revision:row.revision,...more});
   action('核对模型',()=>act('check'));
   if(row.state==='待授权'){
    action('验证码同步',()=>act('authorize',{method:'2fa'}));
    action('通行密钥同步',()=>act('authorize',{method:'passkey'}))
   }
   if(row.status===2&&d.probe&&(row.state==='已封存'||row.historical)){
    const question=row.historical?'封存这条渠道的独立历史读取权限？':'只授权本站 Resources 使用原渠道凭据检查已有成片并读取真实视频前缀？不会启用渠道。确认旧 Key 仍受信任，泄露或撤销时请保持封存。';
    action(row.historical?'彻底封存':'退役，仅历史读取',()=>{if(confirm(question))act(row.historical?'seal':'history')})
   }
   if(row.status===1)action('更换密钥',()=>show(row));
   if([1,2].includes(row.status)){
    const label=row.status===1?'停用':'启用';
    action(label,()=>{if(confirm('确认在 New API '+label+'渠道 #'+row.id+'？这将改变客户流量。'))act(row.status===1?'disable':'enable')})
   }
   rows.append(card)
  }
  if(!d.channels.length)rows.textContent='尚无绑定本站双域名的 Meta 官方单 Key 渠道。'
 }
 async function runChannel(input){
  if(busy)return;
  busy=true;result.textContent='正在核对…';
  box.querySelectorAll('button').forEach(b=>b.disabled=true);
  try{
   const auth=await (navigator.locks?navigator.locks.request('new-api:auth-refresh',refresh):refresh());
   async function post(path,obj){
    const res=await fetch(path,{method:'POST',cache:'no-store',credentials:'omit',redirect:'error',headers:{Authorization:'Bearer '+auth,'Content-Type':'application/json'},body:JSON.stringify(obj)});
    const d=await res.json();
    if(path==='/meta-admin/users'){
     if(!res.ok)throw new Error(d.message||'操作未确认，请刷新检查登录和渠道状态');
     return d
    }
    if(!res.ok||!d.success)throw new Error('安全验证失败，请检查 New API 站长二次验证设置');
    return d.data
   }
   if(input.action==='authorize'){
    const op={scope:'channel.key.read',context:{channel_id:input.id}};
    let proof;
    if(input.method==='2fa'){
     const code=prompt('授权 Resources 同步渠道 #'+input.id+'，输入站长动态验证码');if(!code){result.textContent='已取消';return}
     proof=await post('/api/verify',{...op,method:'2fa',code:code.trim()})
    }else{
     const flow=await post('/api/user/passkey/verify/begin',op),opts=flow.options||flow;
     const publicKey=PublicKeyCredential.parseRequestOptionsFromJSON(opts.publicKey||opts);
     const assertion=await navigator.credentials.get({publicKey});
     proof=await post('/api/user/passkey/verify/finish',{flow_token:flow.flow_token,credential:assertion.toJSON()})
    }
    delete input.method;input.proof=proof.proof_token
   }
   const out=await post('/meta-admin/users',{channels:input});
   if(input.action==='list')paint(out);
   else{close();try{paint(await post('/meta-admin/users',{channels:{action:'list'}}))}catch{el('chHealth').textContent='请重新读取渠道与授权'}}
   result.textContent=[out.message||'已重新读取',out.warning||''].join(' ')
  }catch(e){forget();result.textContent=e.message||'操作未确认，请先刷新。'}
  finally{wipe();busy=false;box.querySelectorAll('button').forEach(b=>b.disabled=false)}
 }
 el('chList').onclick=()=>runChannel({action:'list'});
 // Refresh on return from the native dashboard, only while this panel is in use.
 document.addEventListener('visibilitychange',()=>{
  if(document.visibilityState==='visible'&&el('chHealth').textContent&&el('chForm').hidden&&!el('chToken').value&&!busy)runChannel({action:'list'})
 });
 el('chGrant').onclick=()=>runChannel({action:'task',secret:el('chToken').value.trim()});
 el('chSave').onclick=()=>{
  const cmd={action:replacing?'rotate':'create',name:el('chName').value.trim(),secret:el('chKey').value.trim()};
  if(replacing){
   if(!confirm('确认新渠道接替 #'+replacing.id+'？旧渠道将停用，历史任务保留。'))return;
   cmd.id=replacing.id;cmd.revision=replacing.revision
  }else Object.assign(cmd,{group:el('chGroup').value.trim(),models:el('chModels').value.trim(),priority:Number(el('chPriority').value),weight:Number(el('chWeight').value),proxy:el('chProxy').value.trim(),enable:el('chEnable').checked});
  runChannel(cmd)
 };
})();
`
