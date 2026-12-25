#!/usr/bin/env python3
"""成片以前的几步，照公司记录表的规矩填：建稿 → 查镜头 → 配音 → 交给剪辑。只有资料夹的 config.json 里写了 flow 才用得到。
每一步先检查这一行现在能不能这样改，不加 --write 只预览，写完再读一遍核对。剪好以后用 daily.py register，发布用 crew-publish。

  flow.py check                                  只读：这张表的列和选项够不够用
  flow.py list [--step 步骤] [--limit 10]         只读：每一步有哪些稿，下一步该做什么，哪些不能动
  flow.py show <编号>                             只读：这条稿现在怎样、下一步用哪条命令
  flow.py pull <编号> --out <文件夹>               只读：把台词、画面提示、配音存到自己电脑，给剪辑用
  flow.py script <稿子.json> [--number 编号] [--rewrite 原因] [--write]   新建一条稿，或填进已有的空稿行
  flow.py take <编号> [--write]                   拿一条已经写好、还没往下做的稿来做
  flow.py shots <编号> --ok | --missing "甲；乙" [--write]               镜头够不够
  flow.py voice <编号> --audio 配音.mp3 --by "声音名" [--replace] [--write]   交配音
  flow.py voice <编号> --keep [--write]            已有的配音听过、和现在的台词一致，直接用
"""
import argparse, datetime as dt, hashlib, json, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily as D
P, Stop, flat, num, words = D.P, D.Stop, D.flat, D.num, D.words

TEXT = ["中文对照", "画面提示", "内容主题", "切入点", "用户痛点", "转化逻辑"]          # 建稿时必填
MORE = ["标题", "改写角度", "参考视频", "原稿转写", "备注"]                          # 有就填
KINDS = {**{k: "text" for k in TEXT + MORE + ["脚本编号", "英语脚本", "脚本审核记录", "镜头检查", "配音说明", "异常原因"]},
         "主记录": "checkbox", "当前步骤": "select", "脚本产品": "select", "素材状态": "select", "配音文件": "attachment"}
STEPS = ["脚本复制", "待配音", "待剪辑"]
READ = ["脚本编号", "主记录", "当前步骤", "脚本产品", "产品", "商品链接", "英语脚本", "异常原因", "镜头检查", "素材状态", "配音文件", "配音说明", "成片文件", "画面提示", "内容主题", "标题", "备注"]
OK, MISS, REDO = "素材齐全", "缺镜头", "重新配音"

def conf():
    f = P.cfg().get("flow")
    if not f: raise Stop("资料夹里没有配置 flow，成片以前的步骤不写进记录表。直接写稿、剪辑，剪好用 daily.py register 登记")
    return f
def sha(t): return hashlib.sha256(t.encode("utf-8")).hexdigest()
def step(r): return flat(r.get("当前步骤"))
def mark(): return f"{D.TRIAL}：{P.local().get('name') or '本人'} 在做" if D.trial_on() else ""   # 旧的自动流程还在跑时，有这个标记它就不会碰这一行
def why_of(r):
    """「异常原因」里除了自己的标记和缺镜头，还有没有别的。"""
    t = flat(r.get("异常原因")).strip(); return "" if t.startswith((D.TRIAL, MISS + "：")) else t
def note_of(missing=""): return "｜".join(x for x in (mark(), f"{MISS}：{missing}" if missing else "") if x) or None
def files(r): return [x for x in r.get("配音文件") or [] if isinstance(x, dict)] if isinstance(r.get("配音文件"), list) else []
def redo(r):
    """稿子写着要重配，或配音以后台词又改过（改稿时在「配音说明」最后记了一行）。"""
    return REDO in flat(r.get("画面提示")) + flat(r.get("备注")) + (flat(r.get("配音说明")).strip().splitlines() or [""])[-1]
def shots_ok(r):
    m = re.match(OK + r"｜[\d-]+｜正文SHA256 ([0-9a-f]{64})", flat(r.get("镜头检查")).strip()); return bool(m) and m.group(1) == sha(flat(r.get("英语脚本")))
def need_name():
    if not P.local().get("name") and P.table_kind() != "local": raise Stop("先运行 crew-publish 的 publish.py config --name 你的名字（记在表里，方便别人知道是谁写的）")

def problems():
    conf()
    if P.table_kind() == "local": return []
    fields, bad = P.FT.read_fields(P), []
    for k, kind in KINDS.items():
        x = fields.get(P.col(k))
        if not x: bad.append(f"缺「{P.col(k)}」列"); continue
        if x["type"] != kind and not (kind == "attachment" and P.table_kind() != "feishu"): bad.append(f"「{P.col(k)}」是 {x['type']}，要 {kind}")
        want = {"当前步骤": STEPS, "素材状态": ["可剪", MISS], "脚本产品": list(D.names().values())}.get(k)
        if want and x["type"] == "select":
            have = [o.get("name") for o in x.get("options") or (P.lark_json("+field-get", "--field-id", P.col(k)).get("field") or {}).get("options") or []]
            miss = [P.shown(k, w) for w in want if P.shown(k, w) not in have]
            if miss: bad.append(f"「{P.col(k)}」缺选项 {'、'.join(miss)}")
    return bad
def require():
    b = problems()
    if b: raise Stop(f"{P.T()}和资料夹里写的不一样，什么都没写：" + "；".join(b) + "。不要自己改表，先核对 config.json")
def find(no, *extra):
    hit = D.find_masters(P.load_rows(READ + list(extra)), no)
    if len(hit) != 1: raise Stop(f"编号 {no} 的主记录有 {len(hit)} 行，应该正好 1 行")
    return hit[0]
def movable(r, no, *steps):
    if step(r) not in steps: raise Stop(f"{no} 现在是「{P.shown('当前步骤', step(r)) or '空'}」，这一步只接「{'」「'.join(P.shown('当前步骤', s) for s in steps)}」。没有写")
    if why_of(r): raise Stop(f"{no} 的「异常原因」写着：{why_of(r)[:120]}。先弄清楚再动，没有写")
def product(r):
    k, why = P.product_kind(r, P.cfg())
    if not k: raise Stop(f"认不出 {num(r.get('脚本编号'))} 是哪个产品：{why or flat(r.get('脚本产品'))}")
    return k
def save(rid, payload, no):
    """写之前再读一次步骤，防止和别人撞；写完逐列核对。"""
    b = P.get(rid, "当前步骤", "异常原因", "英语脚本") if rid else None
    if b and save.seen and (step(b), flat(b.get("异常原因")), flat(b.get("英语脚本"))) != save.seen: raise Stop(f"{no} 刚刚被别人改过，没有写。重新看一遍再决定")
    try: rid = P.put(rid, payload)
    except (Stop, subprocess.TimeoutExpired) as e:   # 没收到回执不等于没写进去：读一遍再下结论，绝不直接重写
        time.sleep(3)
        if not rid:
            hit = [r for r in D.find_masters(P.load_rows(["脚本编号", "主记录", "英语脚本"]), no) if flat(r.get("英语脚本")) == payload["英语脚本"]]
            if len(hit) != 1: raise Stop(f"{e} 刚查了表：找到 {len(hit)} 行 {no}。{'没有写进去，可以再跑一次' if not hit else '到表里看一眼，不要重跑'}") from None
            rid = hit[0]["record_id"]
        elif any(flat(v).strip() != flat(payload[k]).strip() for k, v in P.get(rid, *payload).items() if k in payload): raise Stop(f"{e} 刚查了 {no}：没有写进去，或只写了一部分。先运行 show {no} 看一眼，再决定要不要重跑") from None
        print("飞书没给回执，已经重新读了一遍：写进去了。")
    want = {k: v for k, v in payload.items() if v is not None}; gone = [k for k, v in payload.items() if v is None]
    D.read_back(rid, want)
    if gone and any(flat(v).strip() for k, v in P.get(rid, *gone).items() if k in gone): raise Stop(f"{no} 有列没清空：{'、'.join(gone)}。到{P.T()}看一眼")
    return rid
save.seen = None
def seen(r): save.seen = (step(r), flat(r.get("异常原因")), flat(r.get("英语脚本")))
def preview(a, lines, payload):
    print("\n".join(lines) + "\n\n要写的列：")
    for k, v in payload.items(): t = "清空" if v is None else "是" if v is True else re.sub(r"\s+", " ", flat([P.shown(k, x) for x in v]) if isinstance(v, list) else flat(v)); print(f"  {P.col(k)}：{t[:160]}{'…' if len(t) > 160 else ''}")
    if not a.write: print("\n以上是预览，还没有写。用户说可以，再加 --write。")
    return a.write


# ---------- 建稿 ----------
def banned(en, prod):
    b = conf().get("script_block") or {}; return [f"台词里有不能说的：{m.group(0)}（{w}）" for p, w in b.get("*", []) + b.get(prod, []) for m in [re.search(p, en, re.I)] if m]
def clean(r, no):
    b = banned(flat(r.get("英语脚本")), product(r))
    if b: raise Stop(f"{no} 不能直接用，" + "；".join(b) + f"。先改稿：flow.py script 稿子.json --number {no} --rewrite 原因")
def check_script(d, prod, rows, rid=None):
    f, c, bad = conf(), P.cfg(), []; en = str(d.get("英语脚本") or "").strip()
    if not en: raise Stop("稿子里没有「英语脚本」")
    if re.search(r"[\u4e00-\u9fff]", en): bad.append("英语脚本里有中文")
    bad += [f"「{k}」没写" for k in TEXT if not str(d.get(k) or "").strip()]
    lo, hi = f.get("voice_seconds", [15, 60]); sec = len(words(en)) / 2.8   # 约 170 词/分
    if not lo * 0.85 <= sec <= hi * 1.1: bad.append(f"台词念出来大约 {sec:.0f} 秒，要在 {lo} 到 {hi} 秒之间")
    pat = (f.get("theme_pattern") or {}).get(prod)
    if pat and d.get("内容主题") and not re.search(pat, str(d["内容主题"])): bad.append(f"「内容主题」的写法不对。{f.get('theme_help', '')}")
    bad += banned(en, prod)
    for r in rows:
        if P.is_master(r) and r["record_id"] != rid and words(flat(r.get("英语脚本"))) == words(en): bad.append(f"和编号 {num(r.get('脚本编号'))} 的台词一样"); break
    if bad: raise Stop("这条稿还不能写进表里：\n  " + "\n  ".join(bad))
    return en
def review(old, rid, en, before, reason):
    """「脚本审核记录」是一个 JSON 列表，每改一版接一条，旧的不动。"""
    try: log = json.loads(flat(old) or "[]"); log = log if isinstance(log, list) else [log]
    except ValueError: raise Stop("「脚本审核记录」读不懂，没有写") from None
    log.append({"record_id": rid, "script_sha256": sha(en), "parent_sha": sha(before) if before else None, "reason": reason, "observed_at": P.now_bj().isoformat(timespec="seconds"),
                "decision": "approved", "review_type": "reelcrew", "approval_source": P.local().get("name") or "本人"})
    return json.dumps(log, ensure_ascii=False)
def cmd_script(a):
    d = json.loads(Path(a.file).expanduser().read_text(encoding="utf-8")); rows = P.load_rows(READ + ["脚本审核记录"]); c = P.cfg(); r = None
    if a.number:
        hit = D.find_masters(rows, a.number)
        if len(hit) != 1: raise Stop(f"编号 {a.number} 的主记录有 {len(hit)} 行，应该正好 1 行")
        r = hit[0]; prod = product(r); movable(r, a.number, *STEPS); seen(r)
        if d.get("product") and d["product"] != prod: raise Stop(f"{a.number} 在表里是「{D.names()[prod]}」，稿子写的是 {d['product']}")
    else:
        prod = d.get("product")
        if prod not in c["products"]: raise Stop(f"稿子里要写 product，可选：{'、'.join(c['products'])}")
        if prod not in conf().get("products", [prod]): raise Stop(f"「{D.names()[prod]}」现在不写新稿")
    before = flat(r.get("英语脚本")).strip() if r else ""
    en = check_script(d, prod, rows, r and r["record_id"]); same = bool(before) and before == en
    if before and not same and not a.rewrite: raise Stop(f"{a.number} 已经有台词了，不会盖掉。只改画面提示，就让台词一字不动；真要重写，加 --rewrite 原因")
    no = a.number or number_for(rows)
    p = {k: str(d[k]).strip() for k in TEXT + MORE if str(d.get(k) or "").strip() and not (r and k in ("标题", "备注"))}
    if r and str(d.get("备注") or "").strip() and str(d["备注"]).strip() not in flat(r.get("备注")): p["备注"] = str(d["备注"]).strip() + "\n" + flat(r.get("备注"))
    miss = re.search(MISS + "：.*", flat(r.get("异常原因"))) if r else None
    if not r: p.update({"脚本编号": no, "主记录": True, "脚本产品": [D.names()[prod]]}); p.setdefault("标题", f"{D.names()[prod]}｜{str(d['切入点']).strip()[:40]}")
    if not same: p["英语脚本"] = en
    if same and step(r) == "待剪辑": pass   # 台词没动、只换镜头：已配好的音还能用，留在待剪辑
    else: p["当前步骤"] = ["待配音"]
    p["镜头检查"] = None; p["素材状态"] = None
    if before and not same and files(r): p["配音说明"] = "\n".join(x for x in (flat(r.get("配音说明")).strip(), f"【ReelCrew {P.now_bj():%Y-%m-%d}】台词改过，要{REDO}。") if x)
    if r is None or miss or mark(): p["异常原因"] = note_of()
    if r is None and not mark(): p.pop("异常原因")
    head = [f"编号：{no}（{'已有的行' if r else '新建一行'}）", f"产品：{D.names()[prod]}", f"台词约 {len(words(en)) / 2.8:.0f} 秒：{en}"]
    if before and not same: head.append("旧台词会先存一份在这台电脑上。" + ("这一行已有配音，台词变了要重配。" if files(r) else ""))
    if not preview(a, head, p): return 0
    need_name(); require()
    if before and not same: f = P.HOME / "versions" / r["record_id"] / f"{sha(flat(r.get('英语脚本')))}.txt"; f.parent.mkdir(parents=True, exist_ok=True); f.write_text(flat(r.get("英语脚本")), encoding="utf-8")
    if r: p["脚本审核记录"] = review(r.get("脚本审核记录"), r["record_id"], en, before, f"rewrite:{a.rewrite}" if before and not same else "shots-rewrite" if same else "new")
    rid = save(r and r["record_id"], {k: v for k, v in p.items() if r or v is not None}, no)
    if not r:
        if len(D.find_masters(P.load_rows(["脚本编号", "主记录"]), no)) > 1:
            P.put_check(rid, {"异常原因": f"编号 {no} 和别人同时占用，要改号"}); raise Stop(f"编号 {no} 刚好被别人同时占用，这一行已标在「异常原因」里。换个号再建")
        P.put_check(rid, {"脚本审核记录": review("", rid, en, "", "new")})
    print(f"\n✓ 写好了：{no}。下一步：给每句找镜头，然后 flow.py shots {no} --ok 或 --missing")
def number_for(rows):
    base = int(conf().get("number_from") or 101); d8 = P.now_bj().strftime("%Y%m%d")
    used = [int(n[-3:]) for n in (num(r.get("脚本编号")) for r in rows) if re.fullmatch(d8 + r"\d{3}", n)]; n = max([x for x in used if x >= base], default=base - 1) + 1
    if n > 999: raise Stop("今天的编号用完了")
    return f"{d8}{n}"


# ---------- 拿稿、镜头、配音 ----------
def cmd_take(a):
    r = find(a.number); movable(r, a.number, *STEPS); seen(r)
    if not flat(r.get("英语脚本")).strip(): raise Stop(f"{a.number} 还是空稿，先写稿：flow.py script 稿子.json --number {a.number}")
    clean(r, a.number)
    if MISS + "：" in flat(r.get("异常原因")): raise Stop(f"{a.number} 上次查过，{flat(r['异常原因'])}。先换画面提示：flow.py script 稿子.json --number {a.number}；拍到了就用 flow.py shots {a.number} --ok")
    p = {}
    if step(r) == "脚本复制": p["当前步骤"] = ["待配音"]
    if mark() and flat(r.get("异常原因")) != mark(): p["异常原因"] = mark()
    if not p: print(f"{a.number} 已经在「{P.shown('当前步骤', step(r))}」，不用改。下一步：{after(r)}"); return 0
    if preview(a, [f"拿 {a.number} 来做：{flat(r.get('标题')) or flat(r.get('内容主题'))}", f"台词：{flat(r.get('英语脚本'))}"], p):
        need_name(); require(); save(r["record_id"], p, a.number); print(f"\n✓ 拿到了。下一步：{after({**r, **p})}")
def cmd_shots(a):
    r = find(a.number); movable(r, a.number, *STEPS); seen(r); en = flat(r.get("英语脚本"))
    if not en.strip(): raise Stop(f"{a.number} 还没有台词")
    if a.missing:
        m = "；".join(x.strip() for x in re.split(r"[;；]", a.missing) if x.strip()); p = {"镜头检查": f"{MISS}：{m}", "素材状态": [MISS], "异常原因": note_of(m)}
        if step(r) == "待配音": p["当前步骤"] = ["脚本复制"]   # 没配音的退回去改稿；配过音的留在待剪辑等镜头
    else:
        p = {"镜头检查": f"{OK}｜{P.now_bj():%Y-%m-%d}｜正文SHA256 {sha(en)}", "素材状态": ["可剪"] if step(r) == "待剪辑" else None}
        if step(r) == "脚本复制": p["当前步骤"] = ["待配音"]
        if flat(r.get("异常原因")).strip() or mark(): p["异常原因"] = note_of()
    if preview(a, [f"{a.number}：" + (f"缺镜头：{m}" if a.missing else "每一句都找到镜头了")], p):
        need_name(); require(); save(r["record_id"], p, a.number); print(f"\n✓ 写好了。下一步：{after({**r, **p})}")
def seconds(f):
    exe = shutil.which("ffprobe") or next((str(x) for x in (Path.home() / ".local/share/clipmind/bin").glob("ffprobe*")), None)
    if not exe: raise Stop("没找到 ffprobe。运行 python3 start.py setup 自动装")
    r = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)], capture_output=True, text=True)
    try: return float(r.stdout.strip())
    except ValueError: raise Stop(f"这个音频打不开：{f}") from None
def attach(rid, f):
    r = P.lark("+record-upload-attachment", "--record-id", rid, "--field-id", P.col("配音文件"), "--file", "./" + f.name, cwd=str(f.parent))
    if r.returncode: raise Stop("配音没有传上去：" + P.said(r))
def token(x): return x.get("file_token") or x.get("token") or ""
def fetch(rid, x, out):
    r = P.lark("+record-download-attachment", "--record-id", rid, "--file-token", token(x), "--output", "./" + out.name, "--overwrite", cwd=str(out.parent))
    if r.returncode or not out.is_file(): raise Stop("配音下载不下来：" + P.said(r))
    return out
def cmd_voice(a):
    r = find(a.number); no = a.number; movable(r, no, "待配音"); seen(r); old = files(r); lo, hi = conf().get("voice_seconds", [15, 60]); feishu = P.table_kind() == "feishu"
    if not shots_ok(r): raise Stop(f"{no} 还没确认镜头够不够（或者确认之后台词改过）。先 flow.py shots {no} --ok，免得配了音剪不出来")
    clean(r, no)
    if not a.keep and not a.audio: raise Stop("写 --audio 配音文件，或 --keep 用已有的配音")
    if a.keep and len(old) != 1: raise Stop(f"{no} 有 {len(old)} 个配音文件，要正好 1 个才能直接用")
    if a.keep and redo(r): raise Stop(f"{no} 写着「{REDO}」，或配音以后台词改过，旧配音不能用。重配：--audio 新配音 --replace")
    if a.audio and old and not a.replace: raise Stop(f"{no} 已经有配音文件了：{'、'.join(str(x.get('name')) for x in old)}。听过、和现在的台词一致就用 --keep；要换新的加 --replace（旧文件先存一份到这台电脑）")
    note = flat(r.get("配音说明")).strip(); p = {"当前步骤": ["待剪辑"], "素材状态": ["可剪"], "异常原因": note_of()}
    if not p["异常原因"] and not flat(r.get("异常原因")).strip(): p.pop("异常原因")
    if a.audio:
        f = Path(a.audio).expanduser()
        if not f.is_file() or f.suffix.lower() not in (".mp3", ".wav", ".m4a"): raise Stop(f"找不到配音，或不是 mp3、wav、m4a：{f}")
        s = seconds(f)
        if not lo - 0.2 <= s <= hi: raise Stop(f"配音 {s:.1f} 秒，要在 {lo} 到 {hi} 秒之间")
        if not a.by: raise Stop("加 --by 声音名，例如 --by \"Kokoro af_heart\"")
        name = f"{no}_{re.sub(r'[^A-Za-z0-9]+', '-', a.by).strip('-') or 'voice'}{f.suffix.lower()}"
        line = f"【ReelCrew 配音 {P.now_bj():%Y-%m-%d}】{a.by}，{s:.2f} 秒；下载回来核对过内容一致。"; head = [f"{no}：上传配音 {name}（{s:.1f} 秒）" + (f"，换掉旧的 {len(old)} 个" if old else "")]
    else: line = f"【ReelCrew {P.now_bj():%Y-%m-%d}】沿用已有配音，听过，和现在的台词一致。"; head = [f"{no}：沿用已有配音 {old[0].get('name')}"]
    p["配音说明"] = "\n".join(x for x in (note, line) if x) if line not in note else note
    if not preview(a, head, p): return 0
    need_name(); require()
    if a.audio and feishu:
        with tempfile.TemporaryDirectory() as t:
            up = Path(t) / name; shutil.copyfile(f, up); want = D.sha_of(up); keep = P.HOME / "versions" / r["record_id"]; keep.mkdir(parents=True, exist_ok=True)
            for i, x in enumerate(old): fetch(r["record_id"], x, keep / f"配音-{token(x)[:12]}-{i}{Path(str(x.get('name'))).suffix or '.mp3'}")
            attach(r["record_id"], up); had = {token(x) for x in old}; new = []
            for i in range(4):
                new = [x for x in files(P.get(r["record_id"], "配音文件")) if token(x) not in had]
                if new: break
                time.sleep(1.5 * (i + 1))
            if len(new) != 1: raise Stop(f"传完再看，新配音有 {len(new)} 个，应该正好 1 个。步骤没有改，到飞书看一眼「{P.col('配音文件')}」")
            if D.sha_of(fetch(r["record_id"], new[0], Path(t) / ("back" + f.suffix.lower()))) != want: raise Stop("传上去的配音下载回来对不上。步骤没有改，到飞书看一眼")
            for x in old:
                q = P.lark("+record-remove-attachment", "--record-id", r["record_id"], "--field-id", P.col("配音文件"), "--file-token", token(x), "--yes")
                if q.returncode: raise Stop("新配音传好了，旧的没删掉。步骤没有改，请在飞书里手动删掉旧的那个，再用 --keep：" + P.said(q))
            if len(files(P.get(r["record_id"], "配音文件"))) != 1: raise Stop("配音列里应该只剩 1 个文件，现在不是。步骤没有改，到飞书看一眼")
    elif a.audio: p["配音文件"] = str(f.resolve())
    save(r["record_id"], p, no); print(f"\n✓ 配音交好了，现在是「{P.shown('当前步骤', '待剪辑')}」。下一步：剪辑，剪好 daily.py register 成片.mp4 --product {product(r)} --number {no}")


# ---------- 看 ----------
def stuck(r):
    """步骤看着能做、其实还不能往下走的，说出原因；能走返回空。"""
    no, en = num(r.get("脚本编号")), flat(r.get("英语脚本")).strip(); k = P.product_kind(r, P.cfg())[0]; b = banned(en, k) if en and k else []
    if flat(r.get("成片文件")).strip() and step(r) != "脚本复制": return "表里已经有成片，不要再剪，先核对那一条"
    if not en and step(r) != "脚本复制": return f"台词是空的，先补稿：flow.py script 稿子.json --number {no}"
    return "先改稿，" + "；".join(b) if b else ""
def after(r):
    no, s = num(r.get("脚本编号")), step(r); w = why_of(r); miss = MISS + "：" in flat(r.get("异常原因"))
    if w: return f"先别动，表里写着：{re.sub(chr(10), ' ', w)[:60]}"
    if s in STEPS and stuck(r): return stuck(r)
    if s == "人工剪辑": return "由人剪，AI 不碰"
    if s == "脚本复制": return "空稿，写稿：flow.py script 稿子.json --number " + no if not flat(r.get("英语脚本")).strip() else f"缺镜头，换画面提示或补拍，好了 flow.py shots {no} --ok" if miss else f"稿写好了，拿来做：flow.py take {no}"
    if s == "待配音": return f"查镜头：flow.py shots {no} --ok 或 --missing" if not shots_ok(r) else f"台词改过，要重新配音：flow.py voice {no} --audio 文件 --by 声音名 --replace" if files(r) and redo(r) else f"已有配音，听一遍：对得上用 flow.py voice {no} --keep，对不上重配" if files(r) else f"配音：flow.py voice {no} --audio 文件 --by 声音名"
    if s == "待剪辑": return "缺镜头，补上后 flow.py shots " + no + " --ok" if miss or flat(r.get("素材状态")) == MISS else f"查镜头：flow.py shots {no} --ok" if not shots_ok(r) else f"剪辑，剪好 daily.py register 成片.mp4 --product {P.product_kind(r, P.cfg())[0] or '产品代号'} --number {no}"
    if s in ("待排期", "已排期", "已发布"): return {"待排期": f"审片：review.py show {no}" if P.review_on() and not P.reviewed(r) else "排期：crew-publish", "已排期": "到点核对：crew-publish verify", "已发布": "做完了"}[s]
    return "不在这套流程里，不动"
def cmd_list(a):
    conf(); rows = [r for r in P.load_rows(READ) if P.is_master(r)]; limit = P.now_bj().date() - dt.timedelta(days=int(conf().get("old_days") or 30)); on = conf().get("products")
    for s in STEPS + ["人工剪辑", "待排期"]:
        if a.step and s not in (a.step, ) and P.shown("当前步骤", s) != a.step: continue
        g = sorted((r for r in rows if step(r) == s), key=lambda r: num(r.get("脚本编号")), reverse=True); new = [r for r in g if num(r.get("脚本编号"))[:8] >= f"{limit:%Y%m%d}" and (not on or P.product_kind(r, P.cfg())[0] in on)]
        if s == "待排期": print(f"\n{P.shown('当前步骤', s)}：{len(g)} 条。哪些能排、为什么不能排，看 daily.py today"); continue
        held = [r for r in new if why_of(r)]; wait = [r for r in new if not why_of(r) and s != "人工剪辑" and stuck(r)]; ready = [r for r in new if not why_of(r) and r not in wait]
        print(f"\n{P.shown('当前步骤', s)}：{len(g)} 条，其中能往下做 {0 if s == '人工剪辑' else len(ready)} 条" + (f"（{len(g) - len(new)} 条太旧或产品停了，不做；{len(held)} 条写着异常原因；{len(wait)} 条要先改稿或核对）" if len(g) != len(ready) else ""))
        for r in ([] if s == "人工剪辑" else ready[:a.limit]): print(f"  {num(r.get('脚本编号'))}  {flat(r.get('脚本产品'))}  {(flat(r.get('内容主题')) or flat(r.get('标题')))[:36]}\n      → {after(r)}")
def cmd_show(a):
    r = find(a.number, *TEXT, "改写角度", "参考视频"); print(f"{a.number}  {flat(r.get('脚本产品'))}  现在是「{P.shown('当前步骤', step(r))}」\n下一步：{after(r)}\n")
    for k in ["异常原因", "镜头检查", "素材状态", "内容主题", "改写角度", "参考视频", "切入点", "用户痛点", "转化逻辑", "英语脚本", "中文对照", "画面提示", "成片文件"]:
        if flat(r.get(k)).strip(): print(f"【{P.col(k)}】{flat(r.get(k)).strip()}")
    print(f"【{P.col('配音文件')}】" + ("、".join(str(x.get("name")) for x in files(r)) or "没有"))
def cmd_pull(a):
    r = find(a.number, *TEXT); o = Path(a.out).expanduser() / a.number; o.mkdir(parents=True, exist_ok=True)
    for n, k in (("台词.txt", "英语脚本"), ("中文对照.txt", "中文对照"), ("画面提示.txt", "画面提示")): (o / n).write_text(flat(r.get(k)), encoding="utf-8")
    for x in files(r): fetch(r["record_id"], x, o / (re.sub(r"[^\w.\-]+", "_", str(x.get("name") or "配音.mp3"))))
    print(f"存好了：{o}\n" + "\n".join("  " + x.name for x in sorted(o.iterdir())))
def cmd_check(a):
    b = problems(); print("✓ 成片以前的几步，要用的列和选项都对得上" if not b else "不满足：" + "；".join(b)); return 1 if b else 0

def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except AttributeError: pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); s = p.add_subparsers(dest="cmd", required=True); save.seen = None
    def add(n, fn, write=True):
        q = s.add_parser(n); q.set_defaults(fn=fn)
        if write: q.add_argument("--write", action="store_true")
        return q
    add("check", cmd_check, False); q = add("list", cmd_list, False); q.add_argument("--step"); q.add_argument("--limit", type=int, default=5)
    add("show", cmd_show, False).add_argument("number"); q = add("pull", cmd_pull, False); q.add_argument("number"); q.add_argument("--out", required=True)
    q = add("script", cmd_script); q.add_argument("file"); q.add_argument("--number"); q.add_argument("--rewrite")
    add("take", cmd_take).add_argument("number")
    q = add("shots", cmd_shots); q.add_argument("number"); g = q.add_mutually_exclusive_group(required=True); g.add_argument("--ok", action="store_true"); g.add_argument("--missing")
    q = add("voice", cmd_voice); q.add_argument("number"); q.add_argument("--audio"); q.add_argument("--by"); q.add_argument("--replace", action="store_true"); q.add_argument("--keep", action="store_true")
    a = p.parse_args(argv)
    try: return a.fn(a) or 0
    except (Stop, OSError, ValueError, subprocess.SubprocessError) as e: print(f"停：{e}", file=sys.stderr); return 2
if __name__ == "__main__": sys.exit(P.cli(main))
