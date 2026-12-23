"""Local Codex installer. Offline by default, no production access."""
import hashlib, os, shutil, subprocess, sys, tempfile
from pathlib import Path
root=Path(__file__).resolve().parent
names=['crew-daily','crew-publish','crew-handover']
sources={n:root/n for n in names}
for d in ('clipmind','reelcrew'):
    for folder in sorted((root/d/'skills').iterdir()):
        if (folder/'SKILL.md').is_file() and folder.name!='ai-shot':
            sources[folder.name]=folder
names=list(sources)
def files(folder):
    if folder.is_symlink():raise SystemExit('不覆盖符号链接')
    out={}
    for p in folder.rglob('*'):
        if p.is_symlink():raise SystemExit('需人工核对符号链接')
        if p.is_file() and '__pycache__' not in p.parts and p.name!='.DS_Store':
            out[p.relative_to(folder)]=hashlib.sha256(p.read_bytes()).hexdigest()
    return out
def install(dst):
    if sys.version_info<(3,9):raise SystemExit('需要 Python 3.9+')
    for n in names:
        if not (sources[n]/'SKILL.md').is_file():raise SystemExit('源目录不完整')
        if (dst/n).is_symlink() or ((dst/n).exists() and files(dst/n)!=files(sources[n])):
            raise SystemExit('已有不同版本，未覆盖：'+str(dst/n))
    dst.mkdir(parents=True,exist_ok=True)
    for n in names:
        if not (dst/n).exists():
            with tempfile.TemporaryDirectory(dir=dst) as d:
                tmp=Path(d)/n
                shutil.copytree(sources[n],tmp,ignore=shutil.ignore_patterns('__pycache__','.DS_Store'))
                if files(tmp)!=files(sources[n]):raise SystemExit('校验失败')
                tmp.rename(dst/n)
        if files(dst/n)!=files(sources[n]):raise SystemExit('回读失败')
        print('OK',dst/n)
def test():
    if os.name=='nt':raise SystemExit('上游模拟 CLI 依赖 Unix。请在 Mac 或 Linux 执行回归；Windows 未验收。')
    with tempfile.TemporaryDirectory() as d:
        dst=Path(d)/'skills'
        install(dst);install(dst)
        env=dict(HOME=d,PATH=os.environ['PATH'],TMPDIR=d,LANG='en_US.UTF-8',CREW_PROFILE=str(root/'profile.example'),PYTHONDONTWRITEBYTECODE='1')
        for f in ('crew-publish/tests/test_publish.py','crew-daily/tests/test_daily.py','crew-handover/tests/test_transfer.py'):
            result=subprocess.run([sys.executable,'-I','-B',str(dst/f)],cwd=d,env=env,capture_output=True,text=True,encoding='utf-8',errors='replace')
            summary=[line for line in result.stderr.splitlines() if line.startswith('Ran ')]
            if result.returncode or not summary or 'OK' not in result.stderr.splitlines():
                raise SystemExit('离线模拟未通过 '+f+'\\n'+result.stderr[-1200:])
            print('离线模拟',f,summary[-1],'OK')
        print('离线回归通过。没有联网。')
if __name__=='__main__':
    os.umask(0o077)
    if sys.argv[1:]==['--install']:install(root/'.agents'/'skills')
    elif not sys.argv[1:] or sys.argv[1:]==['--test']:test()
    else:raise SystemExit('install.py --test 或 install.py --install')
