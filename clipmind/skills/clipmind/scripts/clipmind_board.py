"""ClipMind 看板：在浏览器里看镜头库、筛选、按脚本找镜头、挑选。

只读，只在本机打开（127.0.0.1 + 一次性地址），不上传。由 `clipmind.py board` 调用。
"""
import json
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

IDLE_HOURS = 8  # nobody touched the page for this long: the background server stops by itself
MAX_PREVIEW = 15  # seconds
EMPTY = "还没有镜头。先把素材视频放进素材库文件夹，再让 AI 助手拆镜头、打标签，然后重新打开看板。"
VIDEO_EXT = (".mov", ".mp4", ".m4v", ".webm", ".mkv")
cutting = threading.BoundedSemaphore(2)
reading = threading.BoundedSemaphore(6)


class Catalog:
    """What the page shows (`body`) and the only files it may read, picked by shot number, never by path."""

    def __init__(self, lib, extra_roots=(), old_usage=False):
        self.lib, self.shots, self.hidden = Path(lib).resolve(), [], 0
        self.roots = [self.lib] + [(self.lib.parent / x).resolve() for x in extra_roots]
        self.still = lru_cache(maxsize=300)(self._still)
        self.cut = lru_cache(maxsize=36)(self._cut)
        note, rows = self._read()
        self.body = json.dumps({"note": note} if note else {"rows": rows, "old_usage": bool(old_usage)},
                               ensure_ascii=False).encode()

    def _read(self):
        if not self.lib.is_dir():
            return f"打不开素材库文件夹：{self.lib}。先确认素材盘已经连上、文件夹位置没写错，然后重新打开看板。", []
        data = next((d for d in (self.lib / ".clipmind", self.lib / ".reelcrew") if (d / "index.json").exists()), None)
        if not data:
            return f"{EMPTY}（当前文件夹：{self.lib}）", []
        try:
            shots = json.loads((data / "index.json").read_text(encoding="utf-8"))["shots"]
            if not isinstance(shots, dict):
                raise ValueError("shots")
        except (OSError, ValueError, KeyError, TypeError):
            return ("素材库的记录读不了，可能是素材盘断开了，或者记录文件坏了。"
                    "先重新连上素材盘再打开看板，还不行就把这句话发给 AI 助手。"), []
        if not shots:
            return f"{EMPTY}（当前文件夹：{self.lib}）", []
        used = self._used(data)
        rows = []
        for sid, s in shots.items():
            if self._inside(s.get("source")):
                rows.append(self._row(sid, s, used.get(sid, 0)))
                self.shots.append(s)
            else:
                self.hidden += 1
        if not rows:
            return ("素材库里有镜头记录，但原片都不在素材库文件夹里，所以没有显示。"
                    "把这句话发给 AI 助手，让它检查素材库位置。"), []
        return None, rows

    def _used(self, data):
        try:
            uses = json.loads((data / "ledger.json").read_text(encoding="utf-8"))["uses"]
            pairs = {(u.get("plan") or u.get("video"), u["shot"]) for u in uses}  # one video in two sizes counts once
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}
        c = {}
        for _, sid in pairs:
            c[sid] = c.get(sid, 0) + 1
        return c

    def _row(self, sid, s, used):
        t = s.get("tags") or {}

        def val(k):
            v = t.get(k) or ""
            return " · ".join(map(str, v)) if isinstance(v, list) else str(v)

        # ClipMind's own preview is one sheet (3 frames, or 6 for a longer shot); an import may bring separate stills
        length, keys, sheet = s["end"] - s["start"], s.get("keyframes") or [], str(s.get("sheet") or "")
        own_sheet = re.match(r"\.(clipmind|reelcrew)/sheets/", sheet)
        usage, score = t.get("script_usage") or [], t.get("hook_score")
        return {
            "id": sid, "product": val("product") or "未识别", "title": val("shot_title") or "未命名镜头",
            "desc": val("description"), "scene": val("scene"), "type": val("shot_type"),
            "risk": val("risk_status") or ("待核" if t else "待打标"), "sec": round(length, 2), "action": val("action"),
            "points": val("selling_points"), "usage": [str(x) for x in (usage if isinstance(usage, list) else [usage])],
            "hook": score if isinstance(score, (int, float)) else 0, "notes": val("notes"),
            "more": " · ".join(filter(None, map(val, ("objects", "visible_objects", "location", "people", "camera", "camera_angle")))),
            "source": str(s["source"]), "file": os.path.normpath(self.lib / s["source"]),
            "start": round(s["start"], 3), "end": round(s["end"], 3),
            "date": str(s.get("recorded_at") or s.get("created") or "")[:10], "used": used,
            "frames": (3 if length <= 4 else 6) if own_sheet else -max(1, min(len(keys), 9)),
        }

    def _inside(self, rel):
        if not rel or Path(rel).is_absolute():
            return False
        p = Path(os.path.normpath(self.lib / rel))
        return any(r in p.parents for r in self.roots)

    def _file(self, rel, ext):
        if not self._inside(rel):
            return None
        p = (self.lib / rel).resolve()  # a link that leads outside the library is not followed
        return p if p.suffix.lower() in ext and p.is_file() and any(r in p.parents for r in self.roots) else None

    def _still(self, num, part):
        s = self.shots[num]
        keys = s.get("keyframes") or []
        with reading:
            p = self._file(keys[part] if part < len(keys) else s.get("sheet") if part == 0 else None, (".jpg", ".jpeg"))
            if p and 0 < p.stat().st_size < 2_500_000:
                return p.read_bytes()
        raise ValueError("no still")

    def _cut(self, num, kind):
        s = self.shots[num]
        src = self._file(s["source"], VIDEO_EXT)
        start, length = float(s["start"]), min(float(s["end"]) - float(s["start"]), MAX_PREVIEW)
        if not src or not (math.isfinite(start) and start >= 0 and 0 < length <= MAX_PREVIEW):
            raise ValueError("no source")
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe", "-ss", str(start), "-i", str(src),
               "-t", str(length), "-an", "-threads", "2"]
        if kind == "jpg":
            cmd += ["-frames:v", "1", "-vf", "scale=360:-2", "-f", "image2pipe", "-vcodec", "mjpeg"]
        else:
            cmd += ["-vf", "scale=540:960:force_original_aspect_ratio=decrease:force_divisible_by=2", "-vcodec", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-movflags", "frag_keyframe+empty_moov",
                    "-fs", "6000000", "-f", "mp4"]
        with cutting:
            return subprocess.run(cmd + ["pipe:1"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=35, check=True).stdout

    def media(self, name):
        """`3-0.jpg` = first preview picture of shot 3, `3.jpg` = a frame cut now, `3.mp4` = a preview cut now."""
        m = re.fullmatch(r"(\d{1,9})(?:-(\d))?\.(jpg|mp4)", name)
        if not m or int(m.group(1)) >= len(self.shots) or (m.group(2) and m.group(3) != "jpg"):
            raise ValueError(name)
        data = self.still(int(m.group(1)), int(m.group(2))) if m.group(2) else self.cut(int(m.group(1)), m.group(3))
        if not data:
            raise ValueError(name)
        return data, "image/jpeg" if m.group(3) == "jpg" else "video/mp4"


def make_server(catalog):
    """Returns (server, url). The address holds a random part, so other pages and other users can't guess it."""
    prefix = "/" + secrets.token_urlsafe(24) + "/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            if (self.headers.get("Host") != self.server.address or not self.path.startswith(prefix)
                    or self.headers.get("Sec-Fetch-Site") == "cross-site"):
                return self.send_error(403)
            self.server.last = time.monotonic()
            item = urlsplit(self.path).path[len(prefix):]
            try:
                if item == "":
                    raw, kind = PAGE.encode(), "text/html; charset=utf-8"
                elif item == "index":
                    raw, kind = catalog.body, "application/json"
                else:
                    raw, kind = catalog.media(item)
            except (OSError, ValueError, subprocess.SubprocessError):
                return self.send_error(404)
            self.send_response(200)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(raw))), ("Cache-Control", "no-store"),
                         ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff"),
                         ("Content-Security-Policy", "default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                                     "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")):
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(raw)
            except OSError:
                pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    httpd.address = f"127.0.0.1:{httpd.server_port}"
    httpd.last = time.monotonic()
    return httpd, f"http://{httpd.address}{prefix}"


def serve(httpd, idle_hours=IDLE_HOURS):
    def watch():
        while time.monotonic() - httpd.last < idle_hours * 3600:
            time.sleep(30)
        httpd.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


def start_background(lib, extra_roots=()):
    """Run the board in its own process so the command (and the AI that ran it) can return. Returns {url, pid, ...}."""
    kw = {"creationflags": 0x00000008 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), str(lib), *extra_roots],
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **kw)
    line = p.stdout.readline()
    p.stdout.close()
    try:
        return {**json.loads(line), "pid": p.pid}
    except ValueError:
        p.kill()
        raise RuntimeError("看板没能启动") from None


def describe(catalog, url):
    note = json.loads(catalog.body).get("note") if not catalog.shots else None
    return {"url": url, "shots": len(catalog.shots), "hidden": catalog.hidden, "note": note}


def main(argv):
    import clipmind  # noqa: F401  puts the FFmpeg that `clipmind.py setup` downloaded on PATH
    catalog = Catalog(argv[0], argv[1:])
    httpd, url = make_server(catalog)
    print(json.dumps(describe(catalog, url)), flush=True)
    sys.stdout = open(os.devnull, "w")
    serve(httpd)


PAGE = r'''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>ClipMind · 本地素材库</title>
<style>
:root{--ink:#1f2322;--dim:#69716d;--line:#e3e4de;--bg:#f5f5f1;--card:#fff;--hot:#e8743b;--soft:#fdeee4;--ok:#1f7a55;--warn:#a96a00;--bad:#b83a32;--box:9/16}
*{box-sizing:border-box}[hidden]{display:none!important}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.55 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
button,select,input,textarea{font:inherit;color:inherit;border:1px solid var(--line);background:var(--card);border-radius:9px;padding:8px 12px}
button,select{cursor:pointer}button:hover{border-color:var(--hot)}button:disabled{opacity:.45;cursor:default}
:focus-visible{outline:2px solid var(--hot);outline-offset:2px}
header{position:sticky;top:0;z-index:3;background:var(--card);border-bottom:1px solid var(--line);display:flex;align-items:center;gap:20px;padding:12px 24px}
.logo{font-size:20px;font-weight:700;letter-spacing:-.5px;display:flex;align-items:center;gap:9px}.logo i{width:28px;height:28px;border-radius:8px;background:var(--hot);color:#fff;font:14px/28px system-ui;text-align:center}
nav{display:flex;gap:4px}nav button{border:0;background:none;padding:8px 13px;color:var(--dim)}nav .on{background:var(--soft);color:#a8461a;font-weight:600}
#q{flex:1;max-width:520px;margin-left:auto;background:var(--bg)}#local{color:var(--ok);font-size:13px;white-space:nowrap}
#wrap{display:grid;grid-template-columns:232px minmax(0,1fr);max-width:1720px;margin:0 auto}
#side{padding:20px 12px 110px 24px;position:sticky;top:61px;height:calc(100vh - 61px);overflow:auto}
#side h2{font-size:13px;color:var(--dim);font-weight:600;margin:0 0 5px 9px}#side section{margin-bottom:20px}
.opt{display:flex;width:100%;border:0;background:none;padding:5px 9px;border-radius:7px;text-align:left;gap:8px}.opt:hover{background:#ebece6}.opt span:first-child{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.opt span:last-child{color:var(--dim);font-size:12px;font-variant-numeric:tabular-nums;line-height:1.75}
.opt.on{background:var(--soft);color:#a8461a;font-weight:600}.more{border:0;background:none;color:var(--dim);font-size:13px;padding:4px 9px}
main{padding:20px 24px 120px 14px;min-width:0}
#top{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin-bottom:14px}#top h1{font-size:21px;margin:0}#count{color:var(--dim)}#sort{margin-left:auto}
#chips{display:flex;gap:7px;flex-wrap:wrap}#chips button{padding:3px 10px;border-radius:99px;font-size:13px;background:var(--soft);border-color:#f3cdb6}
#script{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px;margin-bottom:18px}#txt{width:100%;min-height:150px;resize:vertical;line-height:1.8}
#lines{display:flex;flex-direction:column;gap:5px;max-height:230px;overflow:auto}#lines button{display:flex;gap:9px;text-align:left}#lines .on{border-color:var(--hot);background:var(--soft)}#lines span{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}#lines em{font-style:normal;font-size:12px;color:var(--dim);line-height:1.8}#lines .got em{color:var(--ok)}
.tip{color:var(--dim);font-size:13px;margin:0}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:14px}
article{background:var(--card);border:1px solid var(--line);border-radius:12px;overflow:hidden;display:flex;flex-direction:column;min-width:0}article:hover{border-color:#cfd1c8;box-shadow:0 4px 16px #1f232214}article.on{border-color:var(--hot);box-shadow:0 0 0 1px var(--hot)}
.pic{display:flex;align-items:center;justify-content:center;position:relative;width:100%;aspect-ratio:var(--box);border:0;border-radius:0;padding:0;background:#1c1f1e;overflow:hidden;color:#fff}
.cell{position:relative;overflow:hidden;max-width:100%;max-height:100%}.cell img{position:absolute;display:block;max-width:none}
.pic>span{position:absolute;background:#111c;border-radius:5px;padding:1px 7px;font-size:12px}.sec{right:8px;bottom:9px}.used{left:8px;top:8px}.none{font-size:13px;color:#aab0ac}
.ticks{position:absolute;left:0;right:0;bottom:0;display:none;gap:2px;padding:0 2px 2px}.pic:hover .ticks{display:flex}.ticks i{flex:1;height:3px;background:#fff6;border-radius:2px}.ticks .on{background:#fff}
.body{padding:10px 12px 12px;display:flex;flex-direction:column;gap:3px;flex:1}.body strong{font-size:14px;line-height:1.4;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}.meta{color:var(--dim);font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.hit{color:#a8461a;font-size:12.5px}
.foot{display:flex;align-items:center;gap:8px;margin-top:auto;padding-top:8px}.foot button{margin-left:auto;padding:3px 11px;font-size:13px;white-space:nowrap}.foot button.on,.go{background:var(--ink);color:#fff;border-color:var(--ink)}
.risk{font-size:12.5px;color:var(--dim);display:flex;align-items:center;gap:5px;min-width:0}.risk:before{content:"";flex:none;width:7px;height:7px;border-radius:50%;background:currentColor}.risk.ok{color:var(--ok)}.risk.warn{color:var(--warn)}.risk.bad{color:var(--bad)}
.group{margin:22px 0 10px;font-size:15px}.group:first-child{margin-top:0}
.empty{max-width:560px;margin:80px auto;text-align:center;font-size:16px;line-height:1.9;overflow-wrap:anywhere;color:var(--dim)}
#end{height:40px}
#dock{position:fixed;z-index:4;left:50%;bottom:18px;transform:translateX(-50%);background:var(--ink);color:#fff;border-radius:14px;padding:9px 10px 9px 18px;display:flex;align-items:center;gap:10px;box-shadow:0 8px 30px #0004;white-space:nowrap}#dock button{background:none;color:#fff;border-color:#fff4}#dock #copy{background:var(--hot);border-color:var(--hot);color:#1f1209;font-weight:600}
dialog{border:0;border-radius:16px;width:min(900px,94vw);max-height:92vh;padding:0;overflow:auto;color:inherit}dialog::backdrop{background:#131815b8}
#view{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,6fr)}#view video{width:100%;height:min(76vh,640px);background:#111;display:block;object-fit:contain}
#info{padding:20px 22px;display:flex;flex-direction:column;gap:12px;min-width:0}#info h3{margin:0;font-size:19px;line-height:1.4;padding-right:64px}#close{position:absolute;right:14px;top:14px;z-index:1}
dl{display:grid;grid-template-columns:72px minmax(0,1fr);gap:7px 10px;margin:0;overflow-wrap:anywhere}dt{color:var(--dim)}dd{margin:0}
.acts{display:flex;gap:8px;margin-top:auto;flex-wrap:wrap}.acts .go{flex:1}
@media(max-width:820px){header{flex-wrap:wrap;gap:10px;padding:10px 14px}#q{order:5;flex-basis:100%;max-width:none}#local{margin-left:auto}#wrap,#script,#view{grid-template-columns:minmax(0,1fr)}#side{position:static;height:auto;max-height:240px;padding:14px;border-bottom:1px solid var(--line)}main{padding:14px 14px 110px}.grid{grid-template-columns:repeat(auto-fill,minmax(150px,1fr))}#view video{height:46vh}}
</style>
<header><div class="logo"><i>▶</i>ClipMind</div><nav><button id="all" class="on">镜头库</button><button id="match">脚本匹配</button><button id="fav">已选镜头</button></nav><input id="q" type="search" placeholder="搜动作、场景、卖点或镜头编号" aria-label="搜索镜头"><span id="local" title="只在这台电脑上打开，不上传，也不改素材">● 本机只读</span></header>
<div id="wrap"><aside id="side" aria-label="筛选"></aside><main>
<div id="top"><h1 id="title">镜头库</h1><span id="count">正在读取素材库…</span><div id="chips"></div><select id="sort" aria-label="排序"><option value="">默认顺序</option><option value="hook">适合开头的在前</option><option value="new">最近的在前</option><option value="less">用得少的在前</option><option value="short">短的在前</option></select></div>
<section id="script" hidden><div><textarea id="txt" aria-label="画面需求" placeholder="每行写一句想要的画面，例如：&#10;书桌上把灯折起来放进包里&#10;办公室 放下杯子"></textarea><p class="tip">英文台词先让 AI 助手改成中文画面描述，再贴进来。</p></div><div><div id="lines"></div></div></section>
<div id="list"></div><div id="end"></div></main></div>
<div id="dock" hidden><span id="stat"></span><button id="clear">清空</button><button id="see">查看</button><button id="copy">复制给 AI 助手</button></div>
<dialog id="box" aria-labelledby="name"><button id="close">关闭</button><div id="view"><video controls muted loop playsinline></video><div id="info"><h3 id="name"></h3><dl id="facts"></dl><p class="tip" id="bad" hidden>预览不可用。先确认素材盘连着、电脑装了 FFmpeg。</p><div class="acts"><button id="pick" class="go"></button><button id="back" aria-label="上一个镜头">←</button><button id="fore" aria-label="下一个镜头">→</button></div></div></div></dialog>
<script>
const $=id=>document.getElementById(id),v=document.querySelector('video'),el=(n,s='',c='')=>{let b=document.createElement(n);b.textContent=s;if(c)b.className=c;return b}
const USE={hook:'开头',pain:'痛点',demo:'演示',proof:'证明',scene:'场景',cta:'行动号召'},STEP=48
const FACET=[['product','产品',r=>[r.product]],['risk','能不能用',r=>[r.risk]],['usage','用在哪',r=>r.usage.map(u=>USE[u]||u)],['scene','场景',r=>r.scene?[r.scene]:[]],['type','景别',r=>r.type?[r.type]:[]]]
let data=[],mode='all',hits=[],shown=0,active=0,line=0,old=false,filter={},open={},shape=''
const sel=new Map(),lines=()=>$('txt').value.split('\n').map(t=>t.trim()).filter(Boolean)
const tone=k=>k==='可直接使用'?'ok':k==='画面不可用'||k==='产品形态存疑'?'bad':/确认|待/.test(k)?'warn':''
const words=s=>s.toLowerCase().split(/[\s，。、；,！!？?：:]+/).filter(Boolean)
// 一句话拆成可比对的小词：中文按相邻两个字，英文数字按整词
const parts=w=>(w.match(/[a-z0-9]+|[^\x00-\x7f]+/g)||[]).flatMap(x=>/^[a-z0-9]/.test(x)||x.length<3?[x]:[...x].slice(1).map((c,i)=>[...x][i]+c))
function rate(r,want){let sum=0,got=[];for(let [w,ps] of want){if(r.key.includes(w)){sum++;got.push(w);continue}let h=ps.filter(p=>r.key.includes(p));if(h.length){sum+=h.length/ps.length*.9;got.push(...h)}}return [sum/want.length,got]}
function toggle(i){if(sel.has(i))sel.delete(i);else sel.set(i,mode==='match'?lines()[line]||'':'');for(let a of document.querySelectorAll('article[data-i="'+i+'"]'))mark(a,i);dock();if(mode==='match')drawLines();if(mode==='fav')draw();if($('box').open)$('pick').textContent=label(i)}
const label=i=>sel.has(i)?'✓ 已选':'选用'
function mark(a,i){a.classList.toggle('on',sel.has(i));let b=a.querySelector('.foot button');b.textContent=label(i);b.classList.toggle('on',sel.has(i))}
function dock(){$('dock').hidden=!sel.size;$('stat').textContent='已选 '+sel.size+' 个镜头';$('fav').textContent='已选镜头'+(sel.size?' '+sel.size:'')}
function pass(r,skip){for(let [k,,get] of FACET)if(k!==skip&&filter[k]&&!get(r).includes(filter[k]))return false;return true}
function side(pool){$('side').replaceChildren();for(let [k,name,get] of FACET){let n=new Map();for(let i of pool)if(pass(data[i],k))for(let x of new Set(get(data[i])))n.set(x,(n.get(x)||0)+1)
if(filter[k]&&!n.has(filter[k]))n.set(filter[k],0);if(!n.size)continue
let all=[...n].sort((a,b)=>b[1]-a[1]),cut=open[k]?200:6,s=el('section');s.append(el('h2',name));let list=all.slice(0,cut);if(filter[k]&&!list.some(x=>x[0]===filter[k]))list.push([filter[k],n.get(filter[k])])
for(let [x,c] of list){let b=el('button','','opt'+(filter[k]===x?' on':''));b.append(el('span',x),el('span',c.toLocaleString()));b.title=x;b.setAttribute('aria-pressed',filter[k]===x);b.onclick=()=>{filter[k]=filter[k]===x?'':x;draw()};s.append(b)}
if(all.length>6){let b=el('button',open[k]?'收起':'还有 '+(all.length-6)+' 个','more');b.onclick=()=>{open[k]=!open[k];side(pool)};s.append(b)}$('side').append(s)}}
function photo(btn,i){let r=data[i],n=Math.abs(r.frames),strip=r.frames>0,cols=strip?3:1,rows=strip?n/3:1,cell=el('div','','cell'),im=new Image(),ticks=el('div','','ticks'),at=0
im.alt='';im.loading='lazy';im.decoding='async'
const place=()=>{im.style.left=-(at%cols)*100+'%';im.style.top=-Math.floor(at/cols)*100+'%';[...ticks.children].forEach((t,j)=>t.classList.toggle('on',j===at))}
im.onload=()=>{let w=im.naturalWidth/cols/(im.naturalHeight/rows);if(!shape){shape=w<.95?'9/16':'16/10';document.documentElement.style.setProperty('--box',shape)}let box=shape==='9/16'?9/16:1.6;cell.style.aspectRatio=w;cell.style[w>box-.01?'width':'height']='100%';cell.style[w>box-.01?'height':'width']='auto'}
im.style.width=cols*100+'%';im.style.height=rows*100+'%'
im.onerror=()=>{if(im.dataset.own){cell.replaceWith(el('div','没有预览图','none'));ticks.remove();return}im.dataset.own=1;cols=rows=n=1;at=0;ticks.replaceChildren();im.style.width=im.style.height='100%';im.style.left=im.style.top=0;im.src=i+'.jpg'}
cell.style.height='100%';cell.style.width='100%';cell.append(im);if(n>1)for(let j=0;j<n;j++)ticks.append(el('i'));place();im.src=i+'-0.jpg';btn.prepend(cell);btn.append(ticks)
btn.onmousemove=e=>{if(n<2)return;let b=btn.getBoundingClientRect(),j=Math.max(0,Math.min(n-1,Math.floor((e.clientX-b.left)/b.width*n)));if(j===at)return;at=j;if(strip)place();else{im.src=i+'-'+j+'.jpg';[...ticks.children].forEach((t,x)=>t.classList.toggle('on',x===j))}}
btn.onmouseleave=()=>{if(!at)return;at=0;if(strip)place();else im.src=i+'-0.jpg'}}
function card(i,got){let r=data[i],a=el('article'),btn=el('button','','pic'),body=el('div','','body'),foot=el('div','','foot'),pick=el('button');a.dataset.i=i
btn.setAttribute('aria-label','预览 '+r.title);btn.append(el('span',r.sec+' 秒','sec'));if(r.used)btn.append(el('span','用过 '+r.used+' 次','used'));photo(btn,i);btn.onclick=()=>show(i);pick.onclick=()=>toggle(i)
let title=el('strong',r.title);title.title=r.title;body.append(title,el('div',[r.product,r.scene||r.type].filter(Boolean).join(' · '),'meta'));if(got&&got.length)body.append(el('div','对上：'+[...new Set(got)].slice(0,5).join('、'),'hit'))
foot.append(el('span',r.risk,'risk '+tone(r.risk)),pick);body.append(foot);a.append(btn,body);mark(a,i);return a}
function more(){if(mode==='fav'||shown>=hits.length)return;let g=$('list').querySelector('.grid');if(!g)return;for(let [i,,got] of hits.slice(shown,shown+STEP))g.append(card(i,got));shown+=STEP}
function drawLines(){let ls=lines();line=Math.min(line,Math.max(0,ls.length-1));$('lines').replaceChildren(...ls.map((t,j)=>{let n=[...sel.values()].filter(x=>x===t).length,b=el('button','',(j===line?'on ':'')+(n?'got':''));b.append(el('span',(j+1)+'. '+t),el('em',n?'已选 '+n:'还没选'));b.onclick=()=>{line=j;draw()};return b}))}
function draw(){let terms=words($('q').value),ls=lines(),want=mode==='match'?words(ls[line]||'').map(w=>[w,parts(w)]):[],pool=[]
for(let i of mode==='fav'?sel.keys():data.keys())if(terms.every(w=>data[i].key.includes(w)))pool.push(i)
hits=[];if(mode!=='match'||want.length)for(let i of pool){if(!pass(data[i]))continue;let [s,g]=want.length?rate(data[i],want):[0,[]];if(!want.length||s>=.12)hits.push([i,s,g])}
if(mode==='match'&&want.length)pool=hits.map(h=>h[0]).concat(pool.filter(i=>!pass(data[i])&&rate(data[i],want)[0]>=.12))
let by={hook:(a,b)=>b.hook-a.hook,new:(a,b)=>b.date.localeCompare(a.date),less:(a,b)=>a.used-b.used,short:(a,b)=>a.sec-b.sec}[$('sort').value]
if(by)hits.sort((a,b)=>by(data[a[0]],data[b[0]]));else if(want.length)hits.sort((a,b)=>b[1]-a[1]||a[0]-b[0])
if(mode==='match')drawLines();side(pool)
$('count').textContent=mode==='match'&&!want.length?'':hits.length===data.length?data.length.toLocaleString()+' 个镜头':hits.length.toLocaleString()+' 个，共 '+data.length.toLocaleString()+' 个镜头'
$('chips').replaceChildren(...FACET.filter(([k])=>filter[k]).map(([k])=>{let b=el('button',filter[k]+' ×');b.onclick=()=>{filter[k]='';draw()};return b}))
shown=0;$('list').replaceChildren()
if(mode==='fav'&&hits.length){let groups=new Map(ls.map(t=>[t,[]]));for(let [i] of hits){let t=sel.get(i);groups.has(t)||groups.set(t,[]);groups.get(t).push(i)}
let narrowed=terms.length||FACET.some(([k])=>filter[k])
for(let [t,g] of groups){if(groups.size>1||t)$('list').append(el('h2',t||'没有对应台词','group'));if(g.length){let d=el('div','','grid');d.append(...g.map(i=>card(i)));$('list').append(d)}else if(!narrowed)$('list').append(el('p','这一句还没选镜头','tip'))}return}
if(!hits.length){$('list').append(el('p',mode==='match'&&!want.length?'在上面每行写一句想要的画面，这里会列出最接近的镜头。':mode==='fav'&&!sel.size?'还没有选镜头。在镜头库或脚本匹配里点「选用」。':'没有找到。换个说法，或者去掉一些筛选。','empty'));return}
$('list').append(el('div','','grid'));more()}
function show(i){let r=data[i];active=i;$('name').textContent=r.title;$('bad').hidden=true;$('facts').replaceChildren()
for(let [k,x] of [['产品',r.product],['状态',r.risk],['画面',r.desc],['动作',r.action],['场景',[r.scene,r.type].filter(Boolean).join(' · ')],['能证明',r.points],['用在哪',r.usage.map(u=>USE[u]||u).join('、')],['开头分',r.hook?r.hook+' / 10':''],['时长',r.sec+' 秒'+(r.sec>15?'，预览只放前 15 秒':'')],['用量',(r.used?'用过 '+r.used+' 次':'这里没有记录')+(old?'（以前的用量出片时会另外提醒）':'')],['其他',r.more],['备注',r.notes],['原片',r.source+'（第 '+r.start+' 到 '+r.end+' 秒）'],['编号',r.id]])if(x)$('facts').append(el('dt',k),k==='状态'?(()=>{let d=el('dd');d.append(el('span',x,'risk '+tone(x)));return d})():el('dd',x))
$('pick').textContent=label(i);let o=order(),at=o.indexOf(i);$('back').disabled=at<1;$('fore').disabled=at<0||at>=o.length-1;if(!$('box').open)$('box').showModal();v.src=i+'.mp4';v.play().catch(()=>{})}
const order=()=>mode==='fav'?[...document.querySelectorAll('article')].map(a=>+a.dataset.i):hits.map(h=>h[0])
function step(d){let o=order(),j=o.indexOf(active)+d;if(o.includes(active)&&o[j]!==undefined)show(o[j])}
v.onerror=()=>{if(v.getAttribute('src'))$('bad').hidden=false}
$('close').onclick=()=>$('box').close();$('box').onclose=()=>{v.pause();v.removeAttribute('src');v.load()};$('box').onclick=e=>{if(e.target===$('box'))$('box').close()};$('pick').onclick=()=>toggle(active);$('back').onclick=()=>step(-1);$('fore').onclick=()=>step(1)
$('box').onkeydown=e=>{if(e.target===v)return;if(e.key==='ArrowLeft')step(-1);if(e.key==='ArrowRight')step(1)}
function go(m){mode=m;for(let k of ['all','match','fav'])$(k).classList.toggle('on',k===m);$('sort').options[0].textContent=m==='match'?'最接近的在前':'默认顺序';$('title').textContent={all:'镜头库',match:'脚本匹配',fav:'已选镜头'}[m];$('script').hidden=m!=='match';$('q').value='';filter={};draw();scrollTo(0,0)}
for(let m of ['all','match','fav'])$(m).onclick=()=>go(m);$('see').onclick=()=>go('fav')
let wait;const later=()=>{clearTimeout(wait);wait=setTimeout(draw,150)};$('q').oninput=later;$('txt').oninput=later;$('sort').onchange=draw
$('clear').onclick=()=>{sel.clear();dock();draw()}
$('copy').onclick=async()=>{let s='这是我在 ClipMind 看板里选好的镜头。直接读原片里的这几秒，不用我另外下载或上传。先只读检查产品对不对、原片能不能打开、有没有重复用，告诉我结果，暂时不要出片或发布。以下是数据：\n'+JSON.stringify([...sel].map(([i,line])=>({shot:data[i].id,line,title:data[i].title,file:data[i].file,start:data[i].start,end:data[i].end})),null,1);try{await navigator.clipboard.writeText(s);$('stat').textContent='已复制，去粘贴给 AI 助手'}catch{prompt('请手动复制',s)}}
new IntersectionObserver(e=>{if(e[0].isIntersecting)more()},{rootMargin:'600px'}).observe($('end'))
function stop(t){$('list').replaceChildren(el('p',t,'empty'));$('list').firstChild.id='empty';$('count').textContent='';$('side').replaceChildren();for(let x of document.querySelectorAll('nav button,#q,#sort'))x.disabled=true}
fetch('index').then(r=>r.json()).then(d=>{if(d.note)return stop(d.note);data=d.rows;old=d.old_usage;for(let r of data)r.key=[r.id,r.product,r.title,r.desc,r.scene,r.type,r.risk,r.action,r.points,r.usage.map(u=>USE[u]||u).join(' '),r.more,r.notes].join(' ').toLowerCase();draw()}).catch(()=>stop('素材库没读出来。确认素材盘连着，关掉这个网页，重新打开看板。'))
</script></html>
'''

if __name__ == "__main__":
    main(sys.argv[1:])
