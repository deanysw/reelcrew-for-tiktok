"""打开 ClipMind 看板。看板本身在 clipmind/ 里，这里只按资料夹找到素材库。只读，只在本机打开。"""
import argparse,json,os,sys,webbrowser
from pathlib import Path
here=Path(__file__).resolve().parent
sys.path.insert(0,str(here/'clipmind/skills/clipmind/scripts'))
import clipmind  # noqa: F401  让看板找得到自动装好的 FFmpeg
import clipmind_board as board
def profile():
    p=Path(os.environ.get('CREW_PROFILE') or here/'profile').expanduser()/'config.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.is_file() else {}
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--library',type=Path,help='素材库文件夹（里面有 .clipmind）。不写就用资料夹里配置的素材盘和素材库')
    p.add_argument('--root',type=Path,help='素材盘挂载位置和资料夹里写的不一样时用')
    p.add_argument('--no-open',action='store_true')
    a=p.parse_args()
    c=profile();root=a.root or c.get('share_prefix')
    lib=a.library or (Path(root)/c['library'] if root and c.get('library') else None)
    if not lib:sys.exit('不知道素材库在哪。加 --library 素材库文件夹，或先填好 profile/config.json 的 share_prefix 和 library')
    server,url=board.make_server(board.Catalog(lib,c.get('library_extra_roots') or [],bool(c.get('usage_history_dir'))))
    print('在本机浏览器打开，按 Control+C 退出',url,flush=True)
    if not a.no_open:webbrowser.open(url)
    board.serve(server,idle_hours=24*365)
