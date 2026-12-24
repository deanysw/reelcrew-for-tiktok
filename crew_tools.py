"""选工具、自动安装、连接账号。由 start.py 调用；只装在用户自己的文件夹里，不要管理员权限。"""
import getpass, hashlib, json, os, platform, re, shutil, subprocess, sys, tarfile, tempfile, urllib.request, zipfile
from pathlib import Path
root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "crew-publish" / "scripts"))
import publish as P

TOOLS = P.HOME / "tools"
VOICE = root / "reelcrew" / "skills" / "voiceover" / "scripts" / "voice.py"
CLIPMIND = root / "clipmind" / "skills" / "clipmind" / "scripts" / "clipmind.py"
WIN = os.name == "nt"
# 每一样：问用户的话，选项（第一个是默认）
CHOICES = {
    "table": ("每条视频做到哪一步，记在哪里？", {
        "local": "本机记录表：不用注册，马上能用，只有这台电脑能看",
        "notion": "Notion：已经在用 Notion，或想在手机上看、和别人一起看",
        "feishu": "飞书多维表格：团队在用飞书，要登录授权"}),
    "voice": ("配音用哪种？", {
        "kokoro": "Kokoro：免费，在自己电脑上生成，英文自然。第一次要下载约 350 MB",
        "elevenlabs": "ElevenLabs：声音更像真人，按字数收费，要注册账号。免费版不能商用",
        "import": "自己录，或用剪映等别的软件配好再放进来"}),
    "publish": ("剪好以后怎么发布？", {
        "manual": "自己手动发：给你排好时间和文案，到点你在 TikTok 上发",
        "takeflow": "TakeFlow：多账号自动定时发，要先有 TakeFlow 账号和坐席"}),
    "transcribe": ("要不要把爆款视频里说的话自动转成文字？", {
        "no": "先不装：把台词复制给 AI 就行，以后随时能装",
        "whisper": "装 Whisper：免费，在自己电脑上运行，要下载 1 GB 左右"}),
}

def ask(*cmd, timeout=600):
    r = subprocess.run([str(x) for x in cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return r.returncode == 0, (r.stdout + r.stderr).strip()
def run(*cmd, **kw):
    if subprocess.call([str(x) for x in cmd], **kw): raise P.Stop("上面这一步没装成。看上面几行的原因；是网络问题就重跑同一条命令，装好的不会重装")
def chosen(): return {k: (P.cfg().get("tools") or {}).get(k) or "" for k in CHOICES}
def using():
    """真正会用的：没选的按默认算；旧资料夹没有 tools 这一段，照旧是飞书和 TakeFlow。"""
    c = chosen(); return {k: P.table_kind() if k == "table" else P.publish_kind() if k == "publish" else c[k] or next(iter(CHOICES[k][1])) for k in CHOICES}


# ---------- 选 ----------
def show_choices():
    c, u = chosen(), using(); left = [k for k in CHOICES if not c[k]]
    for k, (q, opts) in CHOICES.items():
        print(f"\n{q}　" + (f"已选：{c[k]}" if c[k] else f"还没选，先按 {u[k]}"))
        for i, (o, text) in enumerate(opts.items()): print(f"  {k}={o}　{text}{'（默认）' if not i else ''}")
    print("\n选好运行，例如：python3 start.py choose table=notion voice=kokoro\n素材放在指定位置：python3 start.py choose default files=文件夹位置" + ("\n没有想法：python3 start.py choose default，没选的都用默认的，以后随时能换。" if left else ""))
def choose(items):
    if not items: return show_choices()
    new = {k: v for k, v in chosen().items()}; share = None
    for x in items:
        k, eq, v = x.partition("=")
        if x == "default": new.update({a: b or using()[a] for a, b in new.items()}); share = share or "default"
        elif k == "files" and v: share = v
        elif k in CHOICES and v in CHOICES[k][1]: new[k] = v
        else: raise P.Stop(f"看不懂「{x}」。不带内容运行 python3 start.py choose 看有哪些可选")
    before = using()["table"]; P.FT.write_config(P, {"tools": new}); placeholder = "素材盘名字" in str(P.cfg()["share_prefix"])
    if share and (share != "default" or placeholder):
        d = Path.home() / "短视频素材" if share == "default" else Path(share).expanduser()
        if share == "default": (d / P.cfg()["library"]).mkdir(parents=True, exist_ok=True)
        if not d.is_dir() and Path.home() in d.parents and d.parent.is_dir(): d.mkdir(); print(f"✓ 新建了文件夹：{d}")   # 只在用户自己的文件夹里建；硬盘和 NAS 没连上时不能乱建
        if not d.is_dir(): raise P.Stop(f"没有这个文件夹：{d}。在外接硬盘或 NAS 上就先连上；在这台电脑上就先建好上一层文件夹，或者换一个位置")
        P.FT.write_config(P, {"share_prefix": d.as_posix()}); print(f"✓ 素材和成片放在：{d}")
    for k, v in using().items(): print(f"✓ {k}：{CHOICES[k][1][v]}")
    if before != using()["table"] and before == "local" and P.tables.Local(P).file.exists(): print("注意：本机记录表里已有的记录不会自动搬过去，文件还留着")
    print("\n下一步，自动安装：python3 start.py setup")


# ---------- 自动安装 ----------
def download(url, dst, sha=None):
    print("  下载", url, flush=True); h = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=120) as r, open(dst, "wb") as f:
        for b in iter(lambda: r.read(1 << 20), b""): f.write(b); h.update(b)
    if sha and h.hexdigest() != sha: raise P.Stop("下载的文件不完整，重跑一次")
def node_ok():
    n = shutil.which("node")
    if not n: return False
    m = re.match(r"v(\d+)", ask(n, "--version")[1]); return bool(m and int(m.group(1)) >= 18 and shutil.which("npm"))
def install_node():
    """从 nodejs.org 下载官方的免安装版，核对校验码。"""
    base = "https://nodejs.org/dist/"; arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    with urllib.request.urlopen(base + "index.json", timeout=60) as r: v = next(x["version"] for x in json.load(r) if x["lts"])
    name = f"node-{v}-{'win' if WIN else 'darwin' if sys.platform == 'darwin' else 'linux'}-{arch}"; file = name + (".zip" if WIN else ".tar.gz")
    with urllib.request.urlopen(f"{base}{v}/SHASUMS256.txt", timeout=60) as r: sha = next((l.split()[0] for l in r.read().decode().splitlines() if l.endswith("  " + file)), None)
    if not sha: raise P.Stop("Node.js 没有这台电脑的免安装版，请到 nodejs.org 下载安装")
    TOOLS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=TOOLS) as d:
        download(f"{base}{v}/{file}", Path(d) / file, sha)
        if WIN: zipfile.ZipFile(Path(d) / file).extractall(d)
        else:
            with tarfile.open(Path(d) / file) as t: t.extractall(d, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
        shutil.rmtree(TOOLS / "node", ignore_errors=True); (Path(d) / name).rename(TOOLS / "node")
    P.tool_path()
def lark_ok():
    try: return ask(P.lark_bin(), "--version")[0]
    except (P.Stop, OSError): return False
def install_lark():
    if not node_ok(): install_node()
    run(shutil.which("npm"), "install", "-g", "--prefix", TOOLS / "npm", "--no-fund", "--no-audit", "--loglevel=error", "@larksuite/cli"); P.tool_path()
def ffmpeg_ok(): return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
def install_ffmpeg():
    r = subprocess.run([sys.executable, "-B", str(CLIPMIND), "setup"], stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace"); P.tool_path()
    if r.returncode:
        try: why = json.loads(r.stdout)["stop"]
        except (ValueError, KeyError): why = "没有说明原因"
        raise P.Stop(why)
def python_ok(exe): return bool(re.fullmatch(r"3\.1[0-3]", ask(exe, "-c", "import sys;print('%d.%d'%sys.version_info[:2])")[1]))
def modern_python():
    """Kokoro 和 Whisper 要 Python 3.10 到 3.13。Mac 自带的是 3.9，没有合适的就用 uv 单独备一个，不动系统的。"""
    for n in (sys.executable, "python3.12", "python3.11", "python3.13", "python3.10", "python3"):
        e = shutil.which(str(n))
        if e and python_ok(e): return e
    if not shutil.which("uv"):
        run(sys.executable, "-m", "venv", TOOLS / "uv"); run(TOOLS / "uv" / ("Scripts" if WIN else "bin") / "python", "-m", "pip", "install", "-q", "--disable-pip-version-check", "uv"); P.tool_path()
    return None   # voice.py 找不到合适的 Python 时会自己用 uv
def kokoro_ok():
    d = Path(os.environ.get("REELCREW_KOKORO_DIR", Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "reelcrew" / "kokoro")); return (d / "ready.json").is_file()
def install_kokoro():
    """进度直接显示；没装成就把 voice.py 说的原因带出来。"""
    modern_python(); r = subprocess.run([sys.executable, "-B", str(VOICE), "setup"], stdout=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    if r.returncode:
        try: x = json.loads(r.stdout); why = f"{x['stop']}。{x['fix']}"
        except (ValueError, KeyError): why = "没有说明原因，把上面几行发给 AI 助手"
        raise P.Stop(why)
def whisper_ok(): return bool(shutil.which("mlx_whisper") or shutil.which("whisper"))
def install_whisper():
    py = modern_python(); env = TOOLS / "whisper"; exe = env / ("Scripts" if WIN else "bin") / ("python.exe" if WIN else "python")
    if not exe.exists(): run(py, "-m", "venv", env) if py else run("uv", "venv", "--seed", "--python", "3.12", env)
    run(exe, "-m", "pip", "install", "-q", "--disable-pip-version-check", "mlx-whisper" if sys.platform == "darwin" and platform.machine() == "arm64" else "openai-whisper"); P.tool_path()
AUTO = [("FFmpeg（剪辑）", lambda u: True, ffmpeg_ok, install_ffmpeg), ("Kokoro（免费配音）", lambda u: u["voice"] == "kokoro", kokoro_ok, install_kokoro),
        ("lark-cli（连飞书）", lambda u: u["table"] == "feishu", lark_ok, install_lark), ("Node.js（TakeFlow 要用）", lambda u: u["publish"] == "takeflow", node_ok, install_node),
        ("Whisper（视频转文字）", lambda u: u["transcribe"] == "whisper", whisper_ok, install_whisper)]
def setup():
    u, bad = using(), []
    for name, want, ok, go in AUTO:
        if not want(u): continue
        if ok(): print(f"✓ 已经有了　{name}"); continue
        print(f"… 正在装　{name}", flush=True)
        try:
            go()
            if not ok(): raise P.Stop("装完还是用不了")
            print(f"✓ 装好了　{name}")
        except (P.Stop, OSError, subprocess.SubprocessError, StopIteration) as e: bad.append(name); print(f"✗ 没装成　{name}：{e}")
    todo = need_account(u)
    if todo: print("\n还要你本人登录：" + "、".join(todo) + "\n一次做一个，在自己的终端运行：\n" + "\n".join(f"  python3 start.py connect {x}" for x in todo) + "\n步骤见 docs/connect.md")
    print("\n" + ("没装成的：" + "、".join(bad) + "。检查网络后重跑 python3 start.py setup，装好的不会重装" if bad else "能自动装的都装好了。") + ("" if todo or bad else "下一步，体检：python3 start.py check")); return not bad


# ---------- 要本人登录的 ----------
def state(name):
    """返回（连好没有, 说明）。只读。"""
    if name == "elevenlabs":
        ok = bool(os.environ.get("ELEVENLABS_API_KEY") or (Path.home() / ".config" / "reelcrew" / "elevenlabs.key").is_file()); return ok, "密钥已存在这台电脑上" if ok else "还没填密钥"
    try:
        if name == "takeflow":
            with P.TakeFlow() as tf: return True, f"能看到 {len(P.seat_ids(tf))} 个坐席"
        if name == "notion": P.tables.Notion(P).api("GET", "users/me"); return True, "密钥能用"
        if name == "feishu": P.check_user(); return True, "已登录"
    except (P.Stop, P.TakeFlowError, TimeoutError, OSError, subprocess.SubprocessError) as e: return False, str(e).splitlines()[0]
def need_account(u): return [x for x in (u["table"], u["voice"], u["publish"]) if x in ("feishu", "notion", "elevenlabs", "takeflow") and not state(x)[0]]
def connect(name):
    if name not in ("feishu", "notion", "elevenlabs", "takeflow"): raise P.Stop("可以连接：feishu、notion、elevenlabs、takeflow。例如 python3 start.py connect notion")
    if not sys.stdin.isatty(): raise P.Stop(f"这一步要本人在自己的终端运行：python3 start.py connect {name}。不要把密码、密钥发给 AI")
    {"feishu": connect_feishu, "notion": connect_notion, "elevenlabs": connect_elevenlabs, "takeflow": connect_takeflow}[name]()
def connect_notion():
    print("第 1 步　打开 https://app.notion.com/developers/connections ，点 New connection，起个名字，\n　　　　 Authentication method 选 API token，点 Create connection（要是工作区所有者才能建）。\n"
          "第 2 步　在 Configuration 里确认读取、更新、插入内容三项都勾上，复制 API token。")
    k = getpass.getpass("把 token 粘贴在这里，回车（不会显示，只存在这台电脑）：").strip()
    if not k: raise P.Stop("没有输入，什么都没存")
    who = P.tables.Notion(P).api("GET", "users/me", key=k); f = P.tables.Notion.key_file(P); f.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as h: h.write(k)
    print(f"✓ 连上了：{who.get('name') or 'Notion'}\n\n第 3 步　在 Notion 新建一个空数据库（新页面里输入 /database，选 Database - Full page），已有的表也行。\n第 4 步　打开这个数据库，右上角 ••• → Connections → Add connection，选刚才建的那个。")
    url = input("把数据库页面的网址粘贴在这里，回车（还没建就直接回车）：").strip()
    if url:
        if not P.tables.find_id(url): raise P.Stop("这不像 Notion 数据库的网址。打开数据库页面，复制浏览器地址栏里的")
        P.FT.write_config(P, {"notion": {"database": url}}); P.tables.Notion(P).fields(); print("✓ 数据库能读")
    print("\n回到 AI 那里说「Notion 连好了」，它会检查列够不够。")
def connect_elevenlabs():
    print("第 1 步　到 https://elevenlabs.io 注册登录。发带货视频是商用，要用付费套餐，免费版不能商用。\n"
          "第 2 步　打开 https://elevenlabs.io/app/settings/api-keys ，新建一个 API key。\n　　　　 权限打开：Text to Speech、Voices（读取）、User（读取，用来查余额）。建议顺手设一个额度上限。\n第 3 步　复制 key。它只显示一次。\n")
    run(sys.executable, "-B", VOICE, "set-key"); ok, text = ask(sys.executable, "-B", VOICE, "balance")
    m = re.search(r'"say": "(.*?)"', text); print("✓ 能用。" + m.group(1) if ok and m else "密钥存好了，但没查到余额。多半是没开 User 的读取权限，不影响配音；提示 Key 不对就重新运行一次"); print("\n回到 AI 那里说「ElevenLabs 连好了」，让它列声音给你挑。")
def connect_takeflow():
    if not node_ok(): install_node()
    print("第 1 步　向 TakeFlow 客服要「本地连接器」安装包，解压后的文件夹叫 TakeFlow-MCP。\n第 2 步　把它放到你的用户文件夹（Windows 放 D:\\TakeFlow-MCP）。\n第 3 步　双击里面的「一键安装」，输入你的 TakeFlow 手机号和密码。登录大约 30 天要重来一次。")
    p = input("做完直接回车。放在别的位置，就把文件夹拖进来再回车：").strip().strip("'\"").replace("\\ ", " ")
    if p: l = P.local(); l["takeflow"] = p; P.save_json(P.LOCAL, l)
    ok, text = state("takeflow"); print(("✓ 连上了，" if ok else "✗ 还没连上：") + text)
    if ok: print("\n回到 AI 那里说「TakeFlow 连好了」，它会对一遍坐席和账号。")
def connect_feishu():
    if not lark_ok(): install_lark()
    b, name = P.lark_bin(), P.lark_profile(); ok, text = ask(b, "--profile", name, "auth", "status", "--json")
    if "not_configured" in text or "not found" in text:
        print("第 1 步　建一个只给自己用的飞书应用。用自己的飞书号，或者自己是管理员，直接往下做就行。\n　　　　 用公司飞书、公司要求审批的，会提示等审批；不想等就按 Control+C，先用本机记录表。\n　　　　 下面会给一个网址，在浏览器里打开，照着点。"); run(b, "config", "init", "--new", "--name", name)
    print("第 2 步　登录。只读：能看任务和排期预览。读写：还能登记成片、记排期、补缺的列。")
    scope = "base:field:read base:table:read base:record:read"
    if P.typed("要能写表吗？（表格是别人的，要先得到对方同意）能写就输入 y，只看不写输入 n，再按回车：", ("y", "yes", "是", "write")): scope += " base:record:create base:record:update base:field:create"
    run(b, "--profile", name, "auth", "login", "--scope", scope); print("第 3 步　核对是不是你本人的账号。"); P.cmd_bind(None)
    print("\n回到 AI 那里说「飞书连好了」，把多维表格的网址发给它。")
