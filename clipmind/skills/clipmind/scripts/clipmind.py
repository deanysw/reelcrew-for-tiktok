#!/usr/bin/env python3
"""ClipMind - turn hours of raw footage into sorted, tagged, ready-to-use shots.

    scan -> split -> tag -> find / match -> use -> pack

Needs Python 3.9+ and FFmpeg only. Original videos are never modified, moved or copied.
All library data lives in <folder>/.clipmind/, so the folder itself is the library:
point another computer (or another AI) at the same folder and it sees the same shots.

Run `clipmind.py -h` for commands, `clipmind.py mcp` to serve the library over MCP (stdio).
"""
import argparse, csv, datetime, hashlib, io, json, math, os, platform, re, shutil, stat, subprocess, sys, tempfile
import urllib.request, zipfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # `python3 -I` leaves this folder out
VERSION = "0.4.2"
SCHEMA = "clipmind/v1"
DATA = ".clipmind"
LEGACY_DATA = (".reelcrew",)          # older libraries keep working in place
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".webm"}
CONF_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "clipmind"
LEGACY_CONF = [CONF_DIR.parent / "reelcrew"]
# Where `setup` puts its own FFmpeg when there is no package manager. Put on PATH for this process and its children.
BIN_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "clipmind" / "bin"
if BIN_DIR.is_dir() and str(BIN_DIR) not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ.get("PATH", "")
# Static FFmpeg + FFprobe builds (zip per platform), the same ones the static-ffmpeg PyPI package uses.
STATIC_FFMPEG = "https://github.com/zackees/ffmpeg_bins/raw/main/v8.0/{}.zip"
RISK = ["可直接使用", "需要人工确认", "产品形态存疑", "画面不可用"]
USAGE = ["hook", "pain", "demo", "proof", "scene", "cta"]
REQUIRED = ["shot_title", "description", "product", "scene", "action", "shot_type",
            "selling_points", "script_usage", "hook_score", "risk_status"]
BANNED_WORDS = ["可能", "无法确认", "maybe", "possibly"]
DEFAULT_CONFIG = {"max_uses": 3, "split_max_seconds": 3600, "split_max_shots": 400, "split_threshold": 0.32,
                  "split_max_shot_seconds": 10,
                  "shots_dir": "镜头库", "export_clips": True, "organize_by": "{product}/{usage}"}
USAGE_NAMES = {"hook": "开头", "pain": "痛点", "demo": "演示", "proof": "证明", "scene": "场景", "cta": "行动号召"}
UNTAGGED_DIR = "_待打标"
UNUSABLE_DIR = "_不可用"


PROG = "clipmind.py"  # name shown in hints; tools that wrap ClipMind (e.g. ReelCrew's act.py) set their own


class Stop(Exception):
    """A problem the user can fix. Reported in three plain parts: what happened (stop / explain),
    how to fix it (fix) and, when a person has to decide or check something, what to ask them (ask_user)."""

    def __init__(self, msg, fix=None, ask=None):
        super().__init__(msg)
        self.fix, self.ask = fix, ask


def hint(text):
    """Commands in messages use the name the user actually runs."""
    return re.sub(r"clipmind\.py(?= [a-z])", PROG, text) if isinstance(text, str) else text


def hint_all(obj):
    if isinstance(obj, str):
        return hint(obj)
    if isinstance(obj, list):
        return [hint_all(x) for x in obj]
    if isinstance(obj, dict):
        return {k: hint_all(v) for k, v in obj.items()}
    return obj


def stop_report(e):
    msg = hint(str(e))
    rep = {"ok": False, "stop": msg, "explain": msg}
    rep["fix"] = hint(getattr(e, "fix", None)) or "按上面的说明处理后，重新运行同一条命令"
    if getattr(e, "ask", None):
        rep["ask_user"] = e.ask
    if isinstance(e, LibraryChoice):
        rep["library_conflict" if e.conflict else "pick_library"] = e.conflict or e.candidates
        rep["changed"] = "没有改动任何素材库"
    return rep


def parse_seconds(text):
    """First number in ffprobe output. Some static FFmpeg builds print '24.933333,' for csv output."""
    m = re.search(r"[0-9]+(?:\.[0-9]+)?", text or "")
    return float(m.group()) if m else None


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


# ---------- library location ----------

def find_data(root):
    for name in (DATA,) + LEGACY_DATA:
        if (root / name).is_dir():
            return root / name
    return None


def remembered_library():
    """The library `init` remembered last (ClipMind 0.3.1 and older kept only this one)."""
    for d in [CONF_DIR] + LEGACY_CONF:
        f = d / "library.txt"
        if f.is_file():
            return f.read_text(encoding="utf-8").strip()
    return None


# ---------- which library this run is about ----------
# Order: --library for this run > CLIPMIND_LIBRARY / REELCREW_LIBRARY > nearest library above the current folder
# > the recently used list (only when none of the above, and only if it is unambiguous and reachable).
# "Last init wins" is never used while you stand inside a library: it sent one project's commands to another.

RECENT = CONF_DIR / "libraries.json"     # libraries this machine has used, newest first
SOURCE_NAMES = {"arg": "本次命令的 --library 参数", "env": "环境变量", "cwd": "当前文件夹", "recent": "最近使用记录"}
CONTEXT = {}                             # filled by library_root(): what this run resolved
CONFIRMED = {"yes": False}               # --confirm-library: the user picked the explicit library on purpose


class LibraryChoice(Stop):
    """No library can be picked safely: the user has to choose or reconnect. Never creates a library."""

    def __init__(self, msg, fix, ask, candidates=None, conflict=None):
        super().__init__(msg, fix=fix, ask=ask)
        self.candidates, self.conflict = candidates or [], conflict


def _norm(p):
    return Path(p).expanduser().resolve()


def cwd_library():
    """The nearest library at or above the current folder, or None."""
    try:
        here = Path.cwd().resolve()
    except OSError:
        return None
    for d in (here,) + tuple(here.parents):
        if find_data(d):
            return d
    return None


def recent_libraries():
    """Recently used libraries, newest first. Reads ReelCrew's list and the old single library.txt too."""
    rows, seen = [], set()
    for f in [RECENT] + [d / "libraries.json" for d in LEGACY_CONF]:
        try:
            got = load(f, {"libraries": []}).get("libraries", [])
        except (OSError, ValueError):
            got = []
        for r in got:
            if isinstance(r, dict) and r.get("path") and r["path"] not in seen:
                rows.append(r); seen.add(r["path"])
    old = remembered_library()
    if old and str(_norm(old)) not in seen:
        rows.append({"path": str(_norm(old)), "at": ""})
    return rows


def remember_library(root):
    root = str(_norm(root))
    rows = [r for r in recent_libraries() if r["path"] != root]
    rows.insert(0, {"path": root, "at": now()})
    try:
        CONF_DIR.mkdir(parents=True, exist_ok=True)
        save(RECENT, {"libraries": rows[:20]})
        (CONF_DIR / "library.txt").write_text(root, encoding="utf-8")
    except OSError:
        pass


def _reachable(p):
    p = Path(p)
    return p.is_dir() and find_data(p) is not None


def library_label(root):
    """'路径（产品：A、B）' so two libraries can be told apart at a glance."""
    try:
        prods = [x for x in products_of(Path(root)) if x != "示例产品"]
    except OSError:
        prods = []
    return f"{root}（产品：{'、'.join(prods) or '还没写'}）"


def library_root(arg=None):
    """The one library this run reads and writes. Raises Stop / LibraryChoice when unsure; never creates one."""
    env = os.environ.get("CLIPMIND_LIBRARY") or os.environ.get("REELCREW_LIBRARY")
    here = cwd_library()
    if arg or env:
        source = "arg" if arg else "env"
        root = _norm(arg or env)
        if not root.is_dir():
            raise Stop(f"指定的素材库不存在或未连接：{root}（来自{SOURCE_NAMES[source]}）",
                       fix="接上移动硬盘或连上 NAS 后重试；路径写错了就改正。不会自动新建空库",
                       ask="素材所在的硬盘或 NAS 现在连着吗？")
        if not find_data(root):
            raise Stop(f"{root} 还没初始化成素材库（来自{SOURCE_NAMES[source]}）",
                       fix=f"确认是这个文件夹再运行: clipmind.py init \"{root}\"")
        if here and here != root and not CONFIRMED["yes"]:
            conflict = {"current": str(here), "current_label": library_label(here),
                        "chosen": str(root), "chosen_label": library_label(root), "chosen_from": SOURCE_NAMES[source]}
            raise LibraryChoice(
                f"你现在在素材库 {library_label(here)} 里，但{SOURCE_NAMES[source]}指向另一个库 {library_label(root)}。"
                "为了不写错库，这次什么都没改。",
                fix=("要处理当前文件夹这个库：去掉 --library / 环境变量再运行；"
                     f"确实要处理另一个库：同一条命令加 --confirm-library，或先 cd \"{root}\""),
                ask=f"这次要处理哪个库？A. 当前文件夹 {here}  B. {root}", conflict=conflict)
        CONTEXT.update(library=str(root), source=source)
        return root
    if here:
        CONTEXT.update(library=str(here), source="cwd")
        return here
    rows = recent_libraries()
    if not rows:
        raise Stop("还没有素材库。", fix="运行: clipmind.py init <你的素材文件夹>",
                   ask="你的素材放在哪个文件夹？（移动硬盘、NAS 都可以）")
    live = [r for r in rows if _reachable(r["path"])]
    cands = [{"path": r["path"], "reachable": _reachable(r["path"]),
              "label": library_label(r["path"]) if _reachable(r["path"]) else f"{r['path']}（现在连不上）"} for r in rows]
    if not _reachable(rows[0]["path"]):
        raise LibraryChoice(f"最近用的素材库现在连不上：{rows[0]['path']}。不会换到别的库，也不会新建空库。",
                            fix=("接上移动硬盘 / 连上 NAS 后重试，原来的进度都在；要换库，"
                                 "cd 进那个素材文件夹再运行，或加 --library \"<文件夹>\""),
                            ask="素材所在的硬盘或 NAS 现在连着吗？还是这次要用别的库？", candidates=cands)
    if len(live) > 1:
        raise LibraryChoice("这台电脑上有好几个素材库，当前文件夹不在任何一个里面，不能替你猜。",
                            fix="cd 进要做的那个素材文件夹再运行，或加 --library \"<文件夹>\"",
                            ask="这次做哪一个？" + "；".join(c["label"] for c in cands if c["reachable"]),
                            candidates=cands)
    root = _norm(live[0]["path"])
    CONTEXT.update(library=str(root), source="recent")
    return root


def project_info(root=None):
    """Which library an output is about: path, products, and how it was picked."""
    root = Path(root or CONTEXT.get("library") or ".")
    try:
        prods = [x for x in products_of(root) if x != "示例产品"]
    except OSError:
        prods = []
    return {"library": str(root), "products": prods,
            "picked_by": SOURCE_NAMES.get(CONTEXT.get("source"), CONTEXT.get("source"))}


def data_dir(root):
    return find_data(root) or root / DATA


def load(path, default):
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save(path, obj):
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


class Lock:
    """Directory lock so two people or AIs never write the library at once."""

    def __init__(self, root):
        self.p = data_dir(root) / "write.lock"

    def __enter__(self):
        try:
            self.p.mkdir()
        except FileExistsError:
            raise Stop(f"有人正在写素材库（{self.p} 存在）。等对方结束；确认无人使用后可手动删除该文件夹。")
        (self.p / "owner.txt").write_text(f"{os.getpid()} {now()}", encoding="utf-8")
        return self

    def __exit__(self, *a):
        shutil.rmtree(self.p, ignore_errors=True)


def index_of(root):
    return load(data_dir(root) / "index.json", {"schema": SCHEMA, "shots": {}, "sources": {}})


def ledger_of(root):
    return load(data_dir(root) / "ledger.json", {"schema": SCHEMA, "uses": []})


def config_of(root):
    return dict(DEFAULT_CONFIG, **load(data_dir(root) / "config.json", {}))


def products_of(root):
    p = data_dir(root) / "products.md"
    if not p.is_file():
        return []
    names = [m.strip() for m in re.findall(r"^##\s+(.+)$", p.read_text(encoding="utf-8"), re.M)]
    return [n for n in names if n != "示例产品"] or names  # 有了自己的产品，模板里的示例就不算


# ---------- ffmpeg helpers ----------

def need_ffmpeg():
    for b in ("ffmpeg", "ffprobe"):
        if not shutil.which(b):
            raise Stop("缺 FFmpeg（处理视频的工具）。", fix="运行 clipmind.py setup 自动安装，不需要管理员权限")


def install_plan():
    if shutil.which("brew"):
        return ["brew", "install", "ffmpeg"]
    if shutil.which("winget"):
        return ["winget", "install", "-e", "--id", "Gyan.FFmpeg", "--accept-source-agreements", "--accept-package-agreements"]
    if shutil.which("choco"):
        return ["choco", "install", "-y", "ffmpeg"]
    for pm, args in (("apt-get", ["install", "-y", "ffmpeg"]), ("dnf", ["install", "-y", "ffmpeg"]),
                     ("pacman", ["-S", "--noconfirm", "ffmpeg"])):
        if shutil.which(pm):
            sudo = ["sudo"] if hasattr(os, "geteuid") and os.geteuid() != 0 and shutil.which("sudo") else []
            return sudo + [pm] + args
    return None


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=60)
    try:
        d = float(json.loads(r.stdout or "{}").get("format", {}).get("duration"))
    except (ValueError, TypeError):
        d = parse_seconds(r.stdout)
    if d is None or not math.isfinite(d) or d <= 0:
        raise Stop(f"读不出这个文件的时长: {path}", fix="多半是文件没拷完或已损坏。用播放器打开看看，坏了就重新拷一份",
                   ask="这个文件在播放器里能正常播放吗？")
    return d


def stream_duration(path, stream="v:0"):
    """Duration of one stream (falls back to None when the container doesn't say)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries", "stream=duration",
                        "-of", "json", str(path)], capture_output=True, text=True, timeout=60)
    try:
        return float(json.loads(r.stdout or "{}")["streams"][0]["duration"])
    except (ValueError, TypeError, KeyError, IndexError):
        return parse_seconds(r.stdout)


def probe_meta(path):
    """Camera make/model and recording time from the file's own metadata, when the camera wrote them."""
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=60)
    try:
        j = json.loads(r.stdout or "{}")
    except ValueError:
        return {}
    tags = {}
    for t in [j.get("format", {}).get("tags", {})] + [st.get("tags", {}) for st in j.get("streams", [])]:
        for k, v in t.items():
            tags.setdefault(k.lower(), v)
    make = next((tags[k] for k in ("com.apple.quicktime.make", "make", "com.android.manufacturer") if tags.get(k)), "")
    model = next((tags[k] for k in ("com.apple.quicktime.model", "model", "com.android.model") if tags.get(k)), "")
    device = " ".join(x for x in (make, model) if x and x not in model) or model or make
    when = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time") or ""
    return {k: v for k, v in (("device", device.strip()), ("recorded_at", when)) if v}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scene_scores(path):
    """(time, scene-change score) for every frame that changes at all."""
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-an", "-vf",
                        "scale=320:-2,select='gt(scene,0.02)',metadata=print", "-f", "null", "-"],
                       capture_output=True, timeout=1800)
    times = [float(x) for x in re.findall(rb"pts_time:([0-9.]+)", r.stderr)]
    scores = [float(x) for x in re.findall(rb"lavfi\.scene_score=([0-9.]+)", r.stderr)]
    return list(zip(times, scores))


def scene_edges(path, length, threshold, max_shot=0):
    """Cut where the picture changes. A shot longer than max_shot (a phone one-take) is cut again at its
    strongest softer change (a pan, a hand coming in, a new angle), and only where the picture does not change
    at all, evenly, so every shot stays short enough to use."""
    marks = scene_scores(path)
    edges = [0.0]
    for t, sc in marks:
        if sc > threshold and edges[-1] + 0.8 < t < length - 0.5:
            edges.append(t)
    edges.append(length)
    if not max_shot:
        return edges
    out = [0.0]
    for a, b in zip(edges, edges[1:]):
        inner = [a]
        while b - inner[-1] > max_shot:
            lo, hi = inner[-1] + max_shot * 0.4, min(inner[-1] + max_shot, b - 1.0)
            soft = [(sc, t) for t, sc in marks if lo <= t <= hi]
            if soft:
                inner.append(max(soft)[1])
            else:
                n = math.ceil((b - inner[-1]) / max_shot)
                inner.append(inner[-1] + (b - inner[-1]) / n)
        out += inner[1:] + [b]
    return out


def contact_sheet(src, a, b, dst):
    """Frames in time order for the tagger: 3 side by side for a short shot, 6 (two rows) for a longer one."""
    ratios = (0.12, 0.5, 0.88) if b - a <= 4 else (0.05, 0.23, 0.41, 0.59, 0.77, 0.95)
    h = 480 if len(ratios) == 3 else 360
    with tempfile.TemporaryDirectory() as td:
        frames = []
        for i, ratio in enumerate(ratios):
            ts = a + (b - a) * ratio
            f = Path(td) / f"{i}.jpg"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{ts:.3f}", "-i", str(src),
                            "-frames:v", "1", "-vf", f"scale=-2:{h}", str(f)], check=True, timeout=60)
            frames.append(f)
        args = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
        for f in frames:
            args += ["-i", str(f)]
        if len(frames) == 3:
            fc = "[0][1][2]hstack=inputs=3"
        else:
            fc = "[0][1][2]hstack=inputs=3[r1];[3][4][5]hstack=inputs=3[r2];[r1][r2]vstack=inputs=2"
        args += ["-filter_complex", fc, "-q:v", "4", str(dst)]
        subprocess.run(args, check=True, timeout=60)


def cut_clip(src, start, end, dst):
    """Frame-accurate cut of one shot, re-encoded so every editor can open it."""
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.3f}", "-t", f"{end - start:.3f}",
                    "-i", str(src), "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(dst)], check=True, timeout=600)


# ---------- commands ----------

PRODUCTS_TEMPLATE = """# 产品识别卡

每个产品写一个 `## 产品名`，下面写打标时要看的识别特征和卖点事实。
打标时 product 只能填这里的名字，认不出就填「未识别」。

## 示例产品
- 外观：白色方形，正面有圆形指示灯
- 常见动作：手拿、插线、放进包里
- 容易混淆：同色的竞品（侧面没有指示灯）
- 卖点：自带线，不用另带充电线
"""


def cmd_setup(a):
    """Install FFmpeg. Python itself is already running."""
    if shutil.which("ffmpeg") and shutil.which("ffprobe"):
        return {"ok": True, "ffmpeg": "已安装", "path": shutil.which("ffmpeg"), "python": sys.version.split()[0]}
    plan = None if a.portable else install_plan()
    if plan:
        print("正在安装 FFmpeg: " + " ".join(plan), file=sys.stderr)
        r = subprocess.run(plan, stdout=sys.stderr)
        if r.returncode == 0 and shutil.which("ffmpeg") and shutil.which("ffprobe"):
            return {"ok": True, "ran": " ".join(plan), "note": "装好了"}
        print("包管理器没装成，改为直接下载免安装版", file=sys.stderr)
    return download_ffmpeg()


def download_ffmpeg():
    """No Homebrew / winget / apt: download a static FFmpeg + FFprobe into ClipMind's own folder. No admin rights."""
    machine = platform.machine().lower()
    arm = machine in ("arm64", "aarch64")
    key = {"darwin": "darwin_arm64" if arm else "darwin", "win32": "win32"}.get(
        sys.platform, "linux_arm64" if arm else "linux")
    url = STATIC_FFMPEG.format(key)
    print(f"正在下载免安装版 FFmpeg（约 50–80 MB）: {url}", file=sys.stderr)
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        z = Path(td) / "ffmpeg.zip"
        try:
            with urllib.request.urlopen(url, timeout=600) as r, open(z, "wb") as f:
                total = int(r.headers.get("Content-Length") or 0)
                have, step = 0, total // 5
                for chunk in iter(lambda: r.read(1 << 20), b""):
                    f.write(chunk)
                    if step and (have + len(chunk)) // step > have // step:
                        print(f"  {(have + len(chunk)) >> 20} / {total >> 20} MB", file=sys.stderr, flush=True)
                    have += len(chunk)
            zipfile.ZipFile(z).extractall(Path(td) / "x")
        except (OSError, zipfile.BadZipFile) as e:
            raise Stop(f"下载 FFmpeg 失败（{e}）。请检查网络后重试，或从 https://ffmpeg.org/download.html 手动安装")
        exe = ".exe" if sys.platform == "win32" else ""
        got = []
        for name in ("ffmpeg", "ffprobe"):
            hit = next((p for p in (Path(td) / "x").rglob(name + exe) if p.is_file()), None)
            if not hit:
                raise Stop(f"下载的压缩包里没有 {name}，请从 https://ffmpeg.org/download.html 手动安装")
            dst = BIN_DIR / (name + exe)
            shutil.copy2(hit, dst)
            dst.chmod(dst.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            if sys.platform == "darwin":
                subprocess.run(["xattr", "-d", "com.apple.quarantine", str(dst)], capture_output=True)
            got.append(str(dst))
    if str(BIN_DIR) not in os.environ["PATH"].split(os.pathsep):
        os.environ["PATH"] = str(BIN_DIR) + os.pathsep + os.environ["PATH"]
    ok = subprocess.run([str(BIN_DIR / ("ffmpeg" + exe)), "-version"], capture_output=True).returncode == 0
    return {"ok": ok, "installed": got,
            "note": "装好了。ClipMind 会自己找到它，不用改系统设置" if ok else "下载了但运行不了，请手动安装 FFmpeg"}


def cmd_init(a):
    root = Path(a.library).expanduser().resolve()
    if not root.is_dir():
        raise Stop(f"文件夹不存在: {root}")
    d = data_dir(root)
    (d / "sheets").mkdir(parents=True, exist_ok=True)
    if not (d / "products.md").exists():
        (d / "products.md").write_text(PRODUCTS_TEMPLATE, encoding="utf-8")
    if not (d / "config.json").exists():
        save(d / "config.json", DEFAULT_CONFIG)
    if not (d / "index.json").exists():
        save(d / "index.json", {"schema": SCHEMA, "shots": {}, "sources": {}})
    if not (d / "ledger.json").exists():
        save(d / "ledger.json", {"schema": SCHEMA, "uses": []})
    remember_library(root)
    CONTEXT.update(library=str(root), source="arg")
    return {"ok": True, "library": str(root), "data": str(d),
            "next": f"编辑 {d / 'products.md'} 写清你的产品，然后运行 split --all-new"}


def cmd_doctor(a):
    checks = {"version": VERSION, "python": sys.version.split()[0], "ffmpeg": bool(shutil.which("ffmpeg")),
              "ffprobe": bool(shutil.which("ffprobe"))}
    try:
        root = library_root(a.library)
        idx = index_of(root)
        shots = idx["shots"].values()
        missing = [rel for rel in idx["sources"] if not (root / rel).is_file()]
        checks.update(library=str(root), project=project_info(root), data=data_dir(root).name, products=products_of(root),
                      sources=len(idx["sources"]), sources_missing=len(missing),
                      shots_total=len(idx["shots"]),
                      shots_untagged=sum(1 for s in shots if s["status"] == "待打标"),
                      shots_tagged=sum(1 for s in shots if s["status"] == "已打标"),
                      shots_dir=str(root / config_of(root)["shots_dir"]),
                      shot_files_missing=sum(1 for s in shots if config_of(root)["export_clips"]
                                             and not (s.get("file") and (root / s["file"]).is_file())),
                      locked=(data_dir(root) / "write.lock").exists())
        if missing:
            checks["missing_examples"] = missing[:5]
    except Stop as e:
        checks["library"] = str(e)
    checks["ok"] = checks["ffmpeg"] and checks["ffprobe"] and "shots_total" in checks
    if not (checks["ffmpeg"] and checks["ffprobe"]):
        checks["fix"] = "运行 clipmind.py setup 自动安装 FFmpeg"
    elif checks.get("products") in ([], ["示例产品"]):
        checks["ok"] = False
        checks["fix"] = "products.md 还是示例：先把「示例产品」换成你自己的产品名和识别特征"
    elif checks.get("sources_missing"):
        checks["fix"] = "有原片找不到：硬盘或网盘没连上，或文件被挪走了。挪走的运行 scan 会自动认回来"
    return checks


def walk_videos(root):
    renders = ledger_of(root).get("renders", [])
    rendered = set(renders)
    tails = [str(r).replace("\\", "/") for r in renders]
    shots_dir = config_of(root)["shots_dir"]
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(x.startswith(".") for x in rel.parts) or rel.parts[0] == shots_dir:
            continue  # 隐藏文件夹和 ClipMind 自己导出的镜头库都不是原片
        if p.is_file() and p.suffix.lower() in VIDEO_EXT:
            if (p.parent / "request.json").exists() or str(p.resolve()) in rendered \
                    or any(t.endswith("/" + rel.as_posix()) for t in tails):
                continue  # AI 镜头的需求文件夹、用素材剪出来的成片，都不是原始素材
            yield p, rel.as_posix()


def discover(root, idx):
    """Sort every video into new / moved / duplicate by content (SHA-256), never by file name."""
    by_size = {}
    for rel, src in idx["sources"].items():
        by_size.setdefault(src["size"], []).append(rel)
    seen_paths = set()
    new, moved, dup = [], [], []
    for p, rel in walk_videos(root):
        seen_paths.add(rel)
        size = p.stat().st_size
        known = idx["sources"].get(rel)
        if known and known["size"] == size:
            continue
        same = [r for r in by_size.get(size, []) if r != rel]
        if same:
            digest = sha256(p)
            twin = next((r for r in same if idx["sources"][r].get("sha256") == digest), None)
            if twin:
                gone = not (root / twin).is_file()
                (moved if gone else dup).append({"path": rel, "was": twin, "sha256": digest})
                continue
        new.append({"path": rel, "mb": round(size / 1e6, 1)})
    return new, moved, dup


def relink(root, moved):
    """A source was renamed or moved inside the library: point its shots at the new path."""
    if not moved:
        return
    with Lock(root):
        idx = index_of(root)
        for m in moved:
            src = idx["sources"].pop(m["was"], None)
            if not src:
                continue
            src["moved_from"] = m["was"]
            src["moved_at"] = now()
            idx["sources"][m["path"]] = src
            for s in idx["shots"].values():
                if s["source"] == m["was"]:
                    s["source"] = m["path"]
        save(data_dir(root) / "index.json", idx)


# ---------- shot files: every shot exported and filed by its tags ----------

def safe_name(text, limit=40):
    text = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", str(text)).strip().strip(".")
    return re.sub(r"\s+", " ", text)[:limit].strip() or "未命名"


def shot_folder(s, cfg):
    """Where a shot's clip file belongs: _待打标 until tagged, then e.g. 产品/用途."""
    t = s.get("tags")
    if s["status"] != "已打标" or not t:
        return UNTAGGED_DIR
    if t.get("risk_status") == "画面不可用":
        return UNUSABLE_DIR
    usage = (t.get("script_usage") or ["未分类"])[0]
    fields = {"product": t.get("product") or "未识别", "usage": USAGE_NAMES.get(usage, usage),
              "scene": t.get("scene") or "未分类", "shot_type": t.get("shot_type") or "未分类",
              "risk": t.get("risk_status") or "未分类", "source_folder": str(Path(s["source"]).parent) or "根目录",
              "month": str(s.get("recorded_at") or s.get("created", ""))[:7] or "未知",
              "device": s.get("device") or "未知设备"}
    try:
        rule = cfg["organize_by"].format(**fields)
    except (KeyError, IndexError, ValueError):
        raise Stop(f"config.json 里 organize_by 写错了：{cfg['organize_by']}。可用 {{product}} {{usage}} {{scene}} "
                   "{shot_type} {risk} {source_folder} {month} {device}，用 / 分层")
    return "/".join(safe_name(x) for x in rule.split("/") if x.strip()) or "未分类"


def shot_file_target(root, s, cfg):
    title = (s.get("tags") or {}).get("shot_title", "")
    name = f"{s['id']}_{safe_name(title)}.mp4" if title else f"{s['id']}.mp4"
    return f"{cfg['shots_dir']}/{shot_folder(s, cfg)}/{name}"


def file_shots(root, idx, ids, cfg):
    """Make sure each shot has its clip file in the right folder: cut it if missing, move it if its tags changed.
    Mutates idx (caller saves). Returns counts."""
    made = moved = failed = 0
    for sid in ids:
        s = idx["shots"][sid]
        want = shot_file_target(root, s, cfg)
        have = s.get("file")
        if have == want and (root / want).is_file():
            continue
        dst = root / want
        dst.parent.mkdir(parents=True, exist_ok=True)
        try:
            if have and (root / have).is_file():
                os.replace(root / have, dst)
                moved += 1
                try:
                    (root / have).parent.rmdir()  # 空文件夹顺手删掉
                except OSError:
                    pass
            else:
                src = root / s["source"]
                if not src.is_file():
                    failed += 1
                    continue
                cut_clip(src, s["start"], s["end"], dst)
                made += 1
            s["file"] = want
        except (OSError, subprocess.SubprocessError):
            failed += 1
    return {"cut": made, "moved": moved, "failed": failed}


def cmd_organize(a):
    """(Re)build the shot-file folders from the index: cut missing files, move files whose tags changed."""
    need_ffmpeg()
    root = library_root(a.library)
    cfg = config_of(root)
    with Lock(root):
        idx = index_of(root)
        r = file_shots(root, idx, list(idx["shots"]), cfg)
        save(data_dir(root) / "index.json", idx)
    folders = {}
    for s in idx["shots"].values():
        if s.get("file"):
            k = str(Path(s["file"]).parent.relative_to(cfg["shots_dir"]))
            folders[k] = folders.get(k, 0) + 1
    return dict(ok=r["failed"] == 0, shots_dir=str(root / cfg["shots_dir"]), rule=cfg["organize_by"],
                folders=dict(sorted(folders.items())), **r)


def cmd_scan(a):
    root = library_root(a.library)
    new, moved, dup = discover(root, index_of(root))
    relink(root, moved)
    return {"library": str(root), "new_videos": len(new), "moved_relinked": len(moved), "duplicates_skipped": len(dup),
            "items": new[: a.limit], "moved": moved[: a.limit], "duplicates": dup[: a.limit],
            "next": "运行 split --all-new 拆新视频" if new else "没有新视频"}


def split_one(root, rel, cfg, threshold, force=False):
    p = (root / rel).resolve()
    if root not in p.parents or not p.is_file() or p.suffix.lower() not in VIDEO_EXT:
        raise Stop("只接受素材库里的视频文件（相对路径）")
    rel = p.relative_to(root).as_posix()
    before = (p.stat().st_size, p.stat().st_mtime_ns)
    length = duration(p)
    if length > cfg["split_max_seconds"]:
        raise Stop(f"超过 {cfg['split_max_seconds']} 秒，请先手动剪短或调大 config.json 的 split_max_seconds")
    digest = sha256(p)
    if not force:
        twin = next((r for r, s in index_of(root)["sources"].items() if s.get("sha256") == digest and r != rel), None)
        if twin:
            return {"path": rel, "skipped": f"和 {twin} 内容完全相同，不重复拆"}
    meta = probe_meta(p)
    edges = scene_edges(p, length, threshold, cfg.get("split_max_shot_seconds") or 0)
    if len(edges) - 1 > cfg["split_max_shots"]:
        raise Stop(f"切出 {len(edges)-1} 个镜头，超过上限 {cfg['split_max_shots']}，调高 --threshold 再试")
    shots = []
    for i, (s, e) in enumerate(zip(edges, edges[1:]), 1):
        sid = f"{digest[:10]}-{i:02d}"
        sheet = data_dir(root) / "sheets" / f"{sid}.jpg"
        contact_sheet(p, s, e, sheet)
        shots.append({"id": sid, "source": rel, "source_sha256": digest, "start": round(s, 3),
                      "end": round(e, 3), "sheet": sheet.relative_to(root).as_posix(),
                      "status": "待打标", "tags": None, "created": now(), **meta})
    if (p.stat().st_size, p.stat().st_mtime_ns) != before:
        raise Stop("拆条过程中文件被改动，本次作废")
    used = set(uses_of(root))
    with Lock(root):
        idx = index_of(root)
        for s in shots:
            old = idx["shots"].get(s["id"])
            if old and old["status"] == "已打标":
                continue  # 重拆不覆盖已经打好的标签
            if old and s["id"] in used and (old.get("start"), old.get("end")) != (s["start"], s["end"]):
                continue  # 已经用进成片的镜头，区间不能变，否则查不回成片当时用的是哪一段
            idx["shots"][s["id"]] = s
        idx["sources"][rel] = {"size": before[0], "sha256": digest, "seconds": round(length, 2),
                               "shots": len(shots), "split_at": now(), **meta}
        if cfg["export_clips"]:
            file_shots(root, idx, [s["id"] for s in shots], cfg)
        save(data_dir(root) / "index.json", idx)
    return {"path": rel, "shots": len(shots)}


def cmd_split(a):
    need_ffmpeg()
    root = library_root(a.library)
    cfg = config_of(root)
    threshold = a.threshold if a.threshold is not None else cfg["split_threshold"]
    skipped = []
    if a.all_new:
        new, moved, dup = discover(root, index_of(root))
        relink(root, moved)
        targets = [n["path"] for n in new]
        skipped = [{"path": d["path"], "skipped": f"和 {d['was']} 内容完全相同"} for d in dup]
    else:
        targets = a.paths
    if not targets:
        return {"ok": True, "split": 0, "skipped": skipped, "note": "没有新视频"}
    report = []
    for rel in targets[: a.max_files]:
        try:
            report.append(split_one(root, rel, cfg, threshold, a.force))
        except (Stop, subprocess.SubprocessError) as e:
            report.append({"path": rel, "error": str(e)})
    left = max(0, len(targets) - a.max_files)
    return {"ok": all("error" not in r for r in report), "results": report + skipped,
            "remaining": left, "next": "还有没拆完的，再运行一次" if left else "运行 pending 查看待打标镜头"}


def cmd_auto(a):
    """One command for a schedule or a 'just handle it': find new footage, split all of it, file every shot.
    Tagging needs eyes, so it reports how many shots wait for an AI to tag them."""
    need_ffmpeg()
    root = library_root(a.library)
    cfg = config_of(root)
    new, moved, dup = discover(root, index_of(root))
    relink(root, moved)
    results = []
    for n in new:
        try:
            results.append(split_one(root, n["path"], cfg, cfg["split_threshold"]))
        except (Stop, subprocess.SubprocessError) as e:
            results.append({"path": n["path"], "error": str(e)})
    org = cmd_organize(a) if cfg["export_clips"] else None
    idx = index_of(root)
    pending = sum(1 for s in idx["shots"].values() if s["status"] == "待打标")
    return {"ok": all("error" not in r for r in results), "new_split": sum(1 for r in results if "shots" in r),
            "shots_added": sum(r.get("shots", 0) for r in results), "moved_relinked": len(moved),
            "duplicates_skipped": len(dup), "errors": [r for r in results if "error" in r],
            "filed": org and {k: org[k] for k in ("cut", "moved", "failed")}, "pending_tag": pending,
            "next": "有镜头等打标：让 AI 用 clipmind-tag 打完，打完会自动归类" if pending else "都处理完了"}


def cmd_pending(a):
    root = library_root(a.library)
    idx = index_of(root)
    items = [{"id": s["id"], "sheet": str(root / s["sheet"]), "source": s["source"],
              "seconds": round(s["end"] - s["start"], 2)}
             for s in idx["shots"].values() if s["status"] == "待打标"]
    return {"pending": len(items), "products": products_of(root), "items": items[: a.limit],
            "next": "逐张看 sheet 图片，按 references/tag-schema.md 写 JSON，然后运行 tag --file" if items
            else "镜头都打好标了，可以找镜头、配脚本"}


def validate_tag(t, products):
    errs = []
    for k in REQUIRED:
        v = t.get(k)
        if v is None or v == "" or (v == [] and k != "selling_points"):
            errs.append(f"缺少 {k}")
    if t.get("risk_status") not in RISK:
        errs.append(f"risk_status 只能是 {RISK}")
    if t.get("product") not in products + ["未识别", "无产品"]:
        errs.append(f"product 必须是产品识别卡里的名字、「无产品」或「未识别」: {products}")
    if t.get("product") == "未识别" and t.get("risk_status") == "可直接使用":
        errs.append("未识别的镜头不能标 可直接使用")
    hs = t.get("hook_score")
    if not isinstance(hs, int) or isinstance(hs, bool) or not 1 <= hs <= 10:
        errs.append("hook_score 是 1-10 的整数")
    for k in ("selling_points", "script_usage"):
        if not isinstance(t.get(k), list):
            errs.append(f"{k} 必须是列表")
    bad = [u for u in t.get("script_usage") or [] if u not in USAGE]
    if bad:
        errs.append(f"script_usage 只能用 {USAGE}")
    desc = str(t.get("description", ""))
    if any(w in desc.lower() for w in BANNED_WORDS):
        errs.append("description 只写看得见的事实；拿不准的写进 notes 并把 risk_status 设为 需要人工确认")
    return errs


def cmd_tag(a):
    root = library_root(a.library)
    rows = a.rows if getattr(a, "rows", None) is not None else json.loads(Path(a.file).read_text(encoding="utf-8"))
    if isinstance(rows, dict):
        rows = [rows]
    products = products_of(root)
    problems, ok = {}, []
    idx = index_of(root)
    for t in rows:
        sid = t.get("id")
        if sid not in idx["shots"]:
            problems[str(sid)] = ["素材库里没有这个镜头 id"]
            continue
        errs = validate_tag(t, products)
        if errs:
            problems[sid] = errs
        else:
            ok.append(t)
    if problems and not a.partial:
        return {"ok": False, "written": 0, "problems": problems,
                "note": "整批没写入。修好后重跑，或加 --partial 只写通过的"}
    with Lock(root):
        idx = index_of(root)
        for t in ok:
            s = idx["shots"][t["id"]]
            s["tags"] = {k: v for k, v in t.items() if k != "id"}
            if s["source"].startswith("AI镜头/"):
                s["tags"]["ai_generated"] = True
            s["status"] = "已打标"
            s["tagged_at"] = now()
            s["tagged_by"] = a.by
        cfg = config_of(root)
        filed = file_shots(root, idx, [t["id"] for t in ok], cfg) if cfg["export_clips"] and shutil.which("ffmpeg") else None
        save(data_dir(root) / "index.json", idx)
    return {"ok": not problems, "written": len(ok), "problems": problems, "filed": filed}


def uses_of(root):
    c, seen = {}, set()
    for u in ledger_of(root)["uses"]:
        key = (u["shot"], u.get("plan") or u.get("video"))
        if key in seen:
            continue  # 同一条视频出多个画幅，只算用一次
        seen.add(key)
        c[u["shot"]] = c.get(u["shot"], 0) + 1
    return c


def tokens(text):
    text = str(text).lower()
    words = re.findall(r"[a-z0-9]+", text)
    cjk = re.findall(r"[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", text)
    return set(words) | {a + b for a, b in zip(cjk, cjk[1:])} | set(cjk)


def search(root, query, product=None, usage=None, include_review=False, include_used=False, no_ai=False,
           device=None, scene=None):
    """Rank tagged shots for a query, best first."""
    idx = index_of(root)
    cap = config_of(root)["max_uses"]
    used = uses_of(root)
    q = tokens(query)
    hits = []
    for s in idx["shots"].values():
        t = s.get("tags")
        if s["status"] != "已打标" or not t:
            continue
        if product and t["product"] not in (product, "无产品"):
            continue
        if usage and usage not in t["script_usage"]:
            continue
        if no_ai and t.get("ai_generated"):
            continue
        if device and device.lower() not in str(s.get("device", "")).lower():
            continue
        if scene and scene not in str(t.get("scene", "")):
            continue
        if t["risk_status"] == "画面不可用" or (t["risk_status"] != "可直接使用" and not include_review):
            continue
        n = used.get(s["id"], 0)
        if n >= cap and not include_used:
            continue
        hay = " ".join(str(v) for k, v in t.items() if k != "notes") + " " + str(s.get("device", ""))
        overlap = len(q & tokens(hay))
        if q and overlap == 0:
            continue
        score = overlap + (t["hook_score"] / 10 if usage == "hook" else 0)
        hits.append({"id": s["id"], "score": round(score, 2), "coverage": round(overlap / len(q), 2) if q else 1.0,
                     "title": t["shot_title"], "description": t["description"], "product": t["product"],
                     "usage": t["script_usage"], "seconds": round(s["end"] - s["start"], 2),
                     "source": s["source"], "start": s["start"], "end": s["end"],
                     "ai_generated": bool(t.get("ai_generated")), "used": n, "left": max(0, cap - n),
                     "risk": t["risk_status"], "sheet": str(root / s["sheet"]),
                     "file": str(root / s["file"]) if s.get("file") else None, "device": s.get("device")})
    hits.sort(key=lambda h: (-h["score"], h["used"]))
    return hits


def cmd_find(a):
    root = library_root(a.library)
    hits = search(root, a.query, a.product, a.usage, a.include_review, a.include_used, a.no_ai, a.device, a.scene)
    good = [h for h in hits if h["coverage"] >= a.min_coverage]
    if hits and not good:
        return {"query": a.query, "found": 0, "items": [],
                "note": "没找到匹配的镜头。只有几个沾边的（见 near_misses），换个说法再找，或列进补拍清单",
                "near_misses": [{k: h[k] for k in ("id", "title", "coverage")} for h in hits[:3]]}
    return {"query": a.query, "found": len(good), "items": good[: a.limit]}


def cmd_show(a):
    root = library_root(a.library)
    s = index_of(root)["shots"].get(a.id)
    if not s:
        raise Stop("没有这个镜头 id")
    return dict(s, used=uses_of(root).get(a.id, 0), max_uses=config_of(root)["max_uses"],
                source_abs=str(root / s["source"]), sheet_abs=str(root / s["sheet"]),
                source_exists=(root / s["source"]).is_file(),
                file_abs=str(root / s["file"]) if s.get("file") else None)


# ---------- script match ----------

def read_script(path):
    """A .txt script (one sentence per line, or a paragraph) or a .json list of
    {"text", "need"?, "product"?, "usage"?}. `need` = the picture this line needs, in the tag language."""
    raw = Path(path).read_text(encoding="utf-8")
    if path.lower().endswith(".json"):
        data = json.loads(raw)
        data = data.get("lines", data) if isinstance(data, dict) else data
        return [d if isinstance(d, dict) else {"text": str(d)} for d in data]
    lines = [x.strip() for x in raw.splitlines() if x.strip()]
    if len(lines) == 1:
        lines = [x.strip() for x in re.split(r"(?<=[。！？!?.])\s*", lines[0]) if x.strip()]
    return [{"text": x} for x in lines]


def cmd_match(a):
    root = library_root(a.library)
    lines = read_script(a.script)
    if not lines:
        raise Stop("脚本是空的")
    taken, report, gaps = {}, [], []
    for i, ln in enumerate(lines, 1):
        need = ln.get("need") or ln.get("text", "")
        hits = search(root, need, ln.get("product") or a.product, ln.get("usage"), a.include_review)
        picks, sources = [], set()
        for h in hits:
            if h["id"] in taken or h["source"] in sources:
                continue  # 一条视频里不重复用同一个镜头，同一句尽量来自不同原片
            picks.append(h)
            sources.add(h["source"])
            if len(picks) >= a.per_line:
                break
        best = picks[0]["coverage"] if picks else 0
        status = "有候选" if best >= a.min_coverage else ("弱匹配" if picks else "缺镜头")
        if picks and status == "有候选":
            taken[picks[0]["id"]] = i
        row = {"line": i, "text": ln.get("text", ""), "need": need, "status": status,
               "candidates": [{k: h[k] for k in ("id", "title", "coverage", "seconds", "left", "sheet")} for h in picks]}
        report.append(row)
        if status != "有候选":
            gaps.append({"line": i, "need": need, "status": status})
    shoot = {}
    for g in gaps:
        shoot.setdefault(g["need"], []).append(g["line"])
    result = {"ok": True, "lines": len(report), "covered": sum(r["status"] == "有候选" for r in report),
              "weak": sum(r["status"] == "弱匹配" for r in report),
              "missing": sum(r["status"] == "缺镜头" for r in report), "match": report,
              "shoot_list": [{"need": k, "lines": v} for k, v in shoot.items()],
              "note": "候选只是按标签文字排的；用之前打开 sheet 看一眼画面是否真的在说这句话"}
    if a.out:
        save(Path(a.out).expanduser().resolve(), result)
        result["saved"] = str(Path(a.out).expanduser().resolve())
    return result


def cmd_coverage(a):
    """What has been shot and what is still missing: usable / unused shots per product x usage, plus an
    optional list of pictures you need (one per line) checked against the library."""
    root = library_root(a.library)
    cfg = config_of(root)
    used = uses_of(root)
    cap = cfg["max_uses"]
    idx = index_of(root)
    grid = {}
    for s in idx["shots"].values():
        t = s.get("tags")
        if s["status"] != "已打标" or not t or t["risk_status"] == "画面不可用":
            continue
        if a.product and t["product"] != a.product:
            continue
        for u in t.get("script_usage") or []:
            c = grid.setdefault(t["product"], {}).setdefault(USAGE_NAMES.get(u, u), {"usable": 0, "left": 0})
            if t["risk_status"] == "可直接使用":
                c["usable"] += 1
                c["left"] += used.get(s["id"], 0) < cap
    thin = [{"product": p, "usage": USAGE_NAMES[u], "left": grid.get(p, {}).get(USAGE_NAMES[u], {}).get("left", 0)}
            for p in sorted(grid) for u in USAGE
            if grid.get(p, {}).get(USAGE_NAMES[u], {}).get("left", 0) < a.min_left]
    result = {"ok": True, "by_product": grid, "thin": thin,
              "note": f"thin = 能直接用、还没用满的镜头少于 {a.min_left} 个的组合，优先补拍"}
    if a.needs:
        needs = [x.strip() for x in Path(a.needs).read_text(encoding="utf-8").splitlines() if x.strip()]
        rows = []
        for n in needs:
            hits = [h for h in search(root, n, a.product, include_review=True) if h["coverage"] >= 0.3]
            ok_hits = [h for h in hits if h["risk"] == "可直接使用" and h["left"] > 0]
            rows.append({"need": n, "status": "已有" if ok_hits else ("待确认" if hits else "缺"),
                         "shots": [h["id"] for h in (ok_hits or hits)[:3]]})
        result["needs"] = rows
        result["missing"] = [r["need"] for r in rows if r["status"] == "缺"]
    return result


# ---------- usage ledger ----------

def cmd_use(a):
    root = library_root(a.library)
    idx = index_of(root)
    bad = [s for s in a.ids if s not in idx["shots"]]
    if bad:
        raise Stop(f"素材库里没有这些镜头: {bad}")
    added = 0
    with Lock(root):
        led = ledger_of(root)
        done = {(u["shot"], u.get("plan")) for u in led["uses"]}
        for sid in a.ids:
            if (sid, a.video) not in done:
                led["uses"].append({"shot": sid, "video": a.video, "plan": a.video, "at": now(), "by": a.by})
                done.add((sid, a.video))
                added += 1
        save(data_dir(root) / "ledger.json", led)
    used = uses_of(root)
    cap = config_of(root)["max_uses"]
    return {"ok": True, "recorded": added, "video": a.video,
            "shots": [{"id": s, "used": used.get(s, 0), "left": max(0, cap - used.get(s, 0))} for s in a.ids]}


def cmd_usage(a):
    root = library_root(a.library)
    cap = config_of(root)["max_uses"]
    used = uses_of(root)
    idx = index_of(root)
    tagged = [s for s in idx["shots"].values() if s["status"] == "已打标"]
    by_product = {}
    for s in tagged:
        p = s["tags"]["product"]
        b = by_product.setdefault(p, {"tagged": 0, "fresh": 0, "used_up": 0})
        b["tagged"] += 1
        n = used.get(s["id"], 0)
        b["fresh"] += n == 0
        b["used_up"] += n >= cap
    return {"max_uses": cap, "tagged": len(tagged),
            "fresh": sum(1 for s in tagged if used.get(s["id"], 0) == 0),
            "used_up": sum(1 for s in tagged if used.get(s["id"], 0) >= cap),
            "by_product": by_product,
            "top": sorted(({"id": k, "uses": v} for k, v in used.items()), key=lambda x: -x["uses"])[:10]}


# ---------- deliver ----------

def ids_from(a):
    ids = list(a.ids or [])
    if a.from_match:
        m = json.loads(Path(a.from_match).read_text(encoding="utf-8"))
        for row in m.get("match", []):
            if row.get("candidates"):
                ids.append(row["candidates"][0]["id"])
    return list(dict.fromkeys(ids))


def cmd_clip(a):
    need_ffmpeg()
    root = library_root(a.library)
    s = index_of(root)["shots"].get(a.id)
    if not s:
        raise Stop("没有这个镜头 id")
    src = root / s["source"]
    if not src.is_file():
        raise Stop(f"原片不在了（硬盘没连上？）: {s['source']}")
    dst = Path(a.out).expanduser().resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    cut_clip(src, s["start"], s["end"], dst)
    return {"ok": True, "clip": str(dst), "seconds": round(s["end"] - s["start"], 2)}


def cmd_pack(a):
    root = library_root(a.library)
    idx = index_of(root)
    ids = ids_from(a)
    if not ids:
        raise Stop("没给镜头 id（直接列 id，或用 --from-match 指向 match 的结果文件）")
    bad = [i for i in ids if i not in idx["shots"]]
    if bad:
        raise Stop(f"素材库里没有这些镜头: {bad}")
    if not a.originals:
        need_ffmpeg()
    dst = Path(a.out).expanduser().resolve()
    if dst.suffix.lower() != ".zip":
        dst = dst.with_suffix(".zip")
    dst.parent.mkdir(parents=True, exist_ok=True)
    rows, missing, added = [], [], set()
    with tempfile.TemporaryDirectory() as td, zipfile.ZipFile(dst, "w", zipfile.ZIP_STORED) as z:
        for sid in ids:
            s = idx["shots"][sid]
            src = root / s["source"]
            if not src.is_file():
                missing.append(sid)
                continue
            t = s.get("tags") or {}
            if a.originals:
                name = f"originals/{s['source_sha256'][:10]}_{src.name}"
                if name not in added:
                    z.write(src, name)
                    added.add(name)
            else:
                name = f"clips/{sid}.mp4"
                if s.get("file") and (root / s["file"]).is_file():
                    z.write(root / s["file"], name)
                else:
                    tmp = Path(td) / f"{sid}.mp4"
                    cut_clip(src, s["start"], s["end"], tmp)
                    z.write(tmp, name)
                    tmp.unlink()
            rows.append([sid, t.get("shot_title", ""), t.get("product", ""), s["source"], s["start"], s["end"], name])
        buf = io.StringIO()
        csv.writer(buf).writerows([["shot_id", "title", "product", "source", "start", "end", "file"]] + rows)
        z.writestr("manifest.csv", "\ufeff" + buf.getvalue())
    return {"ok": not missing, "zip": str(dst), "files": len(rows), "missing_sources": missing,
            "mb": round(dst.stat().st_size / 1e6, 1), "note": "打包不记用量；真正用进成片后运行 use 记账"}


# ---------- MCP server (stdio, JSON-RPC 2.0) ----------

def _s(desc, **props):
    req = [k for k, v in props.items() if v.pop("required", False)]
    return {"description": desc, "inputSchema": {"type": "object", "properties": props, "required": req}}


MCP_TOOLS = {
    "library_status": (_s("素材库体检：环境、产品、镜头数、待打标数、找不到的原片。"), lambda x: ["doctor"]),
    "scan_new": (_s("扫描素材文件夹：新视频、被挪动的视频（自动认回）、内容重复的视频。"), lambda x: ["scan"]),
    "split_new": (_s("把所有新视频按画面变化切成镜头，生成预览图，等待打标。",
                     max_files={"type": "integer", "description": "一次最多拆几个文件，默认 20"}),
                  lambda x: ["split", "--all-new", "--max-files", str(x.get("max_files", 20))]),
    "auto_process": (_s("一键处理：找新原片、拆镜头、导出镜头文件并按标签归类，返回待打标数量。"), lambda x: ["auto"]),
    "organize_shots": (_s("按当前标签把镜头文件归到分类文件夹（补缺、挪位）。"), lambda x: ["organize"]),
    "pending_shots": (_s("列出待打标的镜头和预览图路径。", limit={"type": "integer"}),
                      lambda x: ["pending", "--limit", str(x.get("limit", 20))]),
    "submit_tags": (_s("提交镜头标签（格式见 tag-schema）。整批校验，有错不写入。",
                       tags={"type": "array", "items": {"type": "object"}, "required": True},
                       by={"type": "string", "description": "打标人或模型名"}),
                    None),
    "find_shots": (_s("按关键词找可用镜头，默认只给可直接使用且没用满的。",
                      query={"type": "string", "required": True}, product={"type": "string"},
                      usage={"type": "string", "enum": USAGE}, limit={"type": "integer"},
                      device={"type": "string", "description": "拍摄设备"}, scene={"type": "string"},
                      include_review={"type": "boolean", "description": "也要需要人工确认的"}),
                   lambda x: ["find", x["query"], "--limit", str(x.get("limit", 10))]
                   + (["--product", x["product"]] if x.get("product") else [])
                   + (["--usage", x["usage"]] if x.get("usage") else [])
                   + (["--device", x["device"]] if x.get("device") else [])
                   + (["--scene", x["scene"]] if x.get("scene") else [])
                   + (["--include-review"] if x.get("include_review") else [])),
    "show_shot": (_s("镜头详情：原片位置、起止秒、标签、用量、预览图。", id={"type": "string", "required": True}),
                  lambda x: ["show", x["id"]]),
    "match_script": (_s("按脚本逐句配镜头，列出缺口和补拍清单。",
                        lines={"type": "array", "required": True, "items": {"type": "object", "properties": {
                            "text": {"type": "string"}, "need": {"type": "string"}, "product": {"type": "string"},
                            "usage": {"type": "string"}}}},
                        product={"type": "string"}), None),
    "record_use": (_s("记账：这些镜头用进了哪条成片。", ids={"type": "array", "items": {"type": "string"}, "required": True},
                      video={"type": "string", "required": True}),
                   lambda x: ["use", *x["ids"], "--video", x["video"], "--by", "mcp"]),
    "coverage_report": (_s("哪些画面拍过、哪些还缺：按产品×用途统计可用镜头；可传需要的画面清单逐条核对。",
                           product={"type": "string"}, needs={"type": "array", "items": {"type": "string"}}),
                        None),
    "usage_report": (_s("用量统计：多少镜头没用过、多少用满了、按产品分。"), lambda x: ["usage"]),
    "pack_shots": (_s("把镜头切成独立片段（或原片）打成 ZIP，附清单。",
                      ids={"type": "array", "items": {"type": "string"}, "required": True},
                      out={"type": "string", "required": True}, originals={"type": "boolean"}),
                   lambda x: ["pack", *x["ids"], "--out", x["out"]] + (["--originals"] if x.get("originals") else [])),
}


def mcp_call(name, args, library):
    base = ["--library", library] if library else []
    if name == "submit_tags":
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(args["tags"], f, ensure_ascii=False)
        try:
            return run(base + ["tag", "--file", f.name, "--by", args.get("by", "mcp")])
        finally:
            os.unlink(f.name)
    if name == "coverage_report":
        extra = ["--product", args["product"]] if args.get("product") else []
        if not args.get("needs"):
            return run(base + ["coverage"] + extra)
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("\n".join(args["needs"]))
        try:
            return run(base + ["coverage", "--needs", f.name] + extra)
        finally:
            os.unlink(f.name)
    if name == "match_script":
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
            json.dump(args["lines"], f, ensure_ascii=False)
        try:
            return run(base + ["match", f.name] + (["--product", args["product"]] if args.get("product") else []))
        finally:
            os.unlink(f.name)
    return run(base + MCP_TOOLS[name][1](args))


def cmd_mcp(a):
    """Serve the library to any MCP client over stdio. The library this server was started for is a deliberate choice."""
    CONFIRMED["yes"] = True
    def send(obj):
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    for raw in sys.stdin:
        if not raw.strip():
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:
            continue  # notification
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                   "capabilities": {"tools": {}}, "serverInfo": {"name": "clipmind", "version": VERSION},
                   "instructions": "ClipMind 素材库：先 library_status，再 find_shots / match_script。镜头预览图是本地 jpg 路径。"}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": [dict(name=k, **v[0]) for k, v in MCP_TOOLS.items()]}
        elif method == "tools/call":
            name, args = params.get("name"), params.get("arguments") or {}
            if name not in MCP_TOOLS:
                send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {name}"}})
                continue
            try:
                body, err = mcp_call(name, args, a.library), False
            except Stop as e:
                body, err = stop_report(e), True
            except Exception as e:  # keep the server alive, report the problem to the client
                body, err = {"ok": False, "stop": f"{type(e).__name__}: {e}"}, True
            res = {"content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False, indent=1)}],
                   "isError": err or body.get("ok") is False}
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})
            continue
        send({"jsonrpc": "2.0", "id": mid, "result": res})
    return None


# ---------- CLI ----------

def cmd_board(a):
    """Read-only web page of the library on this computer. Runs in the background unless --foreground."""
    import webbrowser
    import clipmind_board as board
    root = library_root(a.library)
    extra = config_of(root).get("board_extra_roots") or []
    if a.foreground:
        catalog = board.Catalog(root, extra)
        httpd, url = board.make_server(catalog)
        info = board.describe(catalog, url)
    else:
        try:
            info = board.start_background(root, extra)
        except (OSError, RuntimeError) as e:
            raise Stop(f"看板没能打开：{e}", fix="换成占着终端运行：clipmind.py board --foreground") from None
        url = info["url"]
    opened = False if a.no_open else webbrowser.open(url)
    res = {"ok": True, "library": str(root), "opened": bool(opened), **info,
           "say": info["note"] or ("看板打开了" if opened else "把这个网址粘贴到这台电脑的浏览器里") + f"，里面有 {info['shots']} 个镜头。选好后点「复制给 AI 助手」，粘贴到对话里。",
           "note_to_ai": "只能在这台电脑上打开。素材有更新要重新运行 board。没人用 8 小时后自动关闭"}
    if info["hidden"]:
        res["hidden_why"] = "这些镜头的原片在素材库文件夹外面，没有显示。要显示，在 .clipmind/config.json 的 board_extra_roots 写上那个文件夹（相对素材库的上一级）"
    if not a.foreground:
        return res
    print(json.dumps(res, ensure_ascii=False, indent=2), flush=True)
    board.serve(httpd, idle_hours=24 * 365)
    return None


def _library_first(argv):
    """Allow --library anywhere on the command line (argparse wants it before the subcommand)."""
    argv = list(argv)
    for i, x in enumerate(argv):
        if x == "--library" and i + 1 < len(argv):
            return [x, argv[i + 1]] + argv[:i] + argv[i + 2:]
        if x.startswith("--library="):
            return [x] + argv[:i] + argv[i + 1:]
    return argv


def parser():
    p = argparse.ArgumentParser(prog="clipmind", description="ClipMind - any folder of raw videos -> a searchable shot library")
    p.add_argument("--library", help="素材库文件夹（默认：当前文件夹所在的库，其次环境变量 CLIPMIND_LIBRARY，再次最近用过的库）")
    p.add_argument("--confirm-library", action="store_true", help="在一个库里却要处理另一个库时，确认是故意的")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("setup", help="自动安装 FFmpeg")
    s.add_argument("--portable", action="store_true", help="不用包管理器，直接下载免安装版")
    s = sub.add_parser("init", help="把一个文件夹设为素材库"); s.add_argument("library_path", nargs="?")
    sub.add_parser("doctor", help="体检")
    s = sub.add_parser("scan", help="找新视频，认回被挪动的，跳过重复的"); s.add_argument("--limit", type=int, default=50)
    s = sub.add_parser("split", help="按画面变化拆镜头"); s.add_argument("paths", nargs="*")
    s.add_argument("--all-new", action="store_true"); s.add_argument("--threshold", type=float)
    s.add_argument("--max-files", type=int, default=20); s.add_argument("--force", action="store_true", help="内容重复也拆")
    sub.add_parser("auto", help="一条命令：找新原片 → 拆镜头 → 导出并归类镜头文件")
    sub.add_parser("organize", help="按标签把镜头文件归到分类文件夹（补缺、挪位）")
    s = sub.add_parser("pending", help="待打标镜头"); s.add_argument("--limit", type=int, default=30)
    s = sub.add_parser("tag", help="提交标签"); s.add_argument("--file", required=True); s.add_argument("--by", default="ai")
    s.add_argument("--partial", action="store_true")
    s = sub.add_parser("find", help="找镜头"); s.add_argument("query", nargs="?", default="")
    s.add_argument("--product"); s.add_argument("--usage", choices=USAGE); s.add_argument("--limit", type=int, default=10)
    s.add_argument("--include-review", action="store_true"); s.add_argument("--include-used", action="store_true")
    s.add_argument("--no-ai", action="store_true", help="不要 AI 生成的镜头")
    s.add_argument("--min-coverage", type=float, default=0.3, help="关键词至少命中多少比例才算找到")
    s.add_argument("--device", help="拍摄设备，如 iPhone 15、DJI"); s.add_argument("--scene", help="场景，如 户外")
    s = sub.add_parser("show", help="镜头详情"); s.add_argument("id")
    s = sub.add_parser("match", help="按脚本逐句配镜头"); s.add_argument("script")
    s.add_argument("--product"); s.add_argument("--per-line", type=int, default=3)
    s.add_argument("--min-coverage", type=float, default=0.3); s.add_argument("--include-review", action="store_true")
    s.add_argument("--out", help="把结果存成 JSON（pack --from-match 可以直接用）")
    s = sub.add_parser("use", help="记账：镜头用进了哪条成片"); s.add_argument("ids", nargs="+")
    s.add_argument("--video", required=True); s.add_argument("--by", default="")
    sub.add_parser("usage", help="用量统计")
    s = sub.add_parser("coverage", help="哪些画面拍过、哪些还缺"); s.add_argument("--product")
    s.add_argument("--needs", help="需要的画面清单（txt，一行一个），逐条核对有没有")
    s.add_argument("--min-left", type=int, default=3)
    s = sub.add_parser("clip", help="切出一个镜头"); s.add_argument("id"); s.add_argument("--out", required=True)
    s = sub.add_parser("pack", help="打包镜头或原片成 ZIP"); s.add_argument("ids", nargs="*")
    s.add_argument("--from-match"); s.add_argument("--out", required=True); s.add_argument("--originals", action="store_true")
    s = sub.add_parser("board", help="打开看板：在浏览器里看镜头、筛选、按脚本挑")
    s.add_argument("--no-open", action="store_true", help="只给网址，不自动打开浏览器")
    s.add_argument("--foreground", action="store_true", help="占着这个终端运行，按 Control+C 关闭")
    sub.add_parser("mcp", help="以 MCP 服务运行（stdio）")
    return p


def run(argv):
    """Parse argv and run one command; returns its result dict (raises Stop on user-fixable problems)."""
    p = parser()
    if "--confirm-library" in argv:
        argv = [x for x in argv if x != "--confirm-library"]
        CONFIRMED["yes"] = True
    a = p.parse_args(_library_first(argv))
    if a.cmd == "init":
        a.library = a.library_path or a.library
        if not a.library:
            raise Stop("init 需要素材文件夹路径")
    return globals()["cmd_" + a.cmd](a)


def ffmpeg_failed(e):
    detail = (e.stderr.decode("utf-8", "replace") if isinstance(e.stderr, bytes) else (e.stderr or ""))[-400:]
    return {"ok": False, "stop": "FFmpeg 处理视频时出错了。", "explain": "FFmpeg 处理视频时出错了。",
            "fix": "常见原因：文件没拷完或损坏、硬盘中途断开。确认文件能正常播放、硬盘连着，再重跑同一条命令",
            "ask_user": "素材所在的硬盘还连着吗？出错的文件能正常播放吗？", "detail": detail or str(e)}


def main(argv=None):
    try:
        res = run(sys.argv[1:] if argv is None else argv)
    except Stop as e:
        print(json.dumps(stop_report(e), ensure_ascii=False, indent=2))
        sys.exit(2)
    except subprocess.CalledProcessError as e:
        print(json.dumps(ffmpeg_failed(e), ensure_ascii=False, indent=2))
        sys.exit(3)
    if res is not None:
        res = hint_all(res)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        if res.get("ok") is False:
            sys.exit(1)


if __name__ == "__main__":
    main()
