"""ClipMind local catalog. Read-only, loopback only, no cloud dependencies."""
import argparse,json,os,sys,secrets,subprocess,threading,shutil,math
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit
from functools import lru_cache
gate=threading.BoundedSemaphore(2);pics=threading.BoundedSemaphore(6)
page=Path(__file__).with_name('clipmind.html').read_bytes()
def profile():
    p=Path(os.environ.get('CREW_PROFILE') or Path(__file__).with_name('profile')).expanduser()/'config.json'
    return json.loads(p.read_text(encoding='utf8')) if p.is_file() else {}
EMPTY='还没有镜头。先把素材视频放进素材库文件夹，再让 AI 助手拆镜头、打标签，然后重新打开看板。'
def notice(text):
    def media(num,part,kind):raise ValueError()
    return json.dumps({'note':text},ensure_ascii=False).encode(),media,0
def catalog(lib):
    lib=lib.resolve()
    if not lib.is_dir():return notice('打不开素材库文件夹：'+str(lib)+'。先确认素材盘已经连上、文件夹位置没写错，然后重新打开看板。')
    if not (lib/'.clipmind/index.json').exists():return notice(EMPTY+'（当前文件夹：'+str(lib)+'）')
    try:
        idx=json.loads((lib/'.clipmind/index.json').read_text(encoding='utf8'))
        if not isinstance(idx['shots'],dict):raise ValueError()
    except (OSError,ValueError,KeyError,TypeError):return notice('素材库的记录读不了，可能是素材盘断开了，或者记录文件坏了。先重新连上素材盘再打开看板，还不行就把这句话发给 AI 助手。')
    if not idx['shots']:return notice(EMPTY+'（当前文件夹：'+str(lib)+'）')
    roots=[lib]+[lib.parent/x for x in profile().get('library_extra_roots',[])]
    def allowed(rel):
        if not rel or Path(rel).is_absolute():return False
        path=Path(os.path.normpath(lib/rel))
        return any(r in path.parents for r in roots)
    used={}
    try:
        for plan,sid in {(u.get('plan') or u.get('video'),u['shot']) for u in json.loads((lib/'.clipmind/ledger.json').read_text(encoding='utf8'))['uses']}:used[sid]=used.get(sid,0)+1
    except (OSError,ValueError,KeyError,TypeError,AttributeError):pass
    rows=[];shots=[]
    for sid,s in idx['shots'].items():
        if not allowed(s['source']):continue
        t=s.get('tags') or {}
        def val(k):
            v=t.get(k) or ''
            return ' · '.join(map(str,v)) if isinstance(v,list) else str(v)
        # 画面预览的排法：ClipMind 自己拆的是一张拼图（短镜头 3 格，长镜头 6 格），外面导入的可能是几张单独的关键帧
        length=s['end']-s['start'];keys=s.get('keyframes') or [];sheet=str(s.get('sheet') or '')
        frames=(3 if length<=4 else 6) if sheet.startswith('.clipmind/sheets/') else -max(1,min(len(keys),9))
        usage=t.get('script_usage') or []
        score=t.get('hook_score')
        rows.append(dict(id=sid,product=val('product') or '未识别',title=val('shot_title') or '未命名镜头',desc=val('description'),scene=val('scene'),type=val('shot_type'),
            risk=val('risk_status') or ('待核' if t else '待打标'),sec=round(length,2),action=val('action'),points=val('selling_points'),usage=[str(x) for x in usage] if isinstance(usage,list) else [str(usage)],
            hook=score if isinstance(score,(int,float)) else 0,notes=val('notes'),more=' · '.join(filter(None,map(val,['objects','visible_objects','location','people','camera','camera_angle']))),
            source=str(s['source']),file=os.path.normpath(lib/s['source']),start=round(s['start'],3),end=round(s['end'],3),date=str(s.get('recorded_at') or s.get('created') or '')[:10],used=used.get(sid,0),frames=frames))
        shots.append(s)
    if not rows:return notice('素材库里有镜头记录，但原片都不在素材库文件夹里，所以没有显示。把这句话发给 AI 助手，让它检查素材库位置。')
    def path(rel,ext):
        if not allowed(rel):return
        p=(lib/rel).resolve()
        if p.suffix.lower() in ext and any(r in p.parents and not r.is_symlink() for r in roots) and p.is_file():return p
    @lru_cache(maxsize=300)
    def still(num,part):
        s=shots[num];keys=s.get('keyframes') or []
        rel=keys[part] if part<len(keys) else s.get('sheet') if part==0 else None
        with pics:
            pic=path(rel,('.jpg','.jpeg'))
            if pic and 0<pic.stat().st_size<2500000:return pic.read_bytes()
        raise ValueError()
    @lru_cache(maxsize=36)
    def cut(num,kind):
        s=shots[num]
        with gate:
            src=path(s['source'],('.mov','.mp4','.m4v','.webm','.mkv'))
            if not src:raise ValueError()
            start=float(s['start']);length=min(float(s['end'])-start,15)
            if not (0<=start<1e7 and 0<length<=15):raise ValueError()
            cmd=['ffmpeg','-nostdin','-v','error','-protocol_whitelist','file','-ss',str(start),'-i',str(src),'-t',str(length),'-an','-threads','2']
            if kind=='jpg':cmd+=['-frames:v','1','-vf','scale=360:-2','-f','image2pipe','-vcodec','mjpeg']
            else:cmd+=['-vf','scale=540:960:force_original_aspect_ratio=decrease:force_divisible_by=2','-vcodec','libx264','-preset','ultrafast','-pix_fmt','yuv420p','-movflags','frag_keyframe+empty_moov','-fs','6000000','-f','mp4']
            return subprocess.run(cmd+['pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=35,check=True).stdout
    def media(num,part,kind):
        """part：空 = 从原片现取（mp4 预览或一张图），数字 = 已有的第几张预览图。"""
        return cut(num,kind) if part=='' else still(num,int(part))
    return json.dumps({'rows':rows,'old_usage':bool(profile().get('usage_history_dir'))},ensure_ascii=False).encode(),media,len(rows)
def serve(lib):
    data,media,count=catalog(lib)
    prefix='/'+secrets.token_urlsafe(24)+'/'
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_GET(self):
            if self.headers.get('Host')!=self.server.address or not self.path.startswith(prefix) or self.headers.get('Sec-Fetch-Site')=='cross-site':return self.send_error(403)
            item=urlsplit(self.path).path[len(prefix):]
            try:
                if item=='':raw,kind=page,'text/html; charset=utf-8'
                elif item=='index':raw,kind=data,'application/json'
                else:
                    name,suffix=item.split('.')
                    name,_,part=name.partition('-')
                    if suffix not in ('jpg','mp4') or not name.isdecimal() or int(name)>=count or (part and (suffix!='jpg' or not part.isdecimal())):raise ValueError()
                    raw=media(int(name),part,suffix)
                    if not raw:raise ValueError()
                    kind='image/jpeg' if suffix=='jpg' else 'video/mp4'
            except (OSError,ValueError,subprocess.SubprocessError):return self.send_error(404)
            self.send_response(200)
            for k,v in [('Content-Type',kind),('Content-Length',str(len(raw))),('Cache-Control','no-store'),('Referrer-Policy','no-referrer'),('X-Content-Type-Options','nosniff'),('Content-Security-Policy',"default-src 'self'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")]:self.send_header(k,v)
            self.end_headers()
            try:self.wfile.write(raw)
            except OSError:pass
    httpd=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    httpd.address='127.0.0.1:'+str(httpd.server_port)
    return httpd,'http://'+httpd.address+prefix
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--library',type=Path,help='素材库文件夹（里面有 .clipmind）。不写就用资料夹里配置的素材盘和素材库')
    p.add_argument('--root',type=Path,help='素材盘挂载位置和资料夹里写的不一样时用')
    p.add_argument('--no-open',action='store_true')
    args=p.parse_args()
    c=profile();root=args.root or c.get('share_prefix')
    lib=args.library or (Path(root)/c['library'] if root and c.get('library') else None)
    if not lib:sys.exit('不知道素材库在哪。加 --library 素材库文件夹，或先填好 profile/config.json 的 share_prefix 和 library')
    try:server,url=serve(lib)
    except (ValueError,KeyError,OSError,TypeError):sys.exit('素材索引读不了。先确认素材库文件夹能打开、里面有 .clipmind/index.json。')
    print('在本机 Chrome 打开，按 Control+C 退出',url,flush=True)
    if not args.no_open and sys.platform=='darwin':subprocess.run(['open','-a','Google Chrome',url])
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
