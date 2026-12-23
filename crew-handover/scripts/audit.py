"""Read-only audit. Does not infer equivalent usage from counts or write back."""
import argparse, collections, hashlib, json, math, os, shutil, sqlite3, sys
from pathlib import Path
from contextlib import closing

def stats(p):
    if not p.is_file():raise ValueError('找不到历史用量库，不能建空库替代')
    with closing(sqlite3.connect(p.resolve().as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.execute('pragma query_only=on')
        db.execute('pragma trusted_schema=off')
        db.execute('begin')
        if db.execute('pragma quick_check').fetchone()!=('ok',):raise ValueError('账本完整性失败')
        counts=collections.Counter(); hashes=set(); digest=hashlib.sha256()
        for row in db.execute('select job_key,item_id,content_sha256,shot_id,source_start,source_end,status from uses order by 1,2,3,4,5,6,7'):
            digest.update(json.dumps(row,separators=(',',':')).encode()+b'\n')
            _,_,sha,_,s,e,status=row
            if status not in ('committed','reserved','released'):raise ValueError('未知用量状态')
            counts[status]+=1
            if status=='released':continue
            if not isinstance(sha,str) or len(sha)!=64 or any(i not in '0123456789abcdef' for i in sha.lower()) or not all(isinstance(v,(float,int)) and math.isfinite(v) for v in (s,e)) or not 0<=s<e:
                counts['invalid']+=1
            else:hashes.add(sha.lower())
        return dict(counts),hashes,digest.hexdigest()

def audit(lib,old=None,copy=None):
    d=lib/'.clipmind'
    index=json.loads((d/'index.json').read_text(encoding='utf8'))
    shots=index['shots'];uses=json.loads((d/'ledger.json').read_text(encoding='utf8'))['uses']
    if not isinstance(shots,dict) or not shots or not isinstance(uses,list):raise ValueError('索引或用量结构异常')
    indexed={str(x.get('source_sha256') or '').lower() for x in shots.values()}
    indexed={h for h in indexed if len(h)==64 and set(h)<=set('0123456789abcdef')}
    result={'索引完整指纹数':len(indexed),'镜头数':len(shots),'共享用量行':len(uses),'正式接管':'未验证','待核':[]}
    result['索引引用分布']=dict(collections.Counter('/'.join(x['source'].split('/')[:3]) if x['source'].startswith('../') else '素材库内' for x in shots.values()))
    if not old:
        result['待核'].append('未提供历史用量账本')
        return result
    counts,hashes,digest=stats(old)
    result.update({'历史状态':counts,'有用量的原片指纹数':len(hashes),'索引未匹配原片指纹数':len(hashes-indexed) if indexed else None,'历史用量摘要':digest})
    if not uses and hashes:result['待核'].append('共享用量为空，历史使用未在此体现')
    if counts.get('reserved'):result['待核'].append('仍有历史预留，逐任务核实')
    if counts.get('invalid') or not hashes:result['待核'].append('缺少有效历史或区间异常')
    if not indexed:result['待核'].append('索引不含完整 SHA，须从原片计算，不能按短码认定缺片')
    elif hashes-indexed:result['待核'].append('索引未覆盖所有历史原片指纹，需核实归档范围')
    if copy:
        if old.samefile(copy):raise ValueError('不能以同一文件作为迁移副本')
        result['两份SQLite用量字段核对']=stats(copy)==(counts,hashes,digest)
    result['待核'].append('需核对 SHA、重叠区间和在途批次。摘要相同也不代表 ReelCrew 已继承历史')
    return result

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--library',type=Path,required=True)
    p.add_argument('--history',type=Path);p.add_argument('--compare',type=Path)
    a=p.parse_args()
    if a.compare and not a.history:p.error('需要 --history')
    try:r=audit(a.library,a.history,a.compare)
    except (ValueError,KeyError,AttributeError,TypeError,OSError,sqlite3.Error) as exc:
        print('检查未完成，不能据此放行。',type(exc).__name__);return 2
    print(json.dumps(r,ensure_ascii=False,indent=2))
    return 3 if r['待核'] else 0
if __name__=='__main__':sys.exit(main())
