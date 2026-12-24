"""安装、选工具、体检、试跑的入口。体检和试跑不写记录表、不发布。"""
from pathlib import Path
import os,re,sys,subprocess,shutil,json,tempfile,argparse
root=Path(__file__).resolve().parent
os.chdir(root)
os.umask(0o077)
p=argparse.ArgumentParser()
p.add_argument('--version',action='version',version=(root/'VERSION').read_text().strip())
p.add_argument('mode',nargs='?',default='check',choices=['check','profile','install','choose','setup','connect','media-test','share','today','table','try','first'])
p.add_argument('items',nargs='*',help='choose：工具=选项；connect：要连接的工具')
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
tools=Path(os.environ.get('CREW_HOME') or Path.home()/'.reelcrew-for-tiktok')/'tools';clip=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local'/'share')/'clipmind'/'bin'
os.environ['PATH']=os.pathsep.join([os.environ.get('PATH','')]+[str(x) for x in [*tools.glob('*/bin'),clip] if x.is_dir()])   # start.py setup 装的工具
pub='crew-publish/scripts/publish.py'
folder=Path(os.environ.get('CREW_PROFILE') or root/'profile').expanduser()
def profile():
    f=folder/'config.json'
    if not f.is_file():sys.exit('还没有资料夹。先运行 python3 start.py profile，再填 profile/config.json')
    return json.loads(f.read_text(encoding='utf8'))
def make_profile():
    shutil.copytree(root/'profile.example',folder)
    print(f'已生成资料夹 {folder}。账号、产品、表格编号都填在这里，不会进 Git。')
def crew():
    '''选工具、安装、连接都在 crew_tools.py。没有资料夹时先生成。'''
    if not folder.exists():make_profile()
    sys.path.insert(0,str(root))
    import crew_tools
    return crew_tools
def ask(*cmd):
    """跑一个只读检查，返回（是否满足，它说的话）。"""
    r=subprocess.run([sys.executable,'-I','-B',*cmd],capture_output=True,text=True,encoding='utf8',errors='replace')
    return r.returncode==0,'\n'.join(re.sub(r'^(✓ |✗ |停：)','',x) for x in (r.stdout+r.stderr).splitlines() if x.strip())
def table():return ask(pub,'table')
def check():
    """体检：只看不改。满足的说一声就过，不满足的给建议。"""
    got={}
    def item(name,ok,text,tip=''):
        got[name]=ok;print(('✓ 满足　' if ok else '✗ 还不满足　')+name+('：'+text if '\n' not in text else ''))
        if '\n' in text:print('    '+text.replace('\n','\n    '))
        if not ok and tip:print('    建议：'+tip)
    t=None
    try:c=json.loads((folder/'config.json').read_text(encoding='utf8'))
    except FileNotFoundError:c=None;item('资料夹',False,'还没有','运行 python3 start.py profile 生成；别人给过你 profile 文件夹，就直接放到这里')
    except ValueError as e:c=None;item('资料夹',False,f'config.json 格式有误：{e}','多半少了逗号或引号，让 AI 帮你改')
    if c:t=crew();P=t.P;u=t.using();blank=[k for k,v in t.chosen().items() if not v] if 'tools' in c else []
    miss=[x for x in ('ffmpeg','ffprobe') if not shutil.which(x)]
    item('电脑环境',not miss,'缺 '+'、'.join(miss) if miss else f'Python {sys.version.split()[0]}、FFmpeg 都有','运行 python3 start.py setup 自动装')
    if c:
        if blank:print(f'○ 可以选　还有 {len(blank)} 样工具没选，先用默认的：'+'、'.join(f'{k}={u[k]}' for k in blank)+'。运行 python3 start.py choose 看怎么选')
        demo=[n for n,v in (('账号',[s.get('feishu_account','') for s in c['seats'].values()]),('产品',[p.get('name','') for p in c['products'].values()])) if any(str(x).startswith('示例') for x in v)]
        item('资料夹',not demo,'、'.join(demo)+'还是示例' if demo else '账号和产品都填了','把你的账号和产品一项一项告诉 AI，让它填进 profile/config.json')
        loc=ask(pub,'doctor','--only','素材盘');item('素材存放位置',loc[0],loc[1].split('\n')[0].replace('素材盘：',''),'告诉 AI 素材放在哪个文件夹，运行 python3 start.py choose files=文件夹位置；没有就用 files=default，在用户文件夹里新建一个')
        ok,text=table();item('记录表（'+P.T()+'）',ok,text.replace('\n以上只是检查，什么都没改。','\n'),'没处理好之前，写稿和剪辑照常能用');got['记录表']=got.pop('记录表（'+P.T()+'）')
        if ok and c.get('flow'):item('成片以前的几步怎么填',*ask(str(root/'crew-daily/scripts/flow.py'),'check'),'不要自己改表，先核对资料夹里的 config.json')
        if u['voice']=='elevenlabs':v=t.state('elevenlabs')
        elif u['voice']=='kokoro':v=(t.kokoro_ok(),'Kokoro 装好了，免费' if t.kokoro_ok() else 'Kokoro 还没装')
        else:v=(True,'自己录，或用别的软件配好放进来')
        item('配音',*v,'运行 python3 start.py '+('connect elevenlabs（本人在终端运行）' if u['voice']=='elevenlabs' else 'setup 自动装'))
        if u['publish']=='takeflow':
            tf=ask(pub,'doctor','--only','TakeFlow') if '账号' not in demo else (False,'先填好账号再看');item('TakeFlow 定时发布',tf[0],tf[1].split('\n')[0].replace('TakeFlow：',''),'本人在终端运行 python3 start.py connect takeflow；不想用就运行 python3 start.py choose publish=manual，改成自己手动发')
        else:print('✓ 满足　发布：自己手动发，会给你排好时间和文案')
        if u['transcribe']=='whisper':item('视频转文字',t.whisper_ok(),'Whisper 装好了' if t.whisper_ok() else 'Whisper 还没装','运行 python3 start.py setup 自动装')
    print('\n现在能做：'+('写稿、剪辑' if got['电脑环境'] else '先补电脑环境')+('、配音' if got['电脑环境'] and got.get('配音') else '')+('、登记和排期' if got.get('记录表') and got.get('素材存放位置') and got.get('资料夹') else '')+('、定时发布' if got.get('记录表') and got.get('TakeFlow 定时发布') else ''))
    need=[k for k,v in got.items() if not v]
    print('必需的都满足，不用调整。下一步试跑：python3 start.py try' if not need else '还要处理：'+'、'.join(need)+'。处理完再跑一次 python3 start.py check。')
    print('以上只是检查，什么都没改。');return not need
def media_test():
    if not all(shutil.which(c) for c in ('bash','ffmpeg','ffprobe','python3')):sys.exit('请先准备 bash、python3、FFmpeg 和 FFprobe')
    with tempfile.TemporaryDirectory(prefix='eg-',dir='/tmp') as d:
        tmp=Path(d)
        env=dict(HOME=d,TMPDIR=d,PATH=os.environ['PATH'],LANG='en_US.UTF-8',PYTHONDONTWRITEBYTECODE='1',CLIPMIND_HOME=str(tmp/'clipmind/skills/clipmind/scripts'))
        for name in ['clipmind','reelcrew']:
            shutil.copytree(root/name,tmp/name)
            r=subprocess.run(['bash',name+'/tests/smoke.sh'],cwd=d,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf8',errors='replace')
            if r.returncode:print(r.stdout[-3000:]);sys.exit('✗ 剪辑试跑没通过，上面是原因')
if a.mode=='check':
    sys.exit(0 if check() else 1)
elif a.mode=='try':
    print('试跑 1/2：用合成视频走一遍拆镜、配音、剪辑，用完自动删',flush=True);media_test();print('✓ 剪辑能用')
    if not table()[0]:print('试跑 2/2：记录表还不满足，先跳过。运行 python3 start.py check 看建议');sys.exit(1)
    print('试跑 2/2：读记录表，看今天的任务和排期预览',flush=True);bad=0
    for cmd in (('crew-daily/scripts/daily.py','today'),(pub,'plan')):
        ok,text=ask(*cmd);bad+=not ok;print(text)
    if not bad:import time;crew().P.first_state(tried=time.strftime('%Y-%m-%d %H:%M'))
    print('\n试跑'+('完成' if not bad else '没有全部通过，看上面的提示')+'。没有写记录表，没有发布。'+('' if bad else '\n下一步，走通第一条视频：python3 start.py first'));sys.exit(1 if bad else 0)
elif a.mode=='profile':
    if folder.exists():sys.exit(f'{folder} 已经有了，没有覆盖')
    make_profile()
elif a.mode=='install':
    py('install.py','--test')
    py('install.py','--install')
    if not folder.exists():make_profile()
    print('技能只安装在当前项目。\n\n接下来选工具。一样一样问用户，没有想法就用默认的：',flush=True);crew().choose([])
elif a.mode=='media-test':
    media_test()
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
elif a.mode=='first':
    py(pub,'first')
elif a.mode=='today':
    py('crew-daily/scripts/daily.py','today')
else:
    t=crew()
    try:
        if a.mode=='choose':t.choose(a.items)
        elif a.mode=='setup':sys.exit(0 if t.setup() else 1)
        elif len(a.items)!=1:raise t.P.Stop('写上要连接的工具，例如 python3 start.py connect notion')
        else:t.connect(a.items[0])
    except (t.P.Stop,OSError) as e:sys.exit(f'停：{e}')
    except KeyboardInterrupt:sys.exit('\n停下了，做完的步骤不用重来')
