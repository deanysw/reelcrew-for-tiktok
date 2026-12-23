"""Portable, minimum-field historical handover. No modifications to source or SMB."""
import argparse, hashlib, json, os, sqlite3, sys, math, re
from contextlib import closing
from pathlib import Path
def profile():
    """资料夹里的 config.json。没有就用空的，不影响出片。"""
    here=[Path(os.environ['CREW_PROFILE']).expanduser()] if os.environ.get('CREW_PROFILE') else [d/'profile' for d in Path(__file__).resolve().parents]
    for d in here:
        if (d/'config.json').is_file():return json.loads((d/'config.json').read_text(encoding='utf8'))
    return {}
def require(cond,why):
    if not cond:raise ValueError(why)
def load(db):
    require(db.is_file(),'找不到历史库')
    with closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as c:
        c.execute('pragma trusted_schema=off');c.execute('pragma query_only=on')
        c.execute('begin')
        require(c.execute('pragma quick_check').fetchone()==('ok',),'库损坏')
        rows=c.execute("select content_sha256,source_start,source_end,status from uses order by 1,2,3,4").fetchall()
    active=[]
    for h,s,e,k in rows:
        if k=='released':continue
        require(k in ('reserved','committed') and isinstance(h,str) and re.fullmatch('[a-f0-9]{64}',h) and all(type(x) in (float,int) and math.isfinite(x) for x in (s,e)) and 0<=s<e,'历史区间或状态异常')
        active.append((h,s,e,k))
    require(active,'不接受空账本')
    return active
def snapshot(db,dest):
    data=load(db)
    require(dest.suffix=='.sqlite3' and not dest.exists(),'仅写入新的 .sqlite3 文件')
    with dest.open('xb'):pass
    try:
        with closing(sqlite3.connect(dest)) as c:
            c.execute('create table uses(content_sha256 text,source_start real,source_end real,status text)')
            c.executemany('insert into uses values(?,?,?,?)',data);c.commit()
        require(data==load(dest),'回读失败')
    except BaseException:
        dest.unlink(missing_ok=True);raise
    return dict(rows=len(data),sha256=hashlib.sha256(dest.read_bytes()).hexdigest())
def check(lib,ids,rows,cap):
    require(ids and cap in (3,6),'需给出候选镜头和适用上限')
    lib=lib.resolve()
    def meta(f):return json.loads((lib/'.clipmind'/f).read_text(encoding='utf8'))
    idx=meta('index.json'); new=meta('ledger.json')['uses']
    require(isinstance(new,list),'共享账本结构异常')
    cache={};report=[]; prior=[]
    def resolve(sid):
        x=idx['shots'][sid];rel=x['source'];p=(lib/rel).resolve()
        roots=[lib]+[lib.parent/n for n in profile().get('library_extra_roots',[])]
        require(any(r in p.parents for r in roots) and p.is_file(),'原片路径不在已批准的素材范围或原片缺失，待确认产品须人工核对')
        if p not in cache:
            st=p.stat();require(st.st_size==idx['sources'][rel]['size'] and st.st_size>0,'原片大小异常')
            sig=hashlib.sha256()
            with p.open('rb') as f:
                for b in iter(lambda:f.read(1048576),b''):sig.update(b)
            require(st.st_mtime_ns==p.stat().st_mtime_ns,'原片在核对中发生变化')
            cache[p]=sig.hexdigest()
        s,e=x['start'],x['end']
        require(0<=s<e and math.isfinite(e),'镜头区间异常')
        h=cache[p]
        for stored in [idx['sources'][rel].get('sha256'),x.get('source_sha256')]:
            if isinstance(stored,str) and len(stored)==64:require(stored.lower()==h,'原片指纹已变化')
        return h,s,e
    # Count shared entries even when aliases have different shot IDs.
    shared=[]
    for u in new:
        require(isinstance(u,dict) and u.get('shot') in idx['shots'],'新增记录无法定位，先核对')
        shared.append(resolve(u['shot']))
    for sid in ids:
        h,s,e=resolve(sid)
        require(not any(h==a and s<c and e>b for a,b,c in prior),'同条内重叠使用')
        prior.append((h,s,e))
        old=[k for a,b,c,k in rows if h==a and s<c and e>b]
        extra=sum(h==a and s<c and e>b for a,b,c in shared)
        report.append(dict(shot=sid,shared=extra,total=len(old)+extra,blocked=len(old)+extra>=cap,committed=old.count('committed'),reserved=old.count('reserved'),
                           historical_limit_reached=len(old)>=cap))
    return {'候选':report,'共享用量行数':len(new),'结论':'按重叠区间合计历史已用、预留及共享新增。blocked 为真必须换镜头。另核未入账任务。'}
def baseline(lib):
    """历史用量文件：CREW_BASELINE 指定的，或 usage_history_dir 里名字排最后且校验通过的一份。没有就返回 None。"""
    base=lib.parent/(profile().get('usage_history_dir') or '')
    chosen=os.environ.get('CREW_BASELINE')
    folders=[Path(chosen)] if chosen else sorted((p.parent for p in base.glob('*/verification.json')),reverse=True)
    for folder in folders:
        try:
            db=folder/'material_usage.sqlite3'
            sig=json.loads((folder/'verification.json').read_text(encoding='utf8'))['file_sha256']
            if hashlib.sha256(db.read_bytes()).hexdigest()==sig:return folder.name,load(db)
        except (OSError,ValueError,KeyError,TypeError,sqlite3.Error):continue
    return None
def advise(lib,ids,cap=3):
    """出片前的用量提醒。返回要告诉用户的话，不拦出片；查不到就说查不到。"""
    lib=Path(lib).resolve();c=profile()
    if not os.environ.get('CREW_BASELINE') and not (c.get('usage_history_dir') and lib.name==Path(c.get('library') or '').name):return []
    found=baseline(lib)
    if not found:return ['没找到可用的历史用量文件，这次只数了素材库自己的记录。老镜头以前用过几次请人工留意。']
    name,rows=found
    idx=json.loads((lib/'.clipmind/index.json').read_text(encoding='utf8'))
    uses=json.loads((lib/'.clipmind/ledger.json').read_text(encoding='utf8')).get('uses',[])
    shots,sources=idx['shots'],idx['sources'];cache={};said=[]
    def digest(rel):
        if rel not in cache:
            h=hashlib.sha256()
            with (lib/rel).open('rb') as f:
                for b in iter(lambda:f.read(1048576),b''):h.update(b)
            cache[rel]=h.hexdigest()
        return cache[rel]
    def size(rel):return (sources.get(rel) or {}).get('size')
    for sid in dict.fromkeys(ids):
        try:
            x=shots[sid];rel,s,e=x['source'],x['start'],x['end'];h=digest(rel)
            old=sum(h==a and s<c and e>b for a,b,c,_ in rows)
            new=0
            for u in uses:
                y=shots.get(u.get('shot'))
                # 只有大小一样的原片才可能是同一个文件，其余不用读
                if y and s<y['end'] and e>y['start'] and (y['source']==rel or size(y['source'])==size(rel) and digest(y['source'])==h):new+=1
        except (OSError,KeyError,TypeError):
            said.append(f'镜头 {sid} 的历史用量没查成，请人工看一眼。');continue
        if old+new>=cap:said.append(f'镜头 {sid} 以前已用或已预留 {old+new} 次（历史 {old}，新增 {new}），到了 {cap} 次上限，建议换一个镜头。')
    if said:said.append(f'历史用量依据：{name}')
    return said
def main():
    a=argparse.ArgumentParser()
    a.add_argument('--history',type=Path,required=True);a.add_argument('--snapshot',type=Path)
    a.add_argument('--library',type=Path);a.add_argument('--shot',action='append')
    a.add_argument('--cap',type=int,choices=[3,6]);a.add_argument('--expected-sha')
    x=a.parse_args()
    if x.snapshot:
        require(sys.stdin.isatty() and input('确认旧流程已停、目标是一个新文件，输入 SNAPSHOT：')=='SNAPSHOT','未确认')
        r=snapshot(x.history,x.snapshot)
    else:
        if x.expected_sha:require(hashlib.sha256(x.history.read_bytes()).hexdigest()==x.expected_sha,'迁移文件校验失败')
        require(x.library and x.shot and x.cap,'需指定素材库、镜头和适用上限')
        r=check(x.library,x.shot,load(x.history),x.cap)
    print(json.dumps(r,ensure_ascii=False,indent=2))
if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except (OSError,ValueError,KeyError,TypeError,sqlite3.Error) as e:
        print('不能放行：',str(e) if type(e) is ValueError else type(e).__name__);sys.exit(2)
