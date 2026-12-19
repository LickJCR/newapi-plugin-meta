#!/usr/bin/env python3
"""Small private client. It reads a New API token only."""
import argparse, base64, json, os, re, sys, time
from urllib.parse import urlsplit
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

M="muse-video-2.0"
HOST=""
class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args):return None
def api(path, payload=None, output=None):
    req=Request(HOST+path, headers={"Authorization":"Bearer "+TOKEN,"Content-Type":"application/json","User-Agent":"NewAPIMeta/2.1"},
                data=json.dumps(payload).encode() if payload is not None else None)
    try:
        with build_opener(NoRedirect()).open(req,timeout=180) as response:
            if output is None:return json.load(response)
            if not response.headers.get_content_type().startswith("video/"):
                raise SystemExit("响应不是视频，已停止下载")
            with output.open("xb") as f:
                while True:
                    buf=response.read(262144)
                    if not buf:break
                    f.write(buf)
            print("已下载",output,output.stat().st_size,"bytes")
    except HTTPError as e:
        print("网关 HTTP",e.code,file=sys.stderr)
        if e.code in (400,403,404,503):print("请检查渠道启用状态、上游密钥、模型权限、参数和网关额度。",file=sys.stderr)
        raise SystemExit(1)
    except (URLError,TimeoutError) as e:
        raise SystemExit("网络异常。若刚提交，请先查看任务记录，避免重复计费。")
def media(path):
    mime={".png":"image/png",".jpg":"image/jpeg",".jpeg":"image/jpeg",".webp":"image/webp",".gif":"image/gif",
          ".wav":"audio/wav",".mp3":"audio/mpeg",".flac":"audio/flac",".m4a":"audio/mp4",".ogg":"audio/ogg",
          ".mp4":"video/mp4",".mov":"video/quicktime"}.get(path.suffix.lower())
    if not mime or not path.is_file() or not 0<path.stat().st_size<=52428800:raise SystemExit("请检查媒体文件格式和大小")
    return "data:"+mime+";base64,"+base64.b64encode(path.read_bytes()).decode()
def clip(value):
    if re.fullmatch(r"task_[a-zA-Z0-9_-]+",value):return {"video_id":value}
    if value.startswith("https://"):
        link=re.fullmatch(r"https://([a-zA-Z0-9.-]+)(?::443)?/[^\s\\#]+",value)
        host=link.group(1).lower() if link else ""
        if (not host or len(host)>253 or len(value)>16384 or re.search(r"[\x00-\x1f\x7f]",value)
            or not re.fullmatch(r"(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}",host)
            or any(len(part)>63 or part.endswith("-") for part in host.split("."))
            or host.endswith((".local",".internal",".localhost",".home",".lan"))):
            raise SystemExit("视频地址应为公开域名上的 HTTPS 直链，不含凭据或片段")
        return {"video_url":value}
    if "://" in value:raise SystemExit("视频外链仅接受 HTTPS")
    return {"video_url":media(Path(value))}
def run():
    p=argparse.ArgumentParser(description="Muse Video 2 客户端，默认检查 Meta 模型目录")
    p.add_argument("action",choices=["check","create","get"],nargs="?",default="check")
    p.add_argument("--meta",action="store_true",help="通过 /muse/v1/videos 创建或查询，下载仍走原版鉴权入口")
    p.add_argument("--id",help="用 get 继续查询已有任务")
    p.add_argument("--prompt",default="A small wooden sailboat passes a quiet lighthouse at dawn. Soft sound of the waves.")
    p.add_argument("--duration",type=int,default=4,choices=range(4,31))
    p.add_argument("--ratio",choices=["16:9","9:16","4:3","3:4","1:1","21:9"],default="16:9")
    p.add_argument("--image",action="append",type=Path,default=[])
    p.add_argument("--image-url",action="append",default=[],help="可重复传入公开 HTTPS 图片链接")
    p.add_argument("--audio",action="append",type=Path,default=[])
    p.add_argument("--edit",action="append",default=[],help="HTTPS 视频直链、网关任务 ID 或 24 fps MP4 文件")
    p.add_argument("--previous",help="HTTPS 视频直链、网关任务 ID 或 24 fps MP4 文件")
    p.add_argument("--out",type=Path)
    p.add_argument("--safety-id",help="不含个人信息的稳定终端用户标识")
    args=p.parse_args()
    global TOKEN,HOST
    target=os.environ.get("NEW_API_BASE_URL","").rstrip("/")
    parsed=urlsplit(target)
    if parsed.scheme!="https" or not parsed.hostname or parsed.netloc!=parsed.hostname or parsed.path or parsed.query or parsed.fragment:
        raise SystemExit("NEW_API_BASE_URL 需要 HTTPS 站点根地址")
    TOKEN=os.environ.get("NEW_API_TOKEN","")
    HOST=target
    if not TOKEN:raise SystemExit("缺少 New API 网关令牌")
    if args.action=="check":
        res=api("/muse/v1/check",{"model":M})
        print(json.dumps(res,ensure_ascii=False))
        if res.get("listed") is not True:raise SystemExit("上游模型列表未发现 Muse Video 2")
        return
    if args.out and args.out.exists():raise SystemExit("指定文件已存在，请换一个输出路径")
    endpoint="/muse/v1/videos" if args.meta else "/v1/videos"
    if args.action=="create":
        b={"prompt":args.prompt,"model":M,"duration":args.duration,"ratio":args.ratio}
        if args.safety_id:b["safety_identifier"]=args.safety_id
        if any(not url.startswith("https://") for url in args.image_url):raise SystemExit("请填写公开 HTTPS 图片链接")
        if args.image or args.image_url:
            b["reference_images"]=[{"image_url":media(path)} for path in args.image]+[{"image_url":url} for url in args.image_url]
        if args.audio:b["reference_audios"]=[{"audio_url":media(path)} for path in args.audio]
        if args.edit:b["reference_videos"]=[clip(v) for v in args.edit]
        if args.previous:b["previous_video"]=clip(args.previous)
        if len(json.dumps(b))>=96000000:raise SystemExit("提交超过站点大小限制，请分次上传")
        if any(v.startswith("https://") for v in args.edit+[args.previous or ""]):
            print("本次整单预扣输入视频 30 秒，另加输出",args.duration,"秒。最终按官方有效用量结算。",flush=True)
        tid=api(endpoint,b)["id"]
        print("任务已提交",tid,flush=True)
    else:tid=args.id
    if not tid or not re.fullmatch(r"task_[a-zA-Z0-9_-]+",tid):raise SystemExit("需要有效的网关任务 ID")
    path=endpoint+"/"+tid
    last=None
    for _ in range(180):
        item=api(path)
        state=item.get("status")
        if state!=last:print(state,flush=True)
        last=state
        if state=="completed":
            usage=item.get("usage") or {}
            print("官方用量",json.dumps(usage,ensure_ascii=False))
            if "input_video_seconds" not in usage or "output_video_seconds" not in usage:
                print("官方用量不完整，外链任务请核对余额与任务记录。",file=sys.stderr)
            return api("/v1/videos/"+tid+"/content",output=args.out or Path(tid+".mp4"))
        if state=="failed":raise SystemExit(item.get("error",{}).get("code","视频生成失败"))
        time.sleep(5)
    raise SystemExit("本地等待超时，可用 get --id "+tid+" 继续查询")
if __name__=="__main__":run()
