// 定制宿主已有图片任务协议但识别失败？上传前将下一行的 auto 改为 images，跳过全部能力探测。原版保留 auto。
const RUN_MODE = "auto";
// images 仅同步图片及视频任务，video 仅视频，provider 完整转发。所有绑定渠道共用，切换前核对路由、任务价格和在途任务。
// Meta Model API. New API v1 task + provider hooks. One upload, no external dependencies.
const MODEL = "muse-video-2.0";
const BASE = "https://api.meta.ai";
const RATIO = ["16:9", "9:16", "4:3", "3:4", "1:1", "21:9"];
const SIZE = ["1280x720", "720x1280", "960x720", "720x960", "720x720", "1680x720"];
const EXTERNAL_RESERVE = 30;
const USAGE_RECHECKS = 2;
const LIMIT = {image: 50000000, video: 52428800, audio: 134217728};
const TYPES = {
  image: ["image/png","image/jpeg","image/gif","image/webp","image/x-icon","image/vnd.microsoft.icon"],
  video: ["video/mp4","video/quicktime"],
  audio: ["audio/mpeg","audio/mp3","audio/wav","audio/x-wav","audio/ogg","audio/flac","audio/x-flac","audio/mp4","audio/m4a","audio/x-m4a"]
};
const PROBE = "muse_check";
const UPLOAD = "muse_upload";
const INPUTS = ["model","prompt","duration","seconds","ratio","size","resolution","moderation","safety_identifier",
  "reference_images","reference_audios","reference_videos","previous_video","input_reference","input_video_seconds"];

// On provider-capable hosts only video uses tasks. New API dispatches and
// bills these standard endpoints on the same type-61 channel.
const TEXT_MODELS = ["muse-spark-1.3","muse-spark-1.2","muse-spark-1.1","muse-ember-1.1","muse-ember-1.0","muse-wonder-1.0"];
const IMAGE_MODELS = ["muse-image-2.0","muse-image-1.0"];
// This name is only a channel test target. Never advertise it as a model.
const TARGETS=[MODEL,"muse-voice-transcribe-1.0","muse-realtime-voice-1.0","sam-3.1"].concat(TEXT_MODELS,IMAGE_MODELS);
const CATALOG_CHECK = "muse-catalog-check";
const TEST_PATH = "/v1/chat/completions";
const RESPONSES = "/v1/responses";
const GENERATE = "/v1/images/generations";
const EDIT = "/v1/images/edits";
const STANDARD = [
  [TEST_PATH,TEXT_MODELS],
  ["/v1/messages",TEXT_MODELS],
  [RESPONSES,TEXT_MODELS.concat(["muse-image-1.0","sam-3.1"])],
  [GENERATE,IMAGE_MODELS],
  [EDIT,IMAGE_MODELS]
];
// The host validates metadata before any request hook. Only inspect the local
// v1 surface here. There is no version, route-schema or protocol-list query.
// These markers cover the tested stock builds and partial provider backports.
// An indistinguishable legacy runtime must still be able to load video tasks.
function hostMode() {
  if(typeof utils==="undefined" || !utils) return "video";
  // Stock rc.50 introduced the media pair with provider relay. A backport
  // can expose the same relay without the optional request helpers.
  const media=typeof utils.media==="function";
  const mediaText=typeof utils.mediaText==="function";
  if(media && mediaText) return "provider";
  if(media || mediaText || typeof utils.fetch==="function") return "images";
  if(typeof utils.hasCapability==="function") {
    for(const name of ["json-order@1","duration-auto@1"]) {
      try { if(utils.hasCapability(name)===true) return "images"; }
      catch(_) { /* Older forks can reject unknown capability names. */ }
    }
  }
  return "video";
}
if (!["auto","provider","images","video"].includes(RUN_MODE))
  throw new Error("RUN_MODE must be auto, provider, images or video");
const automatic=RUN_MODE==="auto";
// A forced registration must never read optional host properties, even for diagnostics.
const mode=automatic?hostMode():RUN_MODE;
const labelZh=automatic?"自动识别为":"手动指定为";
const labelEn=automatic?"Auto. ":"Manual. ";
const providerHost=mode==="provider";
const imageTasks=mode==="images";
const providerMeta = providerHost ? {
  keyHint: {en:"One official Meta key. Fetch the live catalog, then choose priced models. Leave both voice models unselected.",zh:"仅填官方原始 Key。获取上游目录后按需勾选已定价的模型。请勿勾选两个语音模型。"},
  channelConfig: {type:"object",properties:{
    primary_domain:{type:"string",title:{en:"Primary download domain",zh:"主站下载域名"},
      description:{en:"With Meta Resources and Caddy. Hostname only, e.g. api.example.com. Leave blank for stock links.",zh:"配合资源服务和 Caddy。只填域名，如 api.example.com。留空保留原链接。"}},
    compat_domain:{type:"string",title:{en:"Compatibility download domain",zh:"Meta 兼容下载域名"},
      description:{en:"With Meta Resources and Caddy. Hostname only, e.g. meta.example.com. No URL or path.",zh:"配合资源服务和 Caddy。只填域名，如 meta.example.com，不填协议和路径。"}},
    catalog_target:{type:"string",default:MODEL,title:{en:"Free catalog check target",zh:"免费目录检查目标"},
      enum:["any"].concat(TARGETS),enumTitles:[{en:"Any visible model",zh:"任意可见模型（渠道连通性）"}].concat(TARGETS.map(n=>({en:n,zh:n}))),
      description:{en:"For the muse-catalog-check test only. Never generates content.",zh:"仅对测试模型 muse-catalog-check 生效，仅查权限，不执行生成。"}},
    trusted_durations:{type:"boolean",default:false,title:{en:"Trust declared upload durations",zh:"仅限可信客户端申报外部视频时长"},
      description:{en:"Only for multipart uploads and video file IDs. HTTP(S) always uses the 30s input reservation. Keep off on public channels.",zh:"仅用于表单和文件 ID 视频。HTTP(S) 外链固定预扣合计 30 秒输入。公开渠道请关闭。"}}
  }},
  relay:[{incoming_path:"/v1/models",upstream_path:"/v1/models",converter:"plugin"},
    {incoming_path:TEST_PATH,upstream_path:"/v1/models",models:[CATALOG_CHECK],converter:"plugin"}].concat(
    STANDARD.map(([path,models])=>({incoming_path:path,upstream_path:path,models,converter:"plugin"}))),
} : {};
export const meta = {
  apiVersion: 1, key: "meta-muse-video", version: "2.3.13"+(automatic?"":"-"+mode+".1"),
  name: "Meta", author: {name: "Muse integration"},
  description: providerHost ? {en:labelEn+"Meta relay and video tasks. Choose priced models from the live catalog. Voice models are catalog only.",zh:labelZh+"转发模式。支持动态目录、文字、图片和视频。语音仅展示。"} :
    imageTasks ? {en:labelEn+"Meta video and synchronous image tasks. Set per-model task prices.",zh:labelZh+"图片与视频任务模式。图片按张、视频按秒配置任务价格。"} :
    {en:labelEn+"Video tasks only. On a fork with openai_image support, set RUN_MODE to images before upload.",zh:labelZh+"仅视频模式。只添加 muse-video-2.0。定制版已支持图片任务时，上传前将第二行 RUN_MODE 设为 images。"},
  website: "https://dev.meta.ai/docs/models",
  baseUrl: BASE, models: imageTasks?[MODEL].concat(IMAGE_MODELS):[MODEL], auth: "api_key",
  ...(providerHost?{upstreams:["vendor"]}:{}),
  ...providerMeta,
  fetchMode: "per_task", protocols: imageTasks?
    [{name:"openai_video",models:[MODEL]},{name:"openai_image",models:IMAGE_MODELS}]:["openai_video"],
  ...(imageTasks ? {usageProfiles:[{models:IMAGE_MODELS,
    schema:{image_count:{type:"number",unit:"count",description:{en:"Returned images",zh:"成功返回的图片张数"}}},
    examples:[{label:"1 image",facts:{image_count:1}},{label:"2 images",facts:{image_count:2}}]}]}:{}),
  routes: [
    // rc.50–52 reject the optional structured-error metadata at upload.
    {method:"POST",path:"/muse/v1/videos",type:"submit",decode:"createVideo",render:"showVideo",models:[MODEL]},
    ...(providerHost ? [{method:"GET",path:"/muse/v1/videos/:task_id/content",type:"query",render:"redirectVideo"}] : []),
    {method:"GET",path:"/muse/v1/videos/:task_id",type:"query",render:"showVideo"},
    {method:"POST",path:"/muse/v1/files",type:"submit",decode:"upload",render:"fileCreated"},
    {method:"POST",path:"/muse/v1/check",type:"submit",decode:"probe",render:"checked",models:[MODEL]}],
  usageSchema: {
    seconds: {type:"number",unit:"second",description:{en:"Generated video",zh:"输出视频"}},
    input_video_seconds: {type:"number",unit:"second",description:{en:"Input video",zh:"输入视频"}}
  },
  usageExamples: [
    {label:"4s",facts:{seconds:4,input_video_seconds:0}},
    {label:"4s + 10s",facts:{seconds:10,input_video_seconds:4}}
  ]
};

function check(ok, msg) { if (!ok) throw new Error(msg); }
function object(v) { return v && typeof v === "object" && !Array.isArray(v); }
function requireFields(v, names) {
  check(object(v), "Object expected");
  for (const k of Object.keys(v)) check(names.includes(k), "Unsupported field: " + k.slice(0,48));
}
function once(o,k,v) {
  check(o[k] === undefined,"Duplicate field: " + k);
  o[k] = v;
}
function id(s) {
  check(typeof s === "string" && /^[A-Za-z0-9_-]{1,256}$/.test(s), "Invalid resource ID");
  return s;
}
function duration(n) {
  if (typeof n === "string" && /^\d{1,2}$/.test(n)) n = Number(n);
  check(Number.isInteger(n) && n >= 4 && n <= 30, "Use 4 to 30 whole seconds");
  return n;
}
const SAFE_FAILURES=["bad_request","content_policy_violation","processing_unavailable",
  "processing_timeout","processing_failed","result_transfer_failed","task_cancelled",
  "video_generation_failed","user_blocked","invalid_request","unsupported_parameter","invalid_value","server_error","unsupported_value",
  "billing_not_configured","rate_limit_exceeded","service_overloaded","backend_unavailable","gateway_timeout"];
function has(o,k) {return o!==null && o!==undefined && Object.prototype.hasOwnProperty.call(o,k);}
function boundKey(ctx,root,tid) {
  return utils.hmacSHA256("muse:channel:"+root+":"+tid,ctx.apiKey);
}
const LIST="/v1/models";

function base(ctx) {
  const root=BASE+"/v1";
  check(ctx.baseUrl===BASE || ctx.baseUrl===BASE+"/","Invalid origin. Only https://api.meta.ai is allowed");
  check(typeof ctx.apiKey==="string" && ctx.apiKey.length>0 && !/[\s\x00-\x1f\x7f]/.test(ctx.apiKey) &&
    !ctx.apiKey.startsWith("PENDING_"),"Set the channel API key");
  if(ctx.state) {
    check(!ctx.state.protocol || ctx.state.protocol==="meta","Not a Meta task");
    check(!ctx.state.root || ctx.state.root===root,"Task channel origin changed");
    if(ctx.state.keyTag) {
      const tid=id(ctx.upstreamTaskId || ctx.taskId);
      check(ctx.state.keyTag===boundKey(ctx,root,tid),"Task channel credential or identity changed");
    }
  }
  return root;
}
function modelName(ctx) {
  check((!ctx.model || ctx.model===MODEL) && (!ctx.upstreamModel || ctx.upstreamModel===MODEL),"Unexpected model. Expected muse-video-2.0");
  return MODEL;
}
// New API rejects relay-only hooks without matching routes. An undefined
// export is absent in the stock registry, including partial relay backports.
export const prepareRequest = providerHost ? relayPrepareRequest : undefined;
export const convertRequest = providerHost ? relayConvertRequest : undefined;
export const convertResponse = providerHost ? relayConvertResponse : undefined;
export const convertStreamEvent = providerHost ? relayConvertStreamEvent : undefined;

export function checkKey(ctx,key) {
  base({baseUrl:ctx.baseUrl,apiKey:key});
}
export function signRequest(ctx,req) {
  base(ctx);
  check(req.url.startsWith(BASE+"/v1/"),"Unexpected API origin");
  const path=req.url.slice(BASE.length);
  const content=/^\/v1\/videos\/[a-zA-Z0-9_-]{1,256}\/content$/.test(path);
  const read=path===LIST || TARGETS.some(m=>path===LIST+"/"+m) || content || /^\/v1\/videos\/[a-zA-Z0-9_-]{1,256}$/.test(path);
  const write=STANDARD.some(pair=>path===pair[0]) || path==="/v1/videos" || path==="/v1/files";
  check((req.method==="GET" && read) || (req.method==="POST" && write) || (req.method==="HEAD" && content),
    "Unexpected upstream method or path");
  check(req.headers && req.headers.Authorization==="Bearer "+ctx.apiKey,"Use the original channel authorization");
  return {};
}
// A shared upstream project has no per-customer file/response namespaces.
// For stateless relays refuse private upstream handles rather than reusing them.
function relayPrepareRequest(ctx,req) {
  if(!STANDARD.some(pair=>ctx.path===pair[0]) || !object(req.body) || req.model===CATALOG_CHECK) return {};
  const b=req.body;
  check(!b.previous_response_id && !b.conversation && !b.background && !b.store,"Use stateless requests with inline inputs");
  check(!b.model || b.model===req.model,"Use the original Meta model name");
  function guard(v,level) {
    if(v===null || typeof v!=="object") return;
    check(level<40,"Input exceeds maximum depth");
    for(const k of Object.keys(v)) {
      check(!["file_id","file_ids","vector_store_ids","container_id","conversation_id"].includes(k) &&
        !(k==="type" && ["item_reference","file_search","computer_use_preview","mcp","code_interpreter"].includes(v[k])),
        "Use inline media and stateless inputs");
      guard(v[k],level+1);
    }
  }
  guard(b,0);
  return {};
}
// Meta bills search queries. The host otherwise counts every web_search_call,
// including open_page and find_in_page. Keep all items in the client reply.
function searchCount(items) {
  let count=0;
  for(const item of items) {
    if(!item || item.type!=="web_search_call" || (item.status && item.status!=="completed")) continue;
    const a=item.action;
    if(!a || a.type!=="search") continue;
    const valid=q=>typeof q==="string" && q.trim().length>0;
    const queries=Array.isArray(a.queries) ? a.queries.filter(valid).length : 0;
    count+=queries || (valid(a.query) ? 1 : 0);
  }
  return Math.min(count,10000);
}
function searchTools(count,preview) {
  return {web_search:preview?0:count,web_search_preview:preview?count:0};
}
const IMAGE_TOOLS=["enable_image_search","enable_web_search","enable_shell"];
function imageFormat(value) {
  const fmt=typeof value==="string"?value.toLowerCase():"";
  if(fmt==="jpg") return "jpeg";
  return ["png","jpeg","webp"].includes(fmt)?fmt:"";
}
// SDK multipart uses one field per boolean. Only consume the three named
// edit flags. The relay sends a JSON form part, tasks send a JSON object.
function editTools(fields) {
  const prefix="tool_enablement[";
  let tools;
  for(const field of Object.keys(fields)) {
    if(!field.startsWith(prefix)) continue;
    const name=field.slice(prefix.length,-1);
    check(field.endsWith("]") && IMAGE_TOOLS.includes(name),"Unsupported tool_enablement field");
    check(!has(fields,"tool_enablement"),"Conflicting tool_enablement fields");
    const v=fields[field];
    check(v==="true" || v==="false","Expected a single boolean tool_enablement value");
    if(!tools) tools={};
    tools[name]=v==="true";
    delete fields[field];
  }
  return tools;
}
function imageRequest(req) {
  check(IMAGE_MODELS.includes(req.model),"Unknown image model");
  // Image 2 refuses stream=true. Fetch one ordinary reply and emit only
  // completed events. Image 1 supports native SSE, including usage.
  const bridge=req.stream && req.model==="muse-image-2.0";
  const out={stream:!!req.stream && !bridge,state:{image:true,bridge:!!bridge}};
  if(out.stream) out.nativeResponse=true;
  if(req.form) {
    const seen=Object.create(null);
    const files=req.form.files.map(f=>{
      const n=seen[f.field]||0;
      seen[f.field]=n+1;
      return {field:f.field,from:n ? f.field+"#"+n : f.field};
    });
    out.form={fields:Object.assign(Object.create(null),req.form.fields),files};
    const tools=editTools(out.form.fields);
    if(tools) out.form.fields.tool_enablement=JSON.stringify(tools);
    if(bridge) out.form.fields.stream="false";
  } else {
    check(object(req.body),"Image JSON expected");
    out.body=Object.assign({},req.body);
    if(bridge) out.body.stream=false;
  }
  const fields=out.body || out.form.fields;
  if(has(fields,"output_format")) {
    const fmt=imageFormat(fields.output_format);
    // convertRequest exceptions become host 500s. Leave invalid values for
    // Meta's 400 and only restore the public field name on that response.
    if(fmt) fields.output_format=fmt;
    else out.state.invalidImageFormat=true;
  }
  if(bridge) delete fields.partial_images;
  return out;
}
function imageResponse(ctx,raw) {
  const data=JSON.parse(raw);
  if(data.error) return embeddedFailure(data.error);
  const images=(Array.isArray(data.data)?data.data:[data.data]).filter(x=>object(x) &&
    [x.b64_json,x.url].some(v=>typeof v==="string" && v.trim().length>0));
  // The stock zero-count fallback retains n. Never charge a successful
  // Images response with no delivered image, or retry paid generation here.
  if(!images.length) return {error:{status:422,code:"empty_image_result",message:"Meta returned no image"}};
  if(!ctx.state.bridge) return {body:raw};
  const type=ctx.path===EDIT?"image_edit.completed":"image_generation.completed";
  const body=images.map((item,index)=>{
    const event={type,output_index:index,created_at:data.created};
    for(const k of ["b64_json","url","revised_prompt","size","background","output_format","quality"]) {
      const value=item[k]!==undefined ? item[k] : data[k];
      if(value!==undefined) event[k]=value;
    }
    if(index===images.length-1 && object(data.usage)) event.usage=data.usage;
    return "event: "+type+"\ndata: "+JSON.stringify(event)+"\n\n";
  }).join("");
  return {body:body+"data: [DONE]\n\n",contentType:"text/event-stream"};
}
function relayConvertRequest(ctx,req) {
  // Native 2xx and SSE handling stays with New API. On non-2xx the converter
  // can replace upstream error text (including billing links) before relay.
  if((ctx.path===TEST_PATH || ctx.path==="/v1/messages") && TEXT_MODELS.includes(req.model)) {
    check(object(req.body) && (!req.body.model || req.body.model===req.model),"Use the original Meta model name");
    return {body:req.body,nativeResponse:true};
  }
  if(ctx.path===GENERATE || ctx.path===EDIT) return imageRequest(req);
  if(ctx.path===RESPONSES) {
    check(object(req.body),"Responses JSON expected");
    const tools=Array.isArray(req.body.tools)?req.body.tools:[];
    const search=tools.find(t=>t && (t.type==="web_search" || t.type==="web_search_preview"));
    if(!TEXT_MODELS.includes(req.model) || !search) return {body:req.body,nativeResponse:true};
    return {body:req.body,state:{search:true,preview:search.type==="web_search_preview"}};
  }
  // The check has a channel context. Query presenters do not. Mirror the
  // resource gateway's hostname policy here without blocking paid jobs.
  for(const field of ["primary_domain","compat_domain"]) {
    const host=ctx.config && ctx.config[field];
    if(host===undefined || host==="") continue;
    check(typeof host==="string" && host.length<=253 &&
      /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i.test(host),
      "Invalid "+field+": enter a DNS name only");
  }
  // The dedicated catalog test never submits a generation.
  check(ctx.path===TEST_PATH && req.model===CATALOG_CHECK && req.body &&
    req.body.model===CATALOG_CHECK && !req.stream,"Use the non-streaming channel catalog check");
  return {method:"GET",path:LIST,stream:false,state:{testCatalog:true}};
}
function relayConvertStreamEvent(ctx,input) {
  if(!ctx || ctx.path!==RESPONSES || !ctx.state || !ctx.state.search)
    return {error:{status:400,message:"Channel catalog check does not stream"}};
  const state=ctx.state;
  if(input.done) return state.settled ? {} : {tools:searchTools(state.partial||0,state.preview)};
  const out={events:[input.event?{event:input.event,data:input.data}:{data:input.data}]};
  if(state.settled || input.data==="[DONE]") return out;
  const e=JSON.parse(input.data);
  if(e.type==="response.output_item.done" && e.item && e.item.type==="web_search_call") {
    out.state=Object.assign({},state,{partial:Math.min(10000,(state.partial||0)+searchCount([e.item]))});
  }
  // Tool counts from multiple hooks add up. Report once, never at both
  // output_item.done and response.completed.
  if(["response.completed","response.done","response.incomplete","response.failed"].includes(e.type)) {
    const items=e.response && e.response.output;
    const count=Array.isArray(items) && items.some(x=>x && x.type==="web_search_call") ?
      searchCount(items) : (state.partial || 0);
    out.tools=searchTools(count,state.preview);
    out.state=Object.assign({},state,{settled:true});
  }
  return out;
}
function catalogError(message,status) {
  return {error:{status:status||502,message:message}};
}
function checkOK(expected) {
  return {body:{id:"catalog-check",object:"chat.completion",created:Math.floor(Date.now()/1000),
    model:CATALOG_CHECK,choices:[{index:0,finish_reason:"stop",
      message:{role:"assistant",content:"Catalog check only: "+expected+" is visible. No generation requested."}}],
    usage:{prompt_tokens:0,completion_tokens:0,total_tokens:0}}};
}
function lastCheck() {
  return {next:{method:"GET",path:LIST,delayMs:3000},state:{testCatalog:true,lastCheck:true}};
}
// Check gaps on the same key after a partial or empty set of list reads.
// Each entry is a GET target, never a grant.
// Interleave list reads so a recovered directory can also return unknown IDs.
// Finish on the list: rc.53 cannot return a successful body on the last 404.
const RECOVERY=[
  MODEL,TEXT_MODELS[0],LIST,
  IMAGE_MODELS[0],TEXT_MODELS[3],TEXT_MODELS[5],"sam-3.1",LIST,
  TEXT_MODELS[1],TEXT_MODELS[2],TEXT_MODELS[4],IMAGE_MODELS[1],
  "muse-voice-transcribe-1.0","muse-realtime-voice-1.0",LIST
];
function validDetail(page,name) {
  return object(page) && !page.error && page.success!==false && page.object==="model" &&
    (page.code===undefined || page.code===0 || page.code===200) && page.id===name;
}
function catalogResult(ids) {
  if(!ids.length) return catalogError("Meta 目录为空，单模型查询也未确认可见型号。请稍后重试，若持续为空请核对团队及权限。已保存渠道不受影响。");
  return {body:{object:"list",data:ids.map(id=>({object:"model",id:id}))}};
}
function recoverCatalog(state,newIDs) {
  const ids=(state.ids||[]).slice();
  for(const name of newIDs) if(!ids.includes(name)) ids.push(name);
  let step=(state.recovery||0);
  // Start with a missing ID, skipping list checkpoints before the first probe.
  while(step<RECOVERY.length && (RECOVERY[step]===LIST ? !state.recovery : ids.includes(RECOVERY[step]))) step++;
  if(step>=RECOVERY.length || TARGETS.every(m=>ids.includes(m)) ||
     ids.length>128 || JSON.stringify(ids).length>6000) return catalogResult(ids);
  const until=state.until||Date.now()+12000;
  // One last live list read on a slow link; do not end a chain on a 404.
  if(Date.now()>=until) step=RECOVERY.length-1;
  const target=RECOVERY[step];
  return {next:{method:"GET",path:target===LIST?LIST:LIST+"/"+target,delayMs:target===LIST?500:80},
    state:{recovery:step+1,until:until,ids:ids}};
}
function relayConvertResponse(ctx,resp) {
  const test=ctx && ctx.path===TEST_PATH && ctx.state && ctx.state.testCatalog===true;
  if(ctx && !test && [TEST_PATH,"/v1/messages",RESPONSES,GENERATE,EDIT].includes(ctx.path)) {
    if(resp.status===400 && ctx.state && ctx.state.invalidImageFormat)
      return {error:{status:400,code:"invalid_value",type:"invalid_request_error",message:"Invalid output_format"}};
    if(resp.status<200 || resp.status>=300) return relayFailure(resp.status,resp.body);
    if(ctx.path!==RESPONSES && ctx.state && ctx.state.image) return imageResponse(ctx,resp.body);
    if(ctx.state && ctx.state.search) {
      const data=JSON.parse(resp.body);
      if(data.error) return embeddedFailure(data.error);
      return {body:resp.body,tools:searchTools(searchCount(data.output||[]),ctx.state.preview)};
    }
    return {body:resp.body};
  }
  check(ctx && (test || ctx.path===LIST) && resp,"Unexpected model list response");
  if(resp.status===402) return relayFailure(402);
  if(resp.status===401 || resp.status===403) return catalogError("上游拒绝读取模型目录，请检查已保存的密钥和权限。",resp.status);
  if(resp.status===429) return catalogError("上游限制了模型目录的请求频率，请稍后重试。",429);
  const state=ctx.state||{}, expected=(ctx.config && ctx.config.catalog_target)||MODEL;
  check(!test || expected==="any" || TARGETS.includes(expected),"Unknown catalog check target");
  const detail=test && state.checkDetail===true;
  const lookup=!test && state.recovery && RECOVERY[state.recovery-1];
  if(detail && resp.status===404) return lastCheck();
  if(lookup && lookup!==LIST && resp.status===404) return recoverCatalog(state,[]);
  if(resp.status>=400 && resp.status<=599) return relayFailure(resp.status,resp.body);
  if(resp.status!==200 || typeof resp.body!=="string") return catalogError("暂时无法读取上游模型目录。");
  let page;
  try {page=JSON.parse(resp.body);} catch(e) {return catalogError("上游模型目录不是有效的 JSON。");}
  if(object(page) && object(page.error) && isBillingError(page.error)) return relayFailure(402);
  if(detail || (lookup && lookup!==LIST)) {
    const target=detail?expected:lookup;
    if(!validDetail(page,target)) return catalogError("上游单模型查询没有返回指定模型 "+target+"。");
    return detail?checkOK(target):recoverCatalog(state,[target]);
  }
  if(!(object(page) && page.success!==false && !page.error &&
    (page.code===undefined || page.code===0 || page.code===200) && Array.isArray(page.data)))
    return catalogError("上游未返回有效的模型目录，请检查渠道地址、协议和访问权限。");
  // The admin catalog and the set of models bound to the video protocol
  // are independent. Return only names, never provider metadata or URLs.
  const data=[], seen=Object.create(null);
  for(const row of page.data) {
    if(!object(row) || typeof row.id!=="string") continue;
    const name=row.id.trim();
    // New API stores selected names as CSV. Reject separators, controls,
    // prototype keys and wildcard rules instead of injecting extra models.
    if(!name || name===CATALOG_CHECK || name.length>255 || /[,\x00-\x1f\x7f*]/.test(name) ||
       /^(?:__proto__|prototype|constructor|re:.*)$/.test(name)) continue;
    const id=name;
    if(!has(seen,id)) {
      seen[id]=true;
      data.push({object:"model",id:id});
    }
  }
  if(page.data.length && !data.length) return catalogError("上游目录没有可用的模型 ID，请核对上游目录。");
  if(lookup===LIST) return recoverCatalog(state,data.map(row=>row.id));
  if(test && expected==="any") {
    if(data.length) return checkOK(data[0].id);
    if(state.lastCheck) return catalogError("上游未返回任何可见模型。");
    if(state.repeat) return lastCheck();
    return {next:{method:"GET",path:LIST,delayMs:1200},state:{testCatalog:true,repeat:true}};
  }
  if(test && has(seen,expected)) return checkOK(expected);
  if(test && !state.lastCheck)
    return {next:{method:"GET",path:LIST+"/"+expected,delayMs:1200},state:{testCatalog:true,checkDetail:true}};
  // Meta can return different subsets to the same key seconds apart. Use
  // request-local state only. Repeated subsets may still omit accessible IDs.
  // Authentication, malformed data and rate limits always fail closed.
  if(!test) {
    const prev=Array.isArray(state.ids)?state.ids:[];
    const match=prev.length===data.length && data.length>0 && prev.every(name=>has(seen,name));
    const wait=data.length?350:450;
    for(const name of prev) if(!has(seen,name)) {
      data.push({object:"model",id:name});
      seen[name]=true;
    }
    const count=state.reads||0;
    if(TARGETS.every(name=>has(seen,name))) return {body:{object:"list",data:data}};
    const ids=data.map(row=>row.id);
    if(ids.length<=128 && JSON.stringify(ids).length<=6000) {
      if(match || count>=2) {
        // A future, unrelated catalog stays dynamic. Do not spend a series of
        // detail requests if none of these model families appeared at all.
        if(!ids.length || TARGETS.some(name=>has(seen,name)))
          return recoverCatalog({ids:ids,until:state.until},[]);
      } else {
        return {next:{method:"GET",path:LIST,delayMs:count===0?wait:1000},
          state:{reads:count+1,ids:ids}};
      }
    }
  }
  if(data.length && !test) return {body:{object:"list",data:data}};
  if(data.length) return catalogError("上游目录未列出 "+expected+"，请核对上游权限。",404);
  return catalogError("Meta 未确认任何可见模型，请稍后重试或核对团队权限。");
}
function auth(ctx) {return {Authorization:"Bearer " + ctx.apiKey};}
function kindOf(mime) {
  for (const t of ["image","audio","video"]) if (TYPES[t].includes(mime)) return t;
  throw new Error("Unsupported media MIME type");
}
function fileCheck(f, upload) {
  const type = kindOf(f.mimeType);
  check(f.ref && Number.isInteger(f.size) && f.size > 0 && f.size <= (upload && type === "video" ? 201326592 : LIMIT[type]), "Invalid media size");
  return type;
}
function urlCheck(s, type) {
  check(typeof s === "string","Use HTTPS, HTTP or a base64 data URL");
  if (/^https?:\/\//i.test(s)) {
    // These are inert references for Meta to fetch. Never use the media
    // origin as an API host or forward channel credentials to it.
    const match = /^https?:\/\/([a-zA-Z0-9.-]+)(?::(\d+))?\/[^\s\\#]+$/i.exec(s);
    check(s.length <= 16384 && !/[\x00-\x1f\x7f]/.test(s) && match &&
      (!match[2] || match[2]===(/^https:/i.test(s)?"443":"80")) && match[1].length<=253 &&
      match[1].split(".").every(label=>label.length<=63 && !label.endsWith("-")) && /^([a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}$/i.test(match[1]) &&
      !/\.(local|internal|localhost|home|lan)$/i.test(match[1]), "Use a public HTTPS or HTTP media URL with the default port");
    return 0;
  }
  const comma = s.indexOf(",");
  check(comma > 0 && comma < 64 && s.startsWith("data:") && s.slice(comma-7,comma) === ";base64" &&
    TYPES[type].includes(s.slice(5,comma-7)), "Unsupported data URL");
  const n = s.length-comma-1;
  const bytes = n/4*3 - (s.endsWith("==") ? 2 : s.endsWith("=") ? 1 : 0);
  check(n >= 4 && n%4 === 0 && bytes <= LIMIT[type], "Invalid media size");
  const payload=s.slice(comma+1);
  check(!/[^A-Za-z0-9+/=]/.test(payload) && (payload.indexOf("=") < 0 || payload.indexOf("=") === n-(s.endsWith("==")?2:1)), "Invalid base64 media");
  return bytes;
}

// Read bounded ISO BMFF box headers directly in padded base64. The sample table
// supplies the number of frames, independently of user-provided second counts.
function inspectClip(s, bytes, expected) {
  const chars="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  const offset=s.indexOf(",")+1;
  function byte(i) {
    check(i>=0 && i<bytes,"Truncated video");
    const j=offset+Math.floor(i/3)*4+i%3, shift=4-2*(i%3);
    return ((chars.indexOf(s.charAt(j))*64 + chars.indexOf(s.charAt(j+1))) >> shift) & 255;
  }
  function num(i) {return ((byte(i)*256+byte(i+1))*256+byte(i+2))*256+byte(i+3);}
  function name(i) {return String.fromCharCode(byte(i),byte(i+1),byte(i+2),byte(i+3));}
  let budget=512;
  function boxes(a,b) {
    const out=[];
    for (let p=a;p<b;) {
      check(--budget>0 && p+8<=b,"Invalid video box");
      let n=num(p), head=8;
      if (n===1) {check(p+16<=b && num(p+8)===0,"Video box too large"); n=num(p+12); head=16;}
      else if (n===0) n=b-p;
      check(n>=head && p+n<=b,"Invalid video box length");
      out.push({name:name(p+4),start:p+head,end:p+n});
      p+=n;
    }
    return out;
  }
  function child(list,kind,min) {
    const found=list.filter(x=>x.name===kind);
    check(found.length===1 && found[0].end-found[0].start>=(min||0),"Missing or duplicate "+kind+" in clip");
    return found[0];
  }
  function parts(list,kind) {
    const c=child(list,kind,8);
    return boxes(c.start,c.end);
  }
  const top=boxes(0,bytes);
  check(!top.some(x=>x.name==="moof"),"Remux fragmented input as MP4 first");
  const tracks=parts(top,"moov").filter(x=>x.name==="trak");
  let frames=0;
  for (const track of tracks) {
    const members=boxes(track.start,track.end), mdia=parts(members,"mdia");
    if (name(child(mdia,"hdlr",12).start+8)!=="vide") continue;
    check(!frames,"Use a single video track");
    const tk=child(members,"tkhd",84);
    const size=(num(tk.end-8)>>>16)+"x"+(num(tk.end-4)>>>16);
    check(SIZE.includes(size) && (!expected || expected===size), "Clip size does not match the requested video");
    const md=child(mdia,"mdhd",20);
    const scale=num(md.start+(byte(md.start)===1 ? 20 : 12));
    const table=parts(parts(mdia,"minf"),"stbl");
    const st=child(table,"stts",16);
    const entries=num(st.start+4);
    check(scale>0 && entries>0 && entries<=720 && st.start+8+entries*8===st.end,"Invalid video timing");
    for (let p=st.start+8;p<st.end;p+=8) {
      check(num(p+4)*24===scale,"Input must run at 24 fps");
      frames+=num(p);
    }
    check(frames>=96 && frames<=720 && num(child(table,"stsz",12).start+8)===frames,"Clip must contain 96 to 720 frames");
  }
  check(frames,"No video track");
  return frames/24;
}

function addFile(req,f) {
  const t=fileCheck(f,false);
  const field=f.field.replace(/\[\]$/,"");
  const key=field==="input_reference" || field==="reference_image" ? "reference_images" :
    field==="reference_video" ? "reference_videos" : field==="reference_audio" ? "reference_audios" : field;
  check(key==="reference_"+t+"s" || (key==="previous_video" && t==="video"),"Unexpected file field or type");
  const item={};
  item[t+"_url"]={__fileRef:f.ref,encoding:"dataUrl",mimeType:f.mimeType,maxBytes:LIMIT[t]};
  if (key==="previous_video") once(req,key,item);
  else {
    if (req[key]===undefined) req[key]=[];
    check(Array.isArray(req[key]),"Reference array expected");
    req[key].push(item);
  }
}
function parseJSON(s) {
  try { return JSON.parse(s); } catch(e) { throw new Error("Invalid JSON in form field"); }
}
// Both SDKs encode nested form fields using bracket notation.
function unflatten(fields) {
  const out={}, repeated={};
  for(const k of Object.keys(fields)) {
    const vals=fields[k];
    const obj=/^(input_reference|previous_video)\[(file_id|video_id|image_url|video_url)\]$/.exec(k);
    const list=/^(reference_images|reference_videos|reference_audios)\[(\d{0,2})\]\[(file_id|video_id|image_url|video_url|audio_url)\]$/.exec(k);
    if(obj) {
      check(vals.length===1,"Duplicate reference");
      const item={}; item[obj[2]]=vals[0];
      once(out,obj[1],[JSON.stringify(item)]);
    } else if(list) {
      const name=list[1];
      if(!repeated[name]) repeated[name]=[];
      const items=repeated[name];
      for(const v of vals){
        const pos=list[2]==="" ? items.length : Number(list[2]);
        check(pos<20 && !items[pos],"Duplicate reference index");
        const item={}; item[list[3]]=v;
        items[pos]=item;
      }
    } else {
      check(INPUTS.includes(k) || k==="metadata","Unsupported form field");
      once(out,k,vals);
    }
  }
  for (const k of Object.keys(repeated)) once(out,k,[JSON.stringify(repeated[k])]);
  return out;
}
function clientBody(b) {
  const req={};
  check(b && (b.kind==="json" || b.kind==="multipart"),"JSON or multipart body required");
  const src=b.kind==="json" ? b.value : unflatten(b.fields||{});
  requireFields(src,INPUTS.concat(["metadata"]));
  for (const k of Object.keys(src)) {
    let v=src[k];
    if (b.kind==="multipart") {
      check(v.length===1,"Duplicate form field");
      v=v[0];
      if (k==="metadata" || k==="previous_video" || k.startsWith("reference_") ||
        (k==="input_reference" && (v.startsWith("{") || v.startsWith("[")))) v=parseJSON(v);
    }
    if (k==="metadata") {
      requireFields(v,INPUTS.filter(n=>n!=="prompt" && n!=="model"));
      for (const n of Object.keys(v)) once(req,n,v[n]);
    } else once(req,k,v);
  }
  if (req.input_reference!==undefined) {
    check(!req.reference_images,"Use input_reference or reference_images");
    const refs=Array.isArray(req.input_reference)?req.input_reference:[req.input_reference];
    req.reference_images=refs.map(x=>{
      if (typeof x==="string") return {image_url:x};
      if (object(x) && Object.keys(x).length===1 && typeof x.url==="string") return {image_url:x.url};
      return x;
    });
    delete req.input_reference;
  }
  if (Array.isArray(req.reference_images)) req.reference_images=req.reference_images.map(x=>typeof x==="string"?{image_url:x}:x);
  // No file placeholders from clients, even inside multipart text fields.
  for (const t of ["image","video","audio"]) {
    const items=req["reference_"+t+"s"];
    if (Array.isArray(items)) for(const r of items) check(!object(r) || !object(r[t+"_url"]),"Client file placeholder rejected");
  }
  check(!object(req.previous_video) || !object(req.previous_video.video_url),"Client file placeholder rejected");
  for (const file of b.files||[]) addFile(req,file);
  return req;
}

// Revalidate after host overrides and at the generic /v1/tasks entry point.
function prepare(req,ctx) {
  requireFields(req,INPUTS);
  check(req.input_reference===undefined,"Use reference_images on the task endpoint");
  const upstream=ctx ? modelName(ctx) : MODEL;
  check(req.model===undefined || req.model===MODEL || req.model===upstream,"Expected muse-video-2.0");
  check(typeof req.prompt==="string" && req.prompt.trim() && req.prompt.length<=64000 && Array.from(req.prompt).length<=32000,"Invalid prompt");
  check(req.duration===undefined || req.seconds===undefined,"Use either seconds or duration");
  check(req.resolution===undefined || req.resolution==="720p","Only 720p is supported");
  const index=SIZE.indexOf(req.size);
  check(req.size===undefined || index>=0,"Unsupported 720p size");
  const ratio=req.ratio===undefined ? RATIO[Math.max(0,index)] : req.ratio;
  check(RATIO.includes(ratio) && (index<0 || RATIO[index]===ratio),"Invalid or conflicting ratio");
  const seconds=duration(req.seconds!==undefined ? req.seconds : req.duration===undefined ? 10 : req.duration);
  const body={model:upstream,prompt:req.prompt,duration:seconds,resolution:"720p",ratio:ratio};
  if(req.moderation!==undefined) {
    check(["auto","low"].includes(req.moderation),"Invalid moderation");
    body.moderation=req.moderation;
  }
  if(req.safety_identifier!==undefined) {
    check(typeof req.safety_identifier==="string" && /^[a-zA-Z0-9_-]{1,64}$/.test(req.safety_identifier),"Use an opaque safety_identifier");
    body.safety_identifier=req.safety_identifier;
  }
  let total=0, opaque=0, externalVideos=0, audioBytes=0;
  const ids=[], used=[];
  function reference(r,type,continuation) {
    const key=type+"_url", expected=continuation?SIZE[RATIO.indexOf(ratio)]:"";
    requireFields(r,type==="video" ? [key,"file_id","video_id"] : [key,"file_id"]);
    check(Object.keys(r).length===1,"Exactly one reference source required");
    const field=Object.keys(r)[0], v=r[field], out={};
    if (field===key) {
      let bytes;
      if (object(v)) {
        requireFields(v,["__fileRef","encoding","mimeType","maxBytes"]);
        check(v.__fileRef && v.encoding==="dataUrl" && v.maxBytes===LIMIT[type] && TYPES[type].includes(v.mimeType),"Invalid file reference");
        if (ctx) {
          const f=(ctx.files||[]).find(x=>x.ref===v.__fileRef);
          check(f && fileCheck(f,false)===type && f.mimeType===v.mimeType && !used.includes(f.ref),"Unknown or reused form file");
          used.push(f.ref);
          if (type==="audio") audioBytes+=f.size;
        }
        if (type==="video") opaque++;
      } else {
        bytes=urlCheck(v,type);
        if(type==="audio") audioBytes+=bytes;
        if(type==="video") {
          if(bytes) total+=inspectClip(v,bytes,expected);
          else externalVideos++;
        }
      }
      out[key]=v;
    } else {
      const gatewayID=id(v);
      if(!ids.includes(gatewayID)) ids.push(gatewayID);
      check(ids.length<=16,"At most 16 distinct gateway IDs per request");
      if(field==="file_id" && type==="video") opaque++;
      if(ctx) {
        const task=(ctx.originTasks||[]).find(x=>x.taskId===gatewayID);
        check(task && task.status==="SUCCESS" && task.data,"Reference must be a completed task of this account");
        if (field==="file_id") {
          check(task.action===UPLOAD && task.data.media===type,"File type mismatch");
          if(type==="audio") audioBytes+=Number(task.data.bytes||0);
        } else {
          check(task.action!==UPLOAD,"Expected a completed video");
          total+=duration(cleanFields(task.data).seconds);
          check(!expected || expected===task.data.size,"Continuation size mismatch");
        }
        out[field]=id(task.upstreamTaskId);
      } else out[field]=gatewayID;
    }
    return out;
  }
  const counts={Image:0,Audio:0,Video:0};
  for (const t of ["image","audio","video"]) {
    const k="reference_"+t+"s";
    if (req[k]===undefined) continue;
    check(Array.isArray(req[k]) && req[k].length>=1 && req[k].length<=(t==="image"?20:5),"Invalid "+t+" reference count");
    body[k]=req[k].map(r=>reference(r,t,false));
    counts[t[0].toUpperCase()+t.slice(1)]=req[k].length;
  }
  if (req.previous_video!==undefined) {body.previous_video=reference(req.previous_video,"video",true);counts.Video++;}
  const tags=/@(Image|Audio|Video)([0-9]+)/g;
  let m;
  while ((m=tags.exec(req.prompt))!==null) check(Number(m[2])>=1 && Number(m[2])<=counts[m[1]],"Prompt references missing media");
  check(audioBytes<=LIMIT.audio,"Audio exceeds 128 MiB");
  if(ctx) check(used.length===(ctx.files||[]).length,"Unreferenced multipart file");
  if (externalVideos) {
    check(opaque===0,"Do not combine external video with unmeasured uploads");
    check(total+4*externalVideos<=30.0000001,"Input clips exceed 30 seconds");
    // Old declarations must never reduce the total or reach Meta.
    total=EXTERNAL_RESERVE;
  } else if (opaque) {
    check(!ctx || (ctx.config && ctx.config.trusted_durations===true),"Use HTTPS or HTTP, MP4 data URLs or completed gateway video IDs on this channel");
    const declared=typeof req.input_video_seconds==="string" && /^\d{1,2}(\.\d{1,6})?$/.test(req.input_video_seconds)?Number(req.input_video_seconds):req.input_video_seconds;
    check(typeof declared==="number" && declared>=opaque*4 && declared<=30,"Declare seconds of uploaded videos as input_video_seconds");
    total+=declared;
    if (!ctx) body.input_video_seconds=declared;
  } else check(req.input_video_seconds===undefined,"Input duration is measured automatically");
  check(total<=30.0000001,"Input clips exceed 30 seconds");
  const action=body.previous_video?"video_extension":body.reference_videos?"video_edit":body.reference_images?"image_to_video":body.reference_audios?"audio_to_video":"text_to_video";
  return {body:body,ids:ids,input:total,external:externalVideos>0,action:action};
}

// Only allow known measurements from a completed Meta response. Never accept
// client-supplied usage, a provider price, or a multiplier as a billing fact.
function measurement(value,min,max,whole) {
  if(typeof value==="string" && /^(0|[1-9]\d?)(\.\d{1,9})?$/.test(value)) value=Number(value);
  if(!Number.isFinite(value) || value<min || value>max || (whole && !Number.isInteger(value))) return undefined;
  return value;
}
function measuredUsage(data) {
  const u=data && data.usage;
  if(!object(u)) return {};
  const facts={};
  const output=measurement(u.output_video_seconds,4,30,true);
  const input=measurement(u.input_video_seconds,0,30,false);
  const images=measurement(u.input_images,0,20,true);
  if(output!==undefined) facts.output_video_seconds=output;
  if(input!==undefined) facts.input_video_seconds=input;
  if(images!==undefined) facts.input_images=images;
  return facts;
}
function cleanFields(data) {
  const out={};
  const seconds=measurement(data && data.seconds,4,30,true);
  if(seconds!==undefined) out.seconds=String(seconds);
  else {
    const duration=measuredUsage(data).output_video_seconds;
    if(duration!==undefined) out.seconds=String(duration);
  }
  if (data && SIZE.includes(data.size)) out.size=data.size;
  return out;
}
function failure(d) {
  const c=d && d.error && d.error.code;
  return isBillingError(d && d.error)?"billing_not_configured":SAFE_FAILURES.includes(c)?c:"video_generation_failed";
}

// Use a public gateway task ID only. Neither the upstream URL nor a signed
// artifact grant is suitable for inclusion in ordinary video responses.
function contentPath(task) {return "/v1/videos/"+id(task.task_id)+"/content";}
function videoError(e,code) {
  const message=code==="billing_not_configured"?BILLING_MESSAGE:
    code==="rate_limit_exceeded"?"Too many requests":
    code==="gateway_timeout"?"Gateway timed out":
    has(DETAILS,code) && code!=="content_policy_violation"?DETAILS[code]:
    code==="content_policy_violation"?"Video blocked by content policy":
    code==="invalid_request"?"Invalid video request. Check source links, size, frame rate and duration.":
    code==="user_blocked"?"Video request blocked for this user":"Video generation failed";
  const out={code,message,retryable:code!=="billing_not_configured" && !!(e && e.retryable===true)};
  if(code==="content_policy_violation" && e && Array.isArray(e.block_reasons)) {
    const label=v=>typeof v==="string" && /^[a-z0-9_]{1,80}$/.test(v);
    const clean=e.block_reasons.filter(r=>r && label(r.rule) && label(r.content_type)).slice(0,32)
      .map(r=>({rule:r.rule,content_type:r.content_type}));
    if(clean.length) out.block_reasons=clean;
  }
  return out;
}

// Fixed public messages only. Native hooks also see host-generated errors.
// A 402 is a billing failure, not evidence of a bad URL or a declined card.
const BILLING_MESSAGE="Meta 上游计费校验未通过，请联系站点管理员检查 Meta 团队账单。请勿重复提交。";
const HTTP_ERRORS={
  400:["invalid_request","Invalid request. Check the parameters and inputs."],
  401:["authentication_error","Authentication failed"],
  402:["billing_not_configured",BILLING_MESSAGE],
  403:["permission_denied","Access denied"],
  404:["not_found","Resource not found"],
  405:["method_not_allowed","Method not allowed"],
  408:["request_timeout","Request timed out. Check for an existing task before resubmitting."],
  409:["request_conflict","Request conflict"],
  410:["resource_expired","Resource expired"],
  413:["payload_too_large","Request exceeds the allowed size"],
  415:["unsupported_media_type","Unsupported media type"],
  422:["invalid_request","Request validation failed. Check the parameters and inputs."],
  429:["rate_limit_exceeded","Too many requests"],
  500:["server_error","Upstream service error"],
  502:["bad_gateway","Invalid response from the upstream service"],
  503:["service_unavailable","Service temporarily unavailable"],
  504:["gateway_timeout","Gateway timed out. Check for an existing task before resubmitting."]
};
// The HTTP status always wins. A detail can only refine its own error family.
const DETAILS={
  invalid_value:"Invalid parameter value",
  unsupported_parameter:"Unsupported request parameter",
  unsupported_value:"Unsupported parameter value",
  content_policy_violation:"Request blocked by content policy",
  user_blocked:"Request blocked for this user",
  invalid_api_key:"API key authentication failed",
  model_not_found:"Model not found or unavailable",
  file_not_found:"File not found",
  task_not_found:"Task not found",
  server_shutting_down:"Service shutting down",
  service_overloaded:"Service temporarily overloaded",
  backend_unavailable:"Upstream temporarily unavailable"
};
const REFINEMENTS={
  400:["invalid_value","unsupported_parameter","unsupported_value","content_policy_violation","user_blocked"],
  401:["invalid_api_key"],403:["user_blocked","content_policy_violation"],
  404:["model_not_found","file_not_found","task_not_found"],
  503:["server_shutting_down","service_overloaded","backend_unavailable"]
};
function isBillingError(e) {
  return object(e) && (e.code==="billing_not_configured" || e.type==="billing_error");
}
function publicDetail(raw) {
  if(typeof raw!=="string" || raw.length>65536 || !/^\s*\{/.test(raw)) return "";
  try {
    const d=JSON.parse(raw);
    return object(d.error) && typeof d.error.code==="string" ? d.error.code : d.code;
  } catch(_) {return "";}
}
function publicFailure(status,detail) {
  const allowed=REFINEMENTS[status===422?400:status];
  const pair=allowed && allowed.includes(detail) ? [detail,DETAILS[detail]] :
    HTTP_ERRORS[status] || (status>=500 ? HTTP_ERRORS[500] : ["request_rejected","Request rejected"]);
  const out={code:pair[0],message:pair[1],retryable:[408,429,500,502,503,504].includes(status)};
  if(status===402) out.type="billing_error";
  return out;
}
function relayFailure(status,raw) {
  if(!Number.isInteger(status) || status<400 || status>599) status=502;
  const d=publicFailure(status,publicDetail(raw));
  const type=d.type || (status===401?"authentication_error":status===403?"permission_error":
    status===429?"rate_limit_error":status>=500?"server_error":"invalid_request_error");
  return {error:{status,code:d.code,type,message:d.message}};
}
function embeddedFailure(e) {
  return relayFailure(isBillingError(e)?402:502);
}
function submitError(ctx,e) {
  const status=Number.isInteger(e.httpStatus) && e.httpStatus>=400 && e.httpStatus<=599 ? e.httpStatus : 500;
  const detail=e.upstream && (!e.upstream.status || e.upstream.status===status) && e.upstream.code ||
    publicDetail(e.message) || (status===404 && ctx.method==="GET" && /\/videos\//.test(ctx.path) ? "task_not_found" : e.code);
  const out=publicFailure(status,detail);
  if(out.code==="content_policy_violation" && /\/videos/.test(ctx.path||""))
    out.message="Video blocked by content policy";
  return out;
}

// Task-only hosts cannot register provider relay rules. Scope the two protocols
// separately: a video id, file endpoint or model override must never start an image.
const IMG_FIELDS=["model","prompt","size","n","images","image","response_format","output_format","safety_identifier","stream",
  "user","moderation","reasoning_strength","temperature","tool_enablement"];
const IMAGE_BYTES=20*1024*1024;
function taskImageAction(a) {return a==="image_generation" || a==="image_edit";}
function imageTaskBody(ctx,raw,files,action,ingress) {
  check(imageTasks && taskImageAction(action) && IMAGE_MODELS.includes(ctx.model),"Unexpected image task");
  requireFields(raw,IMG_FIELDS);
  check((!ctx.upstreamModel || ctx.upstreamModel===ctx.model) && (!has(raw,"model") || raw.model===ctx.model),"Image model mismatch");
  const out=Object.assign({},raw,{model:ctx.model});
  check(typeof out.prompt==="string" && out.prompt.trim(),"Image prompt required");
  check(!has(out,"stream") || out.stream===false || out.stream==="false","Image task mode only supports non-streaming requests");
  delete out.stream;
  const n=out.n===undefined ? 1 : out.n;
  check((typeof n==="number" || typeof n==="string") && /^([1-9]|10)$/.test(String(n)),"Use n from 1 to 10");
  out.n=Number(n);
  const second=ctx.model==="muse-image-2.0";
  // Both Meta Images endpoints default to Base64. Keep explicit Image 1 URL requests.
  if(out.response_format===undefined) out.response_format="b64_json";
  check(out.response_format==="b64_json" || (!second && out.response_format==="url"),"Use b64_json for Muse Image 2");
  check(out.size===undefined || (typeof out.size==="string" && /^(auto|[1-9]\d{0,4}x[1-9]\d{0,4})$/.test(out.size)),"Invalid image size");
  if(has(out,"output_format")) {
    out.output_format=imageFormat(out.output_format);
    check(out.output_format,"Invalid output_format");
  }
  check(out.safety_identifier===undefined || (typeof out.safety_identifier==="string" && /^[a-zA-Z0-9_-]{1,64}$/.test(out.safety_identifier)),"Invalid safety_identifier");
  if(second) for(const k of ["temperature","reasoning_strength","moderation","user"])
    check(!has(out,k),"Unsupported Image 2 field: "+k);
  if(out.tool_enablement!==undefined) {
    requireFields(out.tool_enablement,IMAGE_TOOLS);
    for(const k of Object.keys(out.tool_enablement)) {
      check(typeof out.tool_enablement[k]==="boolean","Expected boolean tool choice");
      check(!second || !out.tool_enablement[k],"Unsupported Image 2 field: tool_enablement");
    }
  }
  if(out.temperature!==undefined) check(typeof out.temperature==="number" && out.temperature>=0 && out.temperature<=2,"Invalid temperature");
  const refs=[];
  function input(x) {
    if(typeof x==="string") x={image_url:x};
    requireFields(x,["image_url"]);
    const s=x.image_url;
    if(typeof s==="string") {
      check(urlCheck(s,"image")<=IMAGE_BYTES,"Input image too large");
      return {image_url:s};
    }
    // File markers can only originate from the host's multipart file table.
    check(!ingress && object(s),"Use a public image URL or an uploaded file");
    requireFields(s,["__fileRef","encoding","mimeType","maxBytes"]);
    const f=files.find(v=>v.ref===s.__fileRef);
    check(f && !refs.includes(f.ref) && f.mimeType===s.mimeType && s.encoding==="dataUrl" && s.maxBytes===IMAGE_BYTES,"Invalid image file reference");
    return fileItem(f);
  }
  function fileItem(f) {
    check(/^image(s)?(\[(\d{0,2})\])?$/.test(f.field) && f.ref && !refs.includes(f.ref) &&
      fileCheck(f,false)==="image" && f.size<=IMAGE_BYTES,"Invalid image upload");
    refs.push(f.ref);
    return {image_url:{__fileRef:f.ref,encoding:"dataUrl",mimeType:f.mimeType,maxBytes:IMAGE_BYTES}};
  }
  check(!(has(out,"image") && has(out,"images")),"Use image or images");
  const src=has(out,"images")?out.images:out.image;
  const images=src===undefined?[]:(Array.isArray(src)?src:[src]).map(input);
  if(ingress && files.length) {
    check(!images.length,"Use files or image URLs");
    const order=files.slice();
    if(order.some(f=>/\[\d+\]$/.test(f.field))) {
      const number=f=>Number(f.field.slice(f.field.indexOf("[")+1,-1));
      order.sort((a,b)=>number(a)-number(b));
      check(order.every((f,i)=>f.field==="image["+i+"]"),"Use contiguous image indices starting at zero");
    } else check(order.every(f=>f.field===order[0].field),"Use one repeated file field");
    for(const f of order) images.push(fileItem(f));
  }
  check(refs.length===files.length,"Unreferenced image upload");
  check(action==="image_edit"?images.length>=1 && images.length<=10:src===undefined && images.length===0,
    "Use 1 to 10 inputs for edits only");
  delete out.image;
  if(images.length) out.images=images;
  return out;
}
function imageTaskEntries(body) {
  if(!object(body) || body.error) return [];
  return (Array.isArray(body.data)?body.data:[body.data]).filter(x=>object(x) &&
    ((typeof x.b64_json==="string" && x.b64_json.trim()) ||
     (typeof x.url==="string" && /^https:\/\/[^\s]+$/.test(x.url))));
}
const imageProtocol={
  decodeRequest(ctx) {
    const b=ctx.body;
    check(b && ["json","multipart"].includes(b.kind),"Use JSON or multipart");
    check(ctx.operation==="generate" || ctx.operation==="edit","Unsupported image operation");
    const action=ctx.operation==="edit"?"image_edit":"image_generation";
    const raw=b.kind==="json"?b.value:{};
    if(b.kind==="multipart") {
      const fields=Object.create(null);
      for(const k of Object.keys(b.fields||{})) {
        const values=b.fields[k];
        check(Array.isArray(values) && values.length===1,"Unsupported or repeated image field");
        fields[k]=values[0];
      }
      const tools=ctx.operation==="edit" && editTools(fields);
      if(tools) raw.tool_enablement=tools;
      for(const k of Object.keys(fields)) {
        check(IMG_FIELDS.includes(k),"Unsupported or repeated image field");
        raw[k]=["temperature","tool_enablement","images"].includes(k)?parseJSON(fields[k]):fields[k];
      }
    }
    return {kind:"submit",model:ctx.model,action,requestBody:imageTaskBody(ctx,raw,b.files||[],action,true)};
  },
  render(ctx,task) {
    const d=task.data;
    const rows=imageTaskEntries(d);
    check(task.status==="SUCCESS" && rows.length,"No usable image");
    const reply={created:d.created || task.created_at,data:rows};
    for(const k of ["usage","output_format","background","size","quality","model"]) if(has(d,k)) reply[k]=d[k];
    return reply;
  }
};

export const protocols = {...(imageTasks?{openai_image:imageProtocol}:{}),openai_video:{
  decodeRequest(ctx) {
    check(ctx.model===MODEL,"Expected muse-video-2.0");
    const plan=prepare(clientBody(ctx.body),null);
    return {kind:"submit",model:MODEL,action:plan.action,requestBody:plan.body,originTaskIds:plan.ids};
  },
  render(ctx,task) {
    const out=Object.assign({type:"video"},cleanFields(task.data));
    const d=task.data||{};
    // Never restore a prompt from another task or persist customer prompts just for display.
    if(task.task_id && d.id===task.task_id && d.model===MODEL && typeof d.prompt==="string" && d.prompt.length<=64000)
      out.prompt=d.prompt;
    if(task.status==="SUCCESS") {
      const usage=measuredUsage(task.data);
      if(Object.keys(usage).length) out.usage=usage;
      if(task.task_id && !nonVideo(task.data))
        out.data={url:contentPath(task)};
    }
    if(task.status==="FAILURE") {
      const e=task.data && task.data.error;
      const code=SAFE_FAILURES.includes(task.fail_reason) ? task.fail_reason : failure(task.data);
      out.error=videoError(e,code);
    }
    return out;
  }
}};

function uploadFile(files) {
  check(files && files.length===1 && files[0].field==="file","Send a single file");
  fileCheck(files[0],true);
  return files[0];
}

// Keep registered 2.3.0 instances compatible. Resource identity is handled
// outside the model submission path. No challenge or identity response.
export function ingress() {
  return {action:"continue"};
}

export const native = {
  createVideo(ctx) {
    check(ctx.body && ctx.body.kind==="json" && ctx.body.value && ctx.body.value.model===MODEL,"Expected video JSON");
    return protocols.openai_video.decodeRequest({model:MODEL,body:ctx.body});
  },
  showVideo(ctx,task) {
    check(!nonVideo(task.data),"artifact_not_found");
    const out=protocols.openai_video.render(ctx,task);
    out.id=id(task.task_id);
    out.object="video";
    out.model=MODEL;
    out.status=task.status==="FAILURE"?"failed":task.status==="SUCCESS"?"completed":task.status==="IN_PROGRESS"?"in_progress":"queued";
    out.created_at=task.created_at;
    if(task.status==="SUCCESS" && task.finished_at) out.completed_at=task.finished_at;
    const submitted=ctx.method==="POST" && ctx.body && ctx.body.value;
    if(submitted && typeof submitted.prompt==="string" && submitted.prompt.length<=64000)
      out.prompt=submitted.prompt;
    const artifact=ctx.artifacts && ctx.artifacts.video;
    if(task.status==="SUCCESS" && artifact && typeof artifact.url==="string") {
      // No bearer grant, CDN link or upstream id may be exposed.
      const path=artifact.url.split("?")[0];
      const suffix="/v1/tasks/"+out.id+"/artifacts/video/content";
      const base=path.slice(0,-suffix.length);
      if(path.endsWith(suffix) && /^https:\/\/[a-z0-9.-]+(?::\d+)?(?:\/[a-zA-Z0-9_-]+)*$/i.test(base))
        out.data={url:base+contentPath(task)};
    }
    return out;
  },
  redirectVideo(ctx,task) {
    check(task.status==="SUCCESS" && !nonVideo(task.data),"artifact_not_found");
    return {__status:307,__headers:{Location:contentPath(task)}};
  },
  error(ctx,e) {
    const out=submitError(ctx,e);
    if(!/\/muse\/v1\/videos(?:\/|$)/.test(ctx.path||""))
      return {code:out.code,message:out.message,status_code:e.httpStatus};
    return {error:out};
  },
  probe(ctx) {
    check(ctx.body && ctx.body.kind==="json","JSON body required");
    requireFields(ctx.body.value,["model"]);
    check(ctx.body.value.model===MODEL,"Expected muse-video-2.0");
    return {kind:"submit",model:MODEL,action:PROBE,requestBody:{model:MODEL}};
  },
  checked(ctx,task) {
    check(task.status==="SUCCESS" && task.data && task.data.media==="check","Check failed");
    return {model:MODEL,listed:task.data.listed,object:"model_check"};
  },
  upload(ctx) {
    const b=ctx.body;
    check(b && b.kind==="multipart","Multipart form required");
    requireFields(b.fields||{},["model","purpose"]);
    for(const k of Object.keys(b.fields||{})) check(b.fields[k].length===1 && b.fields[k][0]===(k==="model"?MODEL:"user_data"),"Invalid file parameter");
    uploadFile(b.files);
    return {kind:"submit",model:MODEL,action:UPLOAD,requestBody:{model:MODEL,purpose:"user_data"}};
  },
  fileCreated(ctx,task) {
    check(task.status==="SUCCESS" && task.data && task.data.media,"Upload did not finish");
    return {id:task.task_id,object:"file",purpose:"user_data",media:task.data.media,bytes:task.data.bytes,expires_at:task.data.expires_at};
  }
};

export function buildSubmitRequest(ctx) {
  const root=base(ctx), headers=auth(ctx);
  if(taskImageAction(ctx.action)) {
    const body=imageTaskBody(ctx,ctx.requestBody,ctx.files||[],ctx.action,false);
    headers["Content-Type"]="application/json";
    return {method:"POST",url:BASE+(ctx.action==="image_edit"?EDIT:GENERATE),headers,body};
  }
  modelName(ctx);
  // rc.47 closes the request body unconditionally after a successful GET.
  // An explicit empty reader becomes http.NoBody and still sends zero bytes.
  if (ctx.action===PROBE) return {method:"GET",url:root+"/models",headers:headers,body:""};
  if (ctx.action===UPLOAD) {
    const f=uploadFile(ctx.files);
    const fn=(f.filename||"media").split(/[\\/]/).pop().replace(/[^A-Za-z0-9._-]/g,"_").slice(-96);
    return {method:"POST",url:root+"/files",headers:headers,bodyType:"multipart",parts:[
      {name:"purpose",value:"user_data"},{name:"expires_after[anchor]",value:"created_at"},
      {name:"expires_after[seconds]",value:"86400"},{name:"file",fileRef:f.ref,filename:fn||"media"}
    ]};
  }
  const plan=prepare(ctx.requestBody,ctx);
  headers["Content-Type"]="application/json";
  return {method:"POST",url:root+"/videos",headers:headers,body:plan.body};
}
export function extractUsage(ctx) {
  if(ctx.usagePurpose==="billing_ratios") return {};
  if(taskImageAction(ctx.action)) return {image_count:imageTaskBody(ctx,ctx.requestBody,ctx.files||[],ctx.action,false).n};
  modelName(ctx);
  if(ctx.action===PROBE) return {seconds:0,input_video_seconds:0};
  if(ctx.action===UPLOAD) {
    uploadFile(ctx.files);
    return {seconds:0,input_video_seconds:0};
  }
  const plan=prepare(ctx.requestBody,ctx);
  return {seconds:plan.body.duration,input_video_seconds:plan.input};
}
export function parseSubmitResponse(ctx,resp) {
  const d=resp.body;
  check(object(d),"Missing response");
  if(imageTasks && taskImageAction(ctx.action)) {
    const rows=imageTaskEntries(d);
    const clean={media:"image",data:rows.map(x=>{
      const entry={};
      for(const k of ["b64_json","url","revised_prompt","size","output_format","background","quality"])
        if(typeof x[k]==="string" && (k!=="url" || /^https:\/\/[^\s]+$/.test(x[k]))) entry[k]=x[k];
      return entry;
    })};
    for(const k of ["created","usage","output_format","background","size","quality","model"])
      if(has(d,k)) clean[k]=d[k];
    return {taskId:id(ctx.publicTaskId),taskData:clean,immediate:rows.length?
      {status:"SUCCESS",progress:"100%"}:{status:"FAILURE",reason:"No usable image"}};
  }
  const name=modelName(ctx);
  if(ctx.action===PROBE) {
    check(Array.isArray(d.data),"Invalid model catalog");
    const listed=d.data.some(m=>m && m.id===name);
    return {taskId:"check_"+id(ctx.publicTaskId),taskData:{media:"check",listed:listed},immediate:{status:"SUCCESS"}};
  }
  const resource=id(d.id);
  if(ctx.action===UPLOAD) {
    const f=uploadFile(ctx.files);
    check(d.object==="file" && d.bytes===f.size && Number.isInteger(d.expires_at),"Invalid file response");
    return {taskId:resource,taskData:{media:fileCheck(f,true),bytes:d.bytes,expires_at:d.expires_at},immediate:{status:"SUCCESS"}};
  }
  const plan=prepare(ctx.requestBody,ctx);
  check((!d.model || d.model===name) && (!d.object || d.object==="video"),"Unexpected video response");
  const data=cleanFields(d);
  data.seconds=data.seconds||String(plan.body.duration);
  data.size=data.size||SIZE[RATIO.indexOf(plan.body.ratio)];
  const state={protocol:"meta",root:base(ctx),keyTag:boundKey(ctx,base(ctx),resource),model:name,outputSeconds:plan.body.duration};
  // Keep a ceiling separate from measured input. Pre-2.1 tasks have only inputSeconds.
  if(plan.external) state.httpsReserveSeconds=EXTERNAL_RESERVE;
  else state.inputSeconds=plan.input;
  return {taskId:resource,taskData:data,state};
}
export function extractUsageOnSubmit(ctx,data) {
  if(!imageTasks || !taskImageAction(ctx.action)) return {};
  const n=imageTaskEntries(data).length;
  return n?{image_count:n}:{};
}
export function buildQueryRequest(ctx) {
  check(!taskImageAction(ctx.action),"Synchronous image tasks cannot be polled");
  return {method:"GET",url:base(ctx)+"/videos/"+id(ctx.taskId),headers:auth(ctx)};
}
export function parseTaskResult(ctx,data) {
  const name=modelName(ctx);
  if(!data || !data.id || data.id!==ctx.taskId || (data.model && data.model!==name))
    return {status:"UNKNOWN",reason:"Unmatched video"};
  switch(data.status) {
    case "queued":return {status:"QUEUED"};
    case "in_progress":return {status:"IN_PROGRESS"};
    case "completed":{
      if (ctx.state && ctx.state.httpsReserveSeconds===EXTERNAL_RESERVE) {
        const u=measuredUsage(data);
        const n=ctx.state.usageRechecks||0;
        if(u.input_video_seconds===undefined || u.output_video_seconds===undefined) {
          if(n<USAGE_RECHECKS) return {status:"IN_PROGRESS",state:Object.assign({},ctx.state,{usageRechecks:n+1})};
          return {status:"SUCCESS",state:Object.assign({},ctx.state,{usageReview:"incomplete"})};
        }
      }
      return {status:"SUCCESS"};
    }
    case "failed":return {status:"FAILURE",reason:failure(data)};
    default:return {status:"UNKNOWN",reason:"Unexpected video status"};
  }
}
export function extractUsageOnComplete(ctx,result,data) {
  if(!result || result.status!=="SUCCESS" || ctx.action===UPLOAD || ctx.action===PROBE) return {};
  if(imageTasks && taskImageAction(ctx.action)) return {image_count:imageTaskEntries(data).length};
  const usage=measuredUsage(data);
  if(ctx.state && ctx.state.httpsReserveSeconds===EXTERNAL_RESERVE) {
    if(usage.input_video_seconds===undefined || usage.output_video_seconds===undefined) return {};
    return {seconds:usage.output_video_seconds,input_video_seconds:usage.input_video_seconds};
  }
  // Output and input fall back independently. A reported zero input is valid.
  const output=usage.output_video_seconds!==undefined ? usage.output_video_seconds :
    measurement(data && data.seconds,4,30,true);
  const input=usage.input_video_seconds!==undefined ? usage.input_video_seconds :
    measurement(ctx.state && ctx.state.inputSeconds,0,30.0000001,false);
  // An incomplete pair cannot safely replace the reservation. The host owns
  // the price, the frozen group ratio, balance adjustments and refunds.
  if(output===undefined || input===undefined) return {};
  return {seconds:output,input_video_seconds:input};
}
function nonVideo(data) {return data && ["check","image","audio","video"].includes(data.media);}
export function listArtifacts(task) {
  return task.status==="SUCCESS" && !nonVideo(task.data) ?
    [{key:"video",type:"video",mimeType:"video/mp4"}] : [];
}
export function buildContentRequest(ctx) {
  if(ctx.artifactKey!=="video" || nonVideo(ctx.data)) throw new Error("artifact_not_found");
  const method=ctx.clientRequest && ctx.clientRequest.method==="HEAD"?"HEAD":"GET";
  return {method:method,
    url:base(ctx)+"/videos/"+id(ctx.upstreamTaskId)+"/content",headers:auth(ctx)};
}
