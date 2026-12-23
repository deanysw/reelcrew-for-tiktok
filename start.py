"""Project-local assistant. No cloud access unless the operator requests Feishu."""
from pathlib import Path
import os,sys,subprocess,shutil,json,tempfile,argparse
root=Path(__file__).resolve().parent
os.chdir(root)
os.umask(0o077)
p=argparse.ArgumentParser()
p.add_argument('mode',nargs='?',default='check',choices=['check','profile','install','media-test','share','feishu','write','today','table'])
p.add_argument('--root',type=Path,help='素材盘挂载位置，默认用资料夹里的 share_prefix')
p.add_argument('--write',action='store_true',help='table：新建缺的列、记下对应关系')
p.add_argument('--map',action='append',default=[],help='table：本工具的列=你的列')
p.add_argument('--map-option',action='append',default=[],help='table：列:选项=你的选项')
a=p.parse_args()
def run(*cmd,**kw):
    code=subprocess.call(list(map(str,cmd)),**kw)
    if code:raise SystemExit(code)
def py(path,*args):run(sys.executable,'-I','-B',path,*args)
if sys.version_info<(3,9):sys.exit('请安装 Python 3.9 或更新版本。')
pub='crew-publish/scripts/publish.py'
folder=Path(os.environ.get('CREW_PROFILE') or root/'profile').expanduser()
def profile():
    f=folder/'config.json'
    if not f.is_file():sys.exit('还没有资料夹。先运行 python3 start.py profile，再填 profile/config.json')
    return json.loads(f.read_text(encoding='utf8'))
if a.mode=='check':
    print('Python',sys.version.split()[0])
    for cmd,why in [('ffmpeg','剪辑'),('ffprobe','媒体校验'),('lark-cli','飞书'),('node','可选的发布连接器')]:
        print(why,cmd,'已找到' if shutil.which(cmd) else '需要时请自行安装')
    print('资料夹','已有' if (folder/'config.json').is_file() else '还没有，运行 python3 start.py profile 生成一份')
    print('仅检查本机，未登录、未检测网络权限。')
elif a.mode=='profile':
    if folder.exists():sys.exit(f'{folder} 已经有了，没有覆盖')
    shutil.copytree(root/'profile.example',folder)
    print(f'已生成 {folder}。填好 config.json 和 products.md 再接着做。这个文件夹不会进 Git。')
elif a.mode=='install':
    py('install.py','--test')
    py('install.py','--install')
    print('技能只安装在当前项目。用 Codex 重新打开本目录，读取 AGENTS.md。')
elif a.mode=='media-test':
    if not all(shutil.which(c) for c in ('bash','ffmpeg','ffprobe','python3')):sys.exit('请先准备 bash、python3、FFmpeg 和 FFprobe')
    with tempfile.TemporaryDirectory(prefix='eg-',dir='/tmp') as d:
        tmp=Path(d)
        env=dict(HOME=d,TMPDIR=d,PATH=os.environ['PATH'],LANG='en_US.UTF-8',PYTHONDONTWRITEBYTECODE='1',CLIPMIND_HOME=str(tmp/'clipmind/skills/clipmind/scripts'))
        for folder in ['clipmind','reelcrew']:
            shutil.copytree(root/folder,tmp/folder)
            run('bash',folder+'/tests/smoke.sh',cwd=d,env=env)
elif a.mode=='share':
    c=profile();base=Path(a.root or c['share_prefix']).expanduser().resolve()
    if not base.is_dir():sys.exit(f'打不开 {base}，检查 NAS 或硬盘有没有连上，或用 --root 指定位置')
    lib=base/c['library']/'.clipmind'
    if not (lib/'index.json').is_file():sys.exit(f'{lib} 里没有素材索引。确认位置没错；真是新库，再用 ReelCrew 建')
    print('镜头',len(json.loads((lib/'index.json').read_text(encoding='utf8'))['shots']))
    led=lib/'ledger.json'
    print('用量记录',len(json.loads(led.read_text(encoding='utf8')).get('uses',[])) if led.is_file() else 0)
    if c.get('usage_history_dir'):
        found=sorted(v.parent.name for v in (base/c['usage_history_dir']).glob('*/verification.json'))
        print('历史用量文件',found[-1] if found else '没找到，出片时会提示')
elif a.mode=='table':
    py(pub,'table',*(['--write'] if a.write else []),*(y for x in a.map for y in ('--map',x)),*(y for x in a.map_option for y in ('--map-option',x)))
elif a.mode=='today':
    py('crew-daily/scripts/daily.py','today')
else:
    if not sys.stdin.isatty():sys.exit('请本人在本机终端执行，不要把授权信息发给 AI')
    if not shutil.which('lark-cli'):sys.exit('请先安装 lark-cli，再按 crew-daily/references/feishu.md 建好应用配置。')
    scopes='base:field:read base:table:read base:record:read'
    if a.mode=='write':
        if input('表格管理员同意你新增和更新记录，才输入 WRITE：')!='WRITE':sys.exit('取消')
        scopes+=' base:record:create base:record:update'
    print('只用本人账号。核对企业、应用与权限，不符就取消。')
    run('lark-cli','--profile',profile()['feishu'].get('lark_profile') or 'reelcrew-for-tiktok','auth','login','--scope',scopes)
    py(pub,'bind')
    print('已绑定。可以运行 python3 start.py today 做只读验证，未测试写入。')
