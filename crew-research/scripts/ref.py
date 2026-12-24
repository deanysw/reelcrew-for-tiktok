#!/usr/bin/env python3
"""收爆款：链接、视频、台词、截图、榜单表格都能收，去重、拆解、交给写稿。只用 Python 标准库，只写本机文件。

  ref.py add [--link 链接] [--video 文件] [--script 文件 | --text 台词] [--image 图片...] [--note 说明] [--to 编号]
  ref.py add --table 榜单.csv
  ref.py transcribe 编号                    把视频里的话转成文字
  ref.py save 编号 --json 拆解.json          存拆解
  ref.py show 编号                          看这一条，最后一段交给写稿
  ref.py used 编号 --script 台词文件         查有没有照抄，记下写过的稿
  ref.py list [--all]                       还能用的；--all 连「不用」的一起列
"""
import argparse, csv, datetime as dt, hashlib, io, json, os, re, shutil, subprocess, sys, tempfile, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve()
for _d in [*(Path(os.environ.get("CREW_HOME", str(Path.home() / ".reelcrew-for-tiktok"))).expanduser() / "tools").glob("*/bin"), Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "clipmind" / "bin"]:
    if _d.is_dir(): os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + str(_d)   # start.py setup 装的工具
def store(): return Path(os.environ.get("CREW_HOME", str(Path.home() / ".reelcrew-for-tiktok"))).expanduser() / "references"
class Stop(Exception): pass
VIDEO = (".mp4", ".mov", ".m4v", ".webm", ".mkv"); IMAGE = (".jpg", ".jpeg", ".png", ".webp", ".heic")
SHORT = ("vm.tiktok.com", "vt.tiktok.com", "v.douyin.com")
NEED = ["verdict", "why", "buy_reason", "opening", "structure", "proof", "borrow", "avoid"]


# ---------- 存取 ----------
def load(rid):
    if not re.fullmatch(r"R[0-9a-f]{8}", rid or ""): raise Stop(f"编号不对：{rid}。编号是 R 加 8 位，用 list 看")
    f = store() / rid / "card.json"
    if not f.is_file(): raise Stop(f"没有 {rid}，用 list 看有哪些")
    return json.loads(f.read_text(encoding="utf-8"))
def write(c):
    f = store() / c["id"] / "card.json"; f.parent.mkdir(parents=True, exist_ok=True)
    t = f.with_suffix(".tmp"); t.write_text(json.dumps(c, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(t, f)
def cards():
    out = []
    for f in store().glob("R*/card.json"):
        try: out.append(json.loads(f.read_text(encoding="utf-8")))
        except ValueError: print(f"注意：{f} 读不了，先跳过", file=sys.stderr)
    return sorted(out, key=lambda c: c["at"])
def products():
    """产品代号 → 名字。还没有资料夹时返回 None，不检查。"""
    dirs = [Path(os.environ["CREW_PROFILE"]).expanduser()] if os.environ.get("CREW_PROFILE") else [d / "profile" for d in HERE.parents]
    for d in dirs:
        if (d / "config.json").is_file():
            try: return {k: v["name"] for k, v in json.loads((d / "config.json").read_text(encoding="utf-8"))["products"].items()}
            except (ValueError, KeyError, TypeError, AttributeError): raise Stop(f"{d / 'config.json'} 读不了，检查有没有少逗号、少引号") from None


# ---------- 认链接 ----------
def fetch(url, limit=300000):
    r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(r, timeout=10) as x: return x.geturl(), x.read(limit)
def clean_link(raw):
    """返回（整理好的链接，去重用的钥匙，要告诉用户的话）。"""
    m = re.search(r"https?://[^\s<>\"'，。；、）)]+", raw or ""); say = []
    if not m: raise Stop("没看到 http 开头的链接")
    url = m.group(0); u = urllib.parse.urlsplit(url); host = (u.hostname or "").lower()
    if host in SHORT or (host.endswith("tiktok.com") and u.path.startswith("/t/")):
        try: url = fetch(url, 1)[0]; u = urllib.parse.urlsplit(url); host = (u.hostname or "").lower()
        except (OSError, ValueError): say.append("短链接这会儿打不开，先按原样记下。最好换成完整链接，不然认不出重复")
    q = urllib.parse.parse_qs(u.query)
    if host.endswith("tiktok.com"):
        v = re.search(r"/(@[\w.\-]+)?/?(?:video|photo)/(\d{15,})", u.path)
        if v: return f"https://www.tiktok.com/{v.group(1) or '@'}/video/{v.group(2)}", "tiktok:" + v.group(2), say
    if host.endswith("kalodata.com") and re.fullmatch(r"\d{15,}", (q.get("id") or [""])[0]):
        i = q["id"][0]; return f"https://www.tiktok.com/@/video/{i}", "tiktok:" + i, say
    if host.endswith(("youtube.com", "youtu.be")):
        i = (q.get("v") or [""])[0] or u.path.rstrip("/").split("/")[-1]
        return url, "youtube:" + i, say
    return url, "url:" + re.sub(r"^www\.", "", host) + u.path.rstrip("/"), say
def about(url):
    """TikTok 官方的公开查询，只有标题和作者。它有时两样都不给，作者就从链接里的 @账号 取。"""
    if "tiktok.com" not in url: return {}
    at = re.search(r"/@([\w.\-]+)/", url); own = {"author": "@" + at.group(1)} if at else {}
    try: d = json.loads(fetch("https://www.tiktok.com/oembed?url=" + urllib.parse.quote(url, safe=""))[1])
    except (OSError, ValueError): return own
    return {**own, **{k: str(d[s])[:500] for k, s in (("title", "title"), ("author", "author_name")) if d.get(s)}}


# ---------- 认文件 ----------
def sha_of(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()
def read_text(p):
    b = Path(p).read_bytes()
    for e in ("utf-8-sig", "utf-16" if b[:2] in (b"\xff\xfe", b"\xfe\xff") else "gb18030"):
        try: return b.decode(e)
        except UnicodeDecodeError: pass
    raise Stop(f"{p} 的文字编码认不出来，另存为 UTF-8 再试")
def plain_script(text):
    """去掉字幕文件里的序号、时间和重复行，只留说的话。"""
    out = []
    for l in text.replace("\r", "").split("\n"):
        l = re.sub(r"<[^>]+>", "", l).strip()
        if not l or l.startswith(("WEBVTT", "Kind:", "Language:", "NOTE")) or "-->" in l or re.fullmatch(r"\d+", l): continue
        if not out or out[-1] != l: out.append(l)
    return "\n".join(out)
def words(t): return re.findall(r"[a-z0-9']+|[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7af]", t.lower().replace("’", "'"))
def existing(p, kinds, what):
    p = Path(p).expanduser()
    if not p.is_file(): raise Stop(f"找不到{what} {p}")
    if p.suffix.lower() not in kinds: raise Stop(f"{what}要是 {'、'.join(kinds)}，这个是 {p.suffix or '没有后缀'}")
    return p.resolve()
def look(video, folder):
    """开头 3 秒 6 张、全片 12 张，各拼成一张图。"""
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")): raise Stop("看视频要用 FFmpeg，运行 python3 start.py setup 自动装")
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type", "-of", "json", str(video)], capture_output=True, text=True, timeout=60)
    try: d = json.loads(r.stdout); sec = float(d["format"]["duration"]); kinds = {s["codec_type"] for s in d["streams"]}
    except (ValueError, KeyError): raise Stop(f"{video} 打不开，可能没下载完整") from None
    if "video" not in kinds: raise Stop("这个文件里没有画面")
    if sec > 900: raise Stop("超过 15 分钟，不像短视频。先截出要参考的那一段")
    out = {"seconds": round(sec, 1), "sound": "audio" in kinds}
    for name, times, cols in (("开头", [min(x, max(0, sec - .1)) for x in (0, .5, 1, 1.5, 2, 3)], 6), ("全片", [sec * (i + .5) / 12 for i in range(12)], 6)):
        with tempfile.TemporaryDirectory() as td:
            for i, t in enumerate(times):
                subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-vf", "scale=270:480:force_original_aspect_ratio=decrease,pad=270:480:(ow-iw)/2:(oh-ih)/2", f"{td}/{i:02d}.jpg"], check=True, timeout=90)
            n = len(list(Path(td).glob("*.jpg")))
            if not n: raise Stop(f"{video} 取不出画面")
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", f"{td}/%02d.jpg", "-frames:v", "1", "-vf", f"tile={cols}x{-(-n // cols)}", str(folder / f"{name}.jpg")], check=True, timeout=60)
        out[name] = [round(t, 1) for t in times]
    return out


# ---------- 进度 ----------
def state(c):
    a = c.get("analysis")
    if a and a["verdict"] == "不用": return "不用"
    if c.get("scripts"): return "写过稿"
    if a: return "拆好了" if a["verdict"] == "用" else "待定"
    return "待拆解" if any(c.get(k) for k in ("video", "script", "images")) else "只有链接"
def next_step(c):
    s = state(c); i = c["id"]
    if s == "只有链接": return f"还不知道画面和台词。能打开网页就去看；打不开，请用户把视频存下来（add --to {i} --video）或贴台词（add --to {i} --text）"
    if s == "待拆解":
        if c.get("video") and not c.get("script"): return f"看图。画面上有字幕就抄下来（add --to {i} --text），没有就 transcribe {i}。然后拆解：save {i} --json"
        return f"拆解：save {i} --json"
    if s == "待定": return "把拿不准的地方问用户，再重新 save"
    if s == "拆好了": return "给用户看拆解，同意后用 script-write 写稿"
    if s == "写过稿": return "登记成片时带上 --reference " + i
    return "已判断不用，不用管"
def unseen(c):
    out = []
    if not c.get("video") and not c.get("images"): out.append("画面")
    if not c.get("script"): out.append("台词")
    return out
def line(c):
    p = (c.get("analysis") or {}).get("product")
    return f"{c['id']}　{state(c)}　{(c.get('title') or c.get('note') or (c.get('script') or '').split(chr(10))[0] or (c.get('link') or '').replace('https://www.tiktok.com/', '') or Path(c.get('video') or '').name or '截图')[:40]}" + (f"　配 {p}" if p else "")


# ---------- 命令 ----------
def find(keys): return next((c for c in cards() if set(keys) & set(c["keys"])), None)
def collect(link=None, video=None, script=None, images=(), note=None, to=None, data=None, online=True):
    """收一条。返回（卡片，是不是新的，要说的话）。文件都检查过才写。"""
    say, keys, got = [], [], {}
    if link: got["link"], k, say = clean_link(link); keys.append(k)
    if video: got["video"] = str(video); keys.append("sha:" + sha_of(video))
    if script:
        if len(words(script)) < 3: raise Stop("台词太短，看不出内容")
        got["script"] = script; keys.append("text:" + hashlib.sha256(" ".join(words(script)).encode()).hexdigest())
    pics = [(p, sha_of(p)) for p in images]; keys += ["sha:" + s for _, s in pics]
    if not keys: raise Stop("还没给东西。链接、视频、台词、截图给一样就行")
    old = find(keys)
    if to:
        c = load(to)
        if old and old["id"] != to: raise Stop(f"这个已经收在 {old['id']} 里了，不能再并进 {to}")
    else: c = old
    new = c is None
    if new:
        rid = "R" + hashlib.sha256(keys[0].encode()).hexdigest()[:8]
        c = {"id": rid, "at": dt.datetime.now().isoformat(timespec="seconds"), "keys": []}
    folder = store() / c["id"]; made = not folder.exists(); folder.mkdir(parents=True, exist_ok=True)
    try:
        if video and c.get("video") != str(video): got["look"] = look(video, folder)
        for p, s in pics:
            d = folder / f"图-{s[:10]}{p.suffix.lower()}"
            if not d.exists(): shutil.copyfile(p, d)
            if d.name not in c.setdefault("images", []): c["images"].append(d.name)
        if link and online and not c.get("title"):
            info = about(got["link"]); got.update(info)
            if not info.get("title") and "tiktok.com" in got["link"]: say.append("没查到标题（TikTok 没给，或网络不通），不影响继续")
        changed = [k for k in ("link", "video", "script") if got.get(k) and c.get(k) and c[k] != got[k]]
        if c.get("analysis") and not new and any(got.get(k) and c.get(k) != got[k] for k in ("video", "script")): say.append("内容变了，之前的拆解要重看一遍")
        if "script" in changed and not to: got.pop("script")
        c.update(got); c["keys"] = list(dict.fromkeys(c["keys"] + keys))
        if note: c["note"] = (c.get("note", "") + "\n" + note).strip() if note not in c.get("note", "") else c["note"]
        if data: c["data"] = {**c.get("data", {}), **data}
        write(c)
    except BaseException:
        if new and made: shutil.rmtree(folder, ignore_errors=True)
        raise
    return c, new, say
def cmd_add(a):
    if a.table:
        if any((a.link, a.video, a.script, a.text, a.image, a.to)): raise Stop("榜单表格单独收，不要和别的一起")
        t = Path(a.table).expanduser()
        if t.suffix.lower() in (".xlsx", ".xls", ".numbers"): raise Stop("先在表格软件里另存为 CSV，再给我")
        t = existing(t, (".csv", ".tsv", ".txt"), "榜单表格"); text = read_text(t); head = text.split("\n")[0]
        rows = list(csv.DictReader(io.StringIO(text), delimiter=max(",\t;", key=head.count))); n = dup = 0; skip = []
        for i, r in enumerate(rows, 2):
            cells = {str(k).strip(): str(v).strip() for k, v in r.items() if k and v and not isinstance(v, list)}
            url = next((v for v in cells.values() if re.search(r"https?://\S*(tiktok|kalodata|douyin|youtu|instagram)\S*/\S*(video|reel|shorts|watch|/t/|detail|\w{6,})", v)), None)
            if not url: skip.append(i); continue
            try: c, new, _ = collect(link=url, note=a.note, data=cells, online=False)
            except Stop: skip.append(i); continue
            n += new; dup += not new
        print(f"表里 {len(rows)} 行：新收 {n} 条，之前收过 {dup} 条" + (f"，没有视频链接的 {len(skip)} 行（第 {'、'.join(map(str, skip[:10]))} 行{'…' if len(skip) > 10 else ''}）" if skip else ""))
        if n + dup: print("下一步：list 看名单，按成交数据和产品挑几条，给用户点头再拆")
        return 0 if n + dup else 1
    if a.script and a.text: raise Stop("--script 和 --text 给一个就行")
    script = plain_script(read_text(existing(a.script, (".txt", ".srt", ".vtt", ".md"), "台词文件")) if a.script else a.text or "")
    c, new, say = collect(a.link, existing(a.video, VIDEO, "视频") if a.video else None, script or None, [existing(x, IMAGE, "截图") for x in a.image or []], a.note, a.to)
    print(("✓ 收下了 " if new else "✓ 并进了 " if a.to else "这条之前收过，补上了新给的内容 ") + line(c))
    for x in say: print("注意：" + x)
    if unseen(c): print("还不知道：" + "、".join(unseen(c)))
    print("下一步：" + next_step(c)); return 0
def cmd_transcribe(a):
    c = load(a.id)
    if not c.get("video"): raise Stop(f"{a.id} 还没有视频文件，先 add --to {a.id} --video")
    v = Path(c["video"])
    if not v.is_file(): raise Stop(f"视频不在原来的位置了：{v}")
    if not (c.get("look") or {}).get("sound", True): raise Stop("这条视频没有声音，直接看画面和字幕")
    tool = next((t for t in ("mlx_whisper", "whisper") if shutil.which(t)), None)
    if not tool:
        raise Stop("电脑上没有转文字的工具（Whisper，免费，在本机运行，要下载 1 GB 左右）。用户同意就运行 python3 start.py choose transcribe=whisper，再运行 python3 start.py setup。不想装就让用户贴台词")
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "a.wav"; subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(v), "-vn", "-ac", "1", "-ar", "16000", str(wav)], check=True, timeout=180)
        cmd = [tool, str(wav)] + (["--output-dir", td, "--output-format", "json", "--model", "mlx-community/whisper-small-mlx"] if tool == "mlx_whisper" else ["--output_dir", td, "--output_format", "json", "--model", "small"])
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800); f = Path(td) / "a.json"
        if r.returncode or not f.is_file(): raise Stop("转文字没成功：" + (r.stderr.strip().splitlines() or ["没有说原因"])[-1][:200] + "。多半是模型没下载下来，换个网络再试，或者让用户贴台词")
        d = json.loads(f.read_text(encoding="utf-8"))
    seg = [{"at": round(float(s["start"]), 1), "text": s["text"].strip()} for s in d.get("segments", []) if s.get("text", "").strip()]
    text = "\n".join(s["text"] for s in seg) or str(d.get("text", "")).strip()
    if len(words(text)) < 3: raise Stop("没听出说话，可能只有音乐。直接看画面和字幕")
    c.update(script=text, lines=seg, script_from="机器转写，可能有错字"); write(c)
    print(f"✓ 转好了（机器转写，品牌名和数字要核对）\n{text}\n下一步：{next_step(c)}"); return 0
def cmd_save(a):
    c = load(a.id)
    if state(c) == "只有链接": raise Stop("只有链接，没看过画面也没有台词，不能拆。" + next_step(c))
    try: d = json.loads(read_text(existing(a.json, (".json",), "拆解文件")))
    except ValueError as e: raise Stop(f"拆解文件格式有误：{e}") from None
    if not isinstance(d, dict): raise Stop("拆解文件要是一个 JSON 对象")
    miss = ["verdict", "why"] if d.get("verdict") == "不用" else NEED
    miss = [k for k in miss if not d.get(k)]
    if miss: raise Stop("这几项还没写：" + "、".join(miss))
    if d["verdict"] not in ("用", "不用", "待定"): raise Stop("verdict 只能填：用、不用、待定")
    have = products()
    if d.get("product") and have is not None and d["product"] not in have: raise Stop(f"没有产品 {d['product']}，可选：{'、'.join(f'{k}（{v}）' for k, v in have.items())}")
    gone = [w for w in unseen(c) if not any(w in str(x) for x in d.get("unknown") or [])]
    if gone and d["verdict"] != "不用": raise Stop(f"{'、'.join(gone)}没看到，要在 unknown 里写明，例如「{gone[0]}未知」。不要写成看过")
    c["analysis"] = {k: d.get(k) for k in NEED + ["product", "unknown"]}; write(c)
    print(f"✓ 存好了 {line(c)}\n下一步：{next_step(c)}"); return 0
def cmd_show(a):
    c = load(a.id); d = store() / c["id"]; print(line(c))
    for k, n in (("link", "链接"), ("author", "作者"), ("title", "标题"), ("note", "用户说"), ("video", "视频"), ("script_from", "台词来源")):
        if c.get(k): print(f"{n}：{c[k]}")
    if c.get("data"): print("榜单数据：" + "；".join(f"{k} {v}" for k, v in list(c["data"].items())[:15] if not v.startswith("http")))
    if c.get("look"):
        l = c["look"]; print(f"时长：{l['seconds']} 秒\n看图：{d / '开头.jpg'}（从左到右 {'、'.join(map(str, l['开头']))} 秒）\n看图：{d / '全片.jpg'}（{'、'.join(map(str, l['全片']))} 秒）")
    for x in c.get("images", []): print(f"看图：{d / x}")
    if c.get("lines"): print("台词：\n" + "\n".join(f"  {s['at']}s  {s['text']}" for s in c["lines"]))
    elif c.get("script"): print("台词：\n  " + c["script"].replace("\n", "\n  "))
    if unseen(c): print("还不知道：" + "、".join(unseen(c)))
    for s in c.get("scripts", []): print(f"写过的稿：{s['file']}（{s['at']}）")
    x = c.get("analysis")
    if x and x["verdict"] == "用":
        print("\n==== 交给写稿 ====\n台词文件第二行：# 参考: " + " ".join(filter(None, [c["id"], c.get("link")])))
        print("产品：" + (x["product"] or "还没定，先问用户"))
        for k, n in (("buy_reason", "为什么有人买"), ("opening", "开头"), ("structure", "顺序"), ("proof", "靠什么让人信"), ("borrow", "可以借"), ("avoid", "不能搬"), ("unknown", "未知")):
            v = x.get(k)
            if v: print(f"{n}：" + (" → " if k == "structure" else "；").join(map(str, v)) if isinstance(v, list) else f"{n}：{v}")
        print("产品事实只认产品卡，参考里的功能、数字、价格都不带过来。")
    elif x: print(f"判断：{x['verdict']}，{x['why']}")
    print("\n下一步：" + next_step(c)); return 0
def copied(ref, new, n=7):
    """两边连着 n 个词（中文按字）都一样的片段。"""
    a, b = words(ref), words(new); seen = {tuple(a[i:i + n]) for i in range(len(a) - n + 1)}; out = []; i = 0
    while i <= len(b) - n:
        if tuple(b[i:i + n]) in seen:
            j = i + n
            while j < len(b) and tuple(b[j - n + 1:j + 1]) in seen: j += 1
            s = b[i:j]; out.append(("" if re.match(r"[^\x00-\x7f]", s[0]) else " ").join(s)); i = j
        else: i += 1
    return out
def cmd_used(a):
    c = load(a.id); f = existing(a.script, (".txt", ".md"), "台词文件")
    if not c.get("analysis") or c["analysis"]["verdict"] != "用": raise Stop(f"{a.id} 还没拆好，或判断为不用")
    text = "\n".join(l for l in read_text(f).splitlines() if not l.strip().startswith("#"))
    if len(words(text)) < 3: raise Stop("台词文件是空的")
    if c.get("script"):
        hit = copied(c["script"], text)
        if hit: print("✗ 和参考连着一样的句子，要改成自己的说法：\n" + "\n".join("  " + x for x in hit)); return 1
        print("✓ 没有整句照抄")
    else: print("注意：没有参考的台词，查不了有没有照抄，请人看一眼")
    s = hashlib.sha256(text.encode()).hexdigest(); c["scripts"] = [x for x in c.get("scripts", []) if x["file"] != str(f)] + [{"file": str(f), "sha256": s, "at": dt.date.today().isoformat()}]; write(c)
    print(f"✓ 记下了：{c['id']} 写过 {len(c['scripts'])} 版稿\n下一步：用户选定一版 → 配音 → 配镜头 → 剪辑。登记成片时带上 --reference {c['id']}"); return 0
def cmd_list(a):
    cs = cards(); keep = [c for c in cs if a.all or state(c) != "不用"]
    if not keep: print("还没有收过爆款。把链接、视频、台词、截图或榜单表格给我就行。"); return 0
    for s in ("拆好了", "待拆解", "待定", "只有链接", "写过稿", "不用"):
        g = [c for c in keep if state(c) == s]
        for c in g[-30:]:
            d = c.get("data") or {}; m = [f"{k} {v}" for k, v in d.items() if re.search(r"成交|销量|销售|GMV|revenue|sales|sold|播放|views", k, re.I)][:3]; print(line(c) + ("　" + "，".join(m) if m else ""))
        if len(g) > 30: print(f"  「{s}」还有 {len(g) - 30} 条更早的没列")
    if len(keep) < len(cs): print(f"另有 {len(cs) - len(keep)} 条判断不用，加 --all 看")
    return 0


def main(argv=None):
    for f in (sys.stdout, sys.stderr):
        if hasattr(f, "reconfigure"): f.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); s = p.add_subparsers(dest="cmd", required=True)
    q = s.add_parser("add"); q.set_defaults(fn=cmd_add); q.add_argument("--image", nargs="+")
    for x in ("--link", "--video", "--script", "--text", "--note", "--to", "--table"): q.add_argument(x)
    for n, fn in (("transcribe", cmd_transcribe), ("save", cmd_save), ("show", cmd_show), ("used", cmd_used)):
        q = s.add_parser(n); q.set_defaults(fn=fn); q.add_argument("id")
        if n == "save": q.add_argument("--json", required=True)
        if n == "used": q.add_argument("--script", required=True)
    q = s.add_parser("list"); q.set_defaults(fn=cmd_list); q.add_argument("--all", action="store_true")
    a = p.parse_args(argv)
    try: return a.fn(a)
    except Stop as e: print(f"停：{e}", file=sys.stderr); return 2
    except subprocess.SubprocessError: print("停：处理视频时出错，文件可能不完整。重新存一份再试", file=sys.stderr); return 2
if __name__ == "__main__": sys.exit(main())
