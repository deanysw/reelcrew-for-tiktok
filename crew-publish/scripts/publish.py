#!/usr/bin/env python3
"""发布排期：从记录表取成片 → 排账号和时间 → 人确认 → TakeFlow 定时，或自己手动发 → 写回记录表 → 核对有没有公开。
只用 Python 标准库（3.9+）。记录表可以是飞书（另需 lark-cli）、Notion 或本机记录表；定时发布另需 TakeFlow 本地连接器（Node 18+）。

  publish.py doctor                                   检查这台电脑缺什么
  publish.py config [--share-root 路径] [--takeflow 路径] [--lark 路径] [--name 你的名字]
  publish.py plan [--max N] [--product 产品代号] [--only 编号,编号] [--start YYYY-MM-DD] [--no-file-check]   只读，出排期表
  publish.py show <plan.json>                         改过清单后重新检查，给出新确认码
  publish.py table [--map 本工具的列=你的列] [--map-option 列:选项=你的选项] [--write]     先检查记录表满不满足；加 --write 才新建缺的列、记下对应关系
  publish.py submit <plan.json> --confirm <确认码> [--only 编号,编号]     真的定时（TakeFlow + 记录表）
  publish.py manual <plan.json> --confirm <确认码> [--only 编号,编号]     不用 TakeFlow：把排期记进记录表，到点自己手动发
  publish.py hold <脚本编号> [--reason 原因 | --clear]                   拦住一条不排，或放行
  publish.py verify [--days 14] [--write]             到点的查有没有公开；--write 把唯一对上的写回「已发布」
  publish.py links <链接或文本文件>... [--write]       把账号主页上的视频链接都给它，按账号和发布时刻自动对到账号行
  publish.py mark <账号行 record_id> <TikTok 视频链接> [--time-checked]   只写回一条
  publish.py requeue <账号行 record_id> [--profile-checked]   没发出去的退回，重新排
  publish.py unlock <脚本编号> --takeflow-checked      提交中断留下的「提交中」标记，核过 TakeFlow 没有任务后解除
"""
import argparse, contextlib, csv, datetime as dt, functools, hashlib, json, os, re, shutil, subprocess, sys, tempfile, threading, time, queue
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
HOME = Path(os.environ.get("CREW_HOME", str(Path.home() / ".reelcrew-for-tiktok")))
LOCAL = HOME / "local.json"
def tool_path():
    """start.py setup 把工具装在用户主目录的 .reelcrew-for-tiktok/tools 里，这里加进查找位置。电脑上原来有的优先。"""
    t = HOME / "tools"; d = [*t.glob("*/bin"), *t.glob("*/Scripts"), t / "node", t / "npm", Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "clipmind" / "bin"]
    have = os.environ.get("PATH", "").split(os.pathsep); os.environ["PATH"] = os.pathsep.join(have + [str(x) for x in d if x.is_dir() and str(x) not in have])
tool_path()
BJ = dt.timezone(dt.timedelta(hours=8))
BY_HAND_WAIT = "待手动发布"   # 自己手动发的，还没到点或还没补链接；没有这个选项的表仍写「已定时」
WAITING = ("已定时", BY_HAND_WAIT); ACTIVE = WAITING + ("已发布",)
LOCK = "发布提交中"
BY_HAND = "[手动发布]"
TT = re.compile(r"https://www\.tiktok\.com/@([^/\s?]+)/video/(\d+)")
FIELDS = ["脚本编号", "主记录", "发布情况", "当前步骤", "发布账号", "发布连接", "素材链接", "关联脚本", "成片文件", "产品", "脚本产品",
          "英语脚本", "异常原因", "备注", "商品链接", "参考视频", "发布日期", "发布核验说明", "视频类型", "内容主题", "视频标题"]


sys.path.insert(0, str(Path(__file__).resolve().parent))
import feishu_table as FT, tables
M = sys.modules[__name__]


class Stop(Exception):
    """给人看的停止原因。"""


# ---------- 基础 ----------
def load_json(p, default=None):
    try: return json.loads(Path(p).read_text(encoding="utf-8"))
    except FileNotFoundError: return default
def save_json(p, obj):
    p = Path(p); p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(p.suffix + ".tmp"); t.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8"); os.replace(t, p)
def profile_dir():
    """资料夹：放你自己的账号、产品、表格编号，不进仓库。CREW_PROFILE 指定，或从本文件往上找名叫 profile 的文件夹。"""
    if os.environ.get("CREW_PROFILE"): return Path(os.environ["CREW_PROFILE"]).expanduser()
    for d in HERE.parents:
        if (d / "profile" / "config.json").is_file(): return d / "profile"
    raise Stop("还没有资料夹。把 profile.example 复制成 profile，填上自己的账号、产品和表格编号")
DEFAULTS = {"fields": {}, "options": {}, "slots_la": ["08:00", "13:00", "18:00"], "per_seat_per_day": 3, "horizon_days": 14, "lead_minutes": 90, "max_per_plan": 21,
            "never_seats": {}, "video_types_on_takeflow": ["real"], "caption_max": 150, "caption_block_patterns": [], "caption_note": "先拦下，要人看过才能写", "number_alias": {}, "product_rules": []}
@functools.lru_cache(maxsize=4)
def read_cfg(path, mtime):   # mtime 只用来判断文件改没改
    try:
        c = {**DEFAULTS, **json.loads(Path(path).read_text(encoding="utf-8"))}
        for s in (c.get("seats") or {}).values(): s.setdefault("feishu_account", s.get("handle"))   # 表里的账号名，不写就和 TikTok 账号一样
        return c
    except (TypeError, ValueError, AttributeError): raise Stop(f"{path} 读不了，检查有没有少逗号、少引号") from None
def cfg():
    p = profile_dir() / "config.json"
    if not p.is_file(): raise Stop(f"资料夹里没有 config.json：{p}")
    return read_cfg(str(p), p.stat().st_mtime_ns)
def local(): return load_json(LOCAL, {}) or {}
def now_bj(): return dt.datetime.now(BJ)
def tool(name, old, default):
    """选了哪种工具。资料夹里没有 tools 这一段的是旧资料夹，照旧用飞书和 TakeFlow；有这一段但没选，用默认的。"""
    t = cfg().get("tools"); return old if t is None else t.get(name) or default
def table_kind():
    k = tool("table", "feishu", "local")
    if k not in tables.NAMES: raise Stop(f"config.json 里的记录表写的是「{k}」，只能是 feishu、notion 或 local")
    return k
def publish_kind(): return tool("publish", "takeflow", "manual")
def T(): return tables.NAMES[table_kind()]
def backend():
    """飞书以外的记录表；用飞书时返回 None。"""
    k = table_kind(); return None if k == "feishu" else _backend(k, str(profile_dir()), json.dumps(cfg().get("notion"), sort_keys=True))
@functools.lru_cache(maxsize=4)
def _backend(kind, folder, conf): return {"notion": tables.Notion, "local": tables.Local}[kind](M)   # folder、conf 只用来判断换没换
def table_id(): return cfg()["feishu"]["table_id"] if table_kind() == "feishu" else backend().id

def la_offset(d):
    """洛杉矶那一天白天的 UTC 偏移（小时）。美国夏令时：3 月第 2 个周日到 11 月第 1 个周日。不用 zoneinfo，因为 Windows 自带的 Python 没有时区库。"""
    def sunday(month, nth):
        x = dt.date(d.year, month, 1); return x + dt.timedelta(days=(6 - x.weekday()) % 7 + 7 * (nth - 1))
    return -7 if sunday(3, 2) <= d < sunday(11, 1) else -8
def la_to_bj(d, hm):
    return dt.datetime(d.year, d.month, d.day, int(hm[:2]), int(hm[3:]), tzinfo=dt.timezone(dt.timedelta(hours=la_offset(d)))).astimezone(BJ)
def bj_to_la(t):
    u = t.astimezone(dt.timezone.utc); d = (u - dt.timedelta(hours=8)).date()
    return u.astimezone(dt.timezone(dt.timedelta(hours=la_offset(d))))

def flat(v):
    if isinstance(v, list): return "".join(flat(x) for x in v)
    if isinstance(v, dict): return str(v.get("text") or v.get("name") or v.get("link") or "")
    return "" if v is None else str(v)
def links(r): return {x.get("id") for x in (r.get("关联脚本") or []) if isinstance(x, dict)}
def is_master(r): return bool(r.get("主记录"))
def num(v): return re.sub(r"\.0+$", "", flat(v)).strip()
def bj_of(v):
    """飞书日期 → 北京时间。只有日期没有时刻的返回 None。"""
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.isdigit()): return dt.datetime.fromtimestamp(int(v) / 1000, BJ)
    s = flat(v).strip(); m = re.match(r"(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})", s)
    if not m: return None
    try: t = dt.datetime.fromisoformat(re.sub(r"\.\d+", "", s).replace("Z", "+00:00"))
    except ValueError: t = dt.datetime.strptime(" ".join(m.groups()), "%Y-%m-%d %H:%M")
    return t.replace(tzinfo=BJ) if t.tzinfo is None else t.astimezone(BJ)


# ---------- 飞书 ----------
def lark_bin():
    b = local().get("lark") or os.environ.get("LARK_CLI") or shutil.which("lark-cli")
    if not b: raise Stop("没找到 lark-cli（飞书命令行）。运行 python3 start.py setup 自动装")
    if os.name == "nt" and not str(b).lower().endswith(".exe"):   # npm 的 .cmd 外壳会弄坏带引号的 JSON，直接用里面的 exe
        e = Path(b).parent / "node_modules" / "@larksuite" / "cli" / "bin" / "lark-cli.exe"
        if e.exists(): b = e
    return str(b)
def lark_profile(): return cfg()["feishu"].get("lark_profile") or "reelcrew-for-tiktok"
# 代码里用一套固定的列名和选项名；你的表叫法不同，在 config.json 的 fields 和 options 里对应，只在读写飞书这一层换。
def col(name): return cfg()["fields"].get(name, name)
def shown(field, value): return cfg()["options"].get(field, {}).get(value, value)
def swap(v, m):
    if isinstance(v, list): return [swap(x, m) for x in v]
    if isinstance(v, dict): return {k: m.get(x, x) if k in ("text", "name") and isinstance(x, str) else x for k, x in v.items()}
    return m.get(v, v) if isinstance(v, str) else v
def to_table(row):
    c = cfg(); return {c["fields"].get(k, k): swap(v, c["options"].get(k, {})) for k, v in row.items()}
def from_table(row):
    c = cfg(); names = {v: k for k, v in c["fields"].items()}; out = {}
    for k, v in row.items():
        k = names.get(k, k); out[k] = swap(v, {b: a for a, b in c["options"].get(k, {}).items()})
    return out
def identity():
    r=subprocess.run([lark_bin(),"--profile",lark_profile(),"auth","status","--json"],capture_output=True,timeout=25)
    try:
        d=json.loads(r.stdout); u=d["identities"]["user"]
        uid=u["openId"]; app=d["appId"]
        if r.returncode or not uid or not app or d["brand"]!="feishu":raise ValueError()
    except (KeyError,TypeError,ValueError):
        raise Stop("专用飞书身份未配置，请本人运行 python3 start.py connect feishu") from None
    return hashlib.sha256((app+":"+uid).encode()).hexdigest(),u.get("userName")
def check_user():
    if table_kind()!="feishu":return   # Notion 只用本人存在这台电脑上的密钥，本机表不用登录
    pinned=local().get("user_binding")
    if not pinned or pinned!=identity()[0]:raise Stop("未绑定或飞书身份已变更，禁止借用其他登录，请重新核对本人身份")
def typed(question, yes, no=("n", "no", "否", "不是")):
    """问本人一句。输错了提示重输，最多 5 次；回答否、按 Control+D 或一直输错，都算没同意。"""
    for _ in range(5):
        try: x = input(question).strip().lower()
        except EOFError: return False
        if x in yes: return True
        if x in no: return False
        print(f"没认出来，什么都没改。同意就输入 {yes[0]}，不同意输入 {no[0]}，再按回车。")
    return False
def cmd_bind(a):
    if not sys.stdin.isatty():raise Stop("请使用人本人在终端执行 bind")
    h,name=identity()
    if not name:raise Stop("未能确认飞书姓名")
    print(f"现在登录的飞书账号是：{name}")
    if not typed("这是你本人吗？是就输入 y，不是就输入 n，再按回车：",("y","yes","是","bind")):raise Stop("没有绑定，什么都没改。账号不对的话，先换成自己的飞书登录，再运行一次")
    settings=local();settings.update(user_binding=h,name=name);save_json(LOCAL,settings)
    print("当前身份已绑定。尚未验证表格读写。")

def lark(*a, cwd=None, timeout=300):
    check_user()
    c = cfg()["feishu"]
    r = subprocess.run([lark_bin(),"--profile",lark_profile(),"base", *a, "--as", "user", "--base-token", c["base_token"], "--table-id", c["table_id"]],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, cwd=cwd)
    return r
def said(r):
    """把飞书的报错说成人话。连不上网单独说；表格编号遮掉。"""
    t = (r.stderr or r.stdout or "").strip()
    try: e = json.loads(t).get("error"); e = e if isinstance(e, dict) else {}
    except (ValueError, AttributeError): e = {}
    if e.get("type") == "network" or "API call failed: " in t: return "这台电脑连不上飞书（open.feishu.cn）。先看网络或代理，浏览器能打开飞书以后再跑一次"
    return " ".join(str(e[k]) for k in ("code", "message") if e.get(k)).replace(cfg()["feishu"]["base_token"], "…")[:200] or t.replace(cfg()["feishu"]["base_token"], "…")[:200]
def lark_json(*a):
    r = lark(*a, "--format", "json")
    try: j = json.loads(r.stdout or r.stderr or "{}")
    except ValueError: j = {}
    if r.returncode or not isinstance(j,dict) or j.get("ok") is not True or not isinstance(j.get("data"),dict):
        raise Stop("飞书请求未确认，请核对权限与回执。写入结果不明时先查原行，不重试。" + (f"原因：{said(r)}" if said(r) else ""))
    return j["data"]
class Moved(Exception): pass
def read_pages(fields):
    """整表读一遍，每页 2000 行。翻页时有人增删行，同一行会出现两次，这时抛 Moved。"""
    b = backend()
    if b: return [from_table(x) for x in b.rows([col(f) for f in fields])]
    out, seen = [], set()
    with tempfile.TemporaryDirectory() as d:
        while True:
            name = f"p{len(out)}.ndjson"; a = ["+record-list", "--offset", str(len(out)), "--limit", "2000", "--output", name, "--overwrite"]
            for f in fields: a += ["--field-id", col(f)]
            r = lark(*a, cwd=d, timeout=900); p = Path(d) / name
            if r.returncode or not p.exists(): raise Stop("读飞书表失败：" + said(r))
            try: got = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
            except ValueError: raise Stop("飞书返回的内容不完整，再运行一次") from None
            for x in got:
                rid = x.get("record_id") if isinstance(x, dict) else None
                if not rid: raise Stop("飞书返回的行缺编号，停止读取")
                if rid in seen: raise Moved()
                seen.add(rid)
            out += [from_table(x) for x in got]
            if len(got) < 2000: return out
def load_rows(fields=FIELDS, tries=4):
    fields = list(dict.fromkeys(fields))
    for i in range(tries):
        try: return read_pages(fields)
        except Moved: time.sleep(2 * (i + 1))
    raise Stop("总表正在被频繁增删，读了几次都对不齐。过几分钟再运行一次")
def get(rid, *fields):
    b = backend()
    if b:
        r = b.get(rid, [col(f) for f in fields])
        if not r: raise Stop(f"{T()}里读不到这一行 {rid}")
        return from_table(r)
    a = ["+record-get", "--record-id", rid]
    for f in fields: a += ["--field-id", col(f)]
    d = lark_json(*a)
    if not d.get("data"): raise Stop(f"飞书里读不到这一行 {rid}")
    return from_table(dict(zip(d["fields"], d["data"][0])))
def put(rid, payload):
    """改一行（rid 为 None 时新建），返回 record_id。只写不验，验证用 put_check。"""
    b = backend()
    if b: return b.put(rid, to_table(payload))
    a = ["+record-upsert"] + (["--record-id", rid] if rid else []) + ["--json", json.dumps(to_table(payload), ensure_ascii=False)]
    d = lark_json(*a)
    if rid: return rid
    rec = d.get("record") or {}
    new = (rec.get("record_id_list") or [None])[0] or rec.get("record_id") or d.get("record_id") or ((d.get("records") or [{}])[0]).get("record_id")
    if not new: raise Stop("飞书新建了行，但没返回行号：" + json.dumps(d, ensure_ascii=False)[:200])
    return new
def put_check(rid, payload):
    put(rid, payload); want = {k: flat(v) for k, v in payload.items()}
    for i in range(4):
        b = get(rid, *payload)
        if all(want[k] in flat(b.get(k)) if want[k] else not flat(b.get(k)).strip() for k in want): return
        time.sleep(1.5 * (i + 1))
    raise Stop(f"{T()}写完再读，内容对不上（行 {rid}，字段 {'、'.join(payload)}），停")


# ---------- TakeFlow（走官方本地连接器，令牌留在连接器里，本脚本不读也不打印）----------
TF_ALLOWED = {"get_server_info", "list_seats", "get_task_detail", "list_material_files", "query_tiktok_play_data",
              "create_material_folder", "upload_material_file", "create_publish_task"}
TF_READ = {"get_server_info", "list_seats", "get_task_detail", "list_material_files"}
def takeflow_server():
    c = [local().get("takeflow"), os.environ.get("TAKEFLOW_MCP"), Path.home() / "TakeFlow-MCP", "D:/TakeFlow-MCP", "C:/TakeFlow-MCP"]
    for x in c:
        if not x: continue
        p = Path(x).expanduser()
        for q in (p, p / "server" / "takeflow-mcp.mjs"):
            if q.is_file() and q.suffix == ".mjs": return q
    raise Stop("没找到 TakeFlow 本地连接器。装好后运行 publish.py config --takeflow <TakeFlow-MCP 文件夹>")
class TakeFlowError(Exception): pass
class TakeFlow:
    def __init__(self):
        node = local().get("node") or shutil.which("node")
        if not node: raise Stop("没找到 Node.js（18 或更高）。运行 python3 start.py setup 自动装")
        self.p = subprocess.Popen([str(node), str(takeflow_server())], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8", bufsize=1)
        self.q = queue.Queue(); self.n = 0
        threading.Thread(target=self._read, daemon=True).start()
        self._rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "reelcrew-for-tiktok", "version": "1"}}, 60)
        self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    def _read(self):
        for l in self.p.stdout:
            try: self.q.put(json.loads(l))
            except ValueError: pass
        self.q.put(None)
    def _send(self, m): self.p.stdin.write(json.dumps(m, ensure_ascii=False) + "\n"); self.p.stdin.flush()
    def _rpc(self, method, params, timeout):
        self.n += 1; i = self.n; self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params}); end = time.time() + timeout
        while True:
            try: m = self.q.get(timeout=max(0.1, end - time.time()))
            except queue.Empty: raise TimeoutError(f"TakeFlow {timeout} 秒没有返回")
            if m is None: raise TakeFlowError("TakeFlow 连接器退出了")
            if m.get("id") == i: return m
    def call(self, tool, args=None, timeout=300):
        for i in range(3):   # TakeFlow 偶尔超时。只读查询可以重试；建目录、上传、建任务绝不自动重试
            try: return self._call(tool, args, timeout)
            except TakeFlowError as e:
                if i == 2 or tool not in TF_READ or not re.search(r"timeout|aborted|fetch failed|错误码 5\d\d", str(e), re.I): raise
                time.sleep(4 * (i + 1))
    def _call(self, tool, args, timeout):
        if tool not in TF_ALLOWED: raise Stop(f"不允许调用 TakeFlow 工具 {tool}")
        m = self._rpc("tools/call", {"name": tool, "arguments": args or {}}, timeout); r = m.get("result") or {}
        text = "\n".join(c.get("text", "") for c in r.get("content") or [])
        if m.get("error") or r.get("isError"): raise TakeFlowError((text or json.dumps(m.get("error"), ensure_ascii=False))[:400])
        try: return json.loads(text)
        except ValueError: raise TakeFlowError("TakeFlow 返回看不懂：" + text[:300])
    def close(self):
        try: self.p.terminate()
        except OSError: pass
    def __enter__(self): return self
    def __exit__(self, *a): self.close()

def seat_ids(tf):
    """坐席编号 → {id, name}。坐席 ID 每次现取：坐席续租或更换后 ID 会变。"""
    j = tf.call("list_seats", {"page_size": 200}); out = {}
    lst = j if isinstance(j, list) else (j.get("list") or j.get("records") or [])
    for s in lst:
        n = re.search(r"\d+", str(s.get("seatsNum") or s.get("seats_num") or ""))
        if n: out[str(int(n.group()))] = {"id": str(s.get("id")), "name": str(s.get("accountNickname") or s.get("account_nickname") or ""), "status": s.get("accountStatus", s.get("account_status"))}
    if not out: raise Stop("TakeFlow 没有返回任何坐席，检查登录的 TakeFlow 账号对不对")
    return out
def sub_tasks(tf, mid):
    d = tf.call("get_task_detail", {"main_task_id": str(mid)}); return d.get("taskList") or d.get("task_list") or []


# ---------- 规则 ----------
def product_kind(r, c):
    """产品按 config.json 的 product_rules 从上往下认，第一条对上的算数。返回 (代号, 原因)；代号 None = 判不出，不猜。"""
    p = flat(r.get("产品")) or flat(r.get("脚本产品")); l = flat(r.get("商品链接")).strip()
    for x in c["product_rules"]:
        if x.get("name") and not re.search(x["name"], p, re.I): continue
        if x.get("name_not") and re.search(x["name_not"], p, re.I): continue
        if "link" in x and l not in x["link"]: continue
        if "link_not" in x and l in x["link_not"]: continue
        return (x["product"], "") if x.get("product") else (None, f"{x.get('why') or '产品要人工确认'}（产品 {p or '空'}，商品链接 {l or '空'}）")
    k = next((k for k, x in c["products"].items() if p and p == x["name"]), None)   # 没写规则的，名字一字不差就算
    return (k, "") if k else (None, f"认不出产品：{p or '空'}")
def video_type(r):
    t = flat(r.get("视频类型")); note = cfg().get("hybrid_note_pattern")
    if "纯AI" in t: return "ai"
    if "AI+实拍" in t or note and re.search(note, flat(r.get("备注")), re.I): return "hybrid"
    return "real"
TYPE_ZH = {"ai": "纯AI", "hybrid": "AI+实拍", "real": "实拍混剪"}
ABBR = r"(?<!\bDr)(?<!\bMr)(?<!\bMs)(?<!\bvs)(?<!\bNo)(?<!\bMrs)(?<!\betc)(?<!\be\.g)(?<!\bi\.e)"
def first_sentence(t):
    m = re.match(r"(.+?" + ABBR + r"[.?!][\"')\]”’]*)(?=\s|$)", t); return (m.group(1) if m else t).strip()
def make_caption(script, k, c):
    """英语脚本第一句；太短（不到 40 字符或 6 个词）就接下一句；再加产品标签。caption_full 为真时，整篇放得下就放整篇，卖点常在最后一句。"""
    t = " ".join(str(script or "").split()); out = ""
    while t:
        s = first_sentence(t); nxt = (out + " " + s).strip()
        if out and len(nxt) > c["caption_max"]: break
        out = nxt; t = t[len(s):].strip()
        if len(out) >= 40 and len(out.split()) >= 6 and not c.get("caption_full"): break
    return f"{out} {c['products'][k]['tags']}".strip()
def caption_problems(cap, k, c):
    body = re.sub(r"(\s*#\S+)+\s*$", "", cap or "").strip(); out = []
    if not body: out.append("文案是空的")
    if len(body) > c["caption_max"]: out.append(f"文案正文 {len(body)} 字符，超过 {c['caption_max']}")
    if not (cap or "").rstrip().endswith(c["products"][k]["tags"]): out.append(f"结尾标签应是「{c['products'][k]['tags']}」")
    if re.search(r"[\u4e00-\u9fff]", cap or ""): out.append("文案里有中文")
    for p in c["caption_block_patterns"]:
        m = re.search(p, body, re.I)
        if m: out.append(f"文案有「{m.group()}」（{c['caption_note']}）")
    return out
def final_of(r, no):
    """「成片文件」里本编号最后一版成片：(素材盘路径, SHA256)。"""
    best = None
    for b in re.split(r"(?=【)", flat(r.get("成片文件"))):
        if f"【{no}-F】" not in b and f"【{no}】" not in b: continue
        a = re.search(r"^SMB: (.+)$", b, re.M); s = re.search(r"^SHA256: ([0-9a-f]{64})$", b, re.M)
        if a and s: best = (a.group(1).strip(), s.group(1))
    return best
REVIEW_WAIT, REVIEW_FIX = "待审片", "审片要改"
def review_on(): return bool((cfg().get("review") or {}).get("required"))
def review_line(no, sha): return f"【审片通过｜{no}-F｜{sha[:16]}｜"
def reviewed(r):
    """现在这一版成片有没有过审。认的是校验码，换了成片就要重新审。review.skip 里的编号负责人说过不用审，换过片的除外。"""
    no = num(r.get("脚本编号")); f = final_of(r, no)
    if f and not re.search(r"-F-v\d+\.\w+$", f[0]) and no in {str(x) for x in (cfg().get("review") or {}).get("skip") or []} and not flat(r.get("异常原因")).startswith((REVIEW_WAIT, REVIEW_FIX)): return True
    return bool(f) and review_line(no, f[1]) in flat(r.get("备注"))
def local_path(p, c):
    """飞书里记的是 Mac 上的素材盘路径，换成这台电脑上的位置。"""
    root, pre = local().get("share_root"), c["share_prefix"]
    if root and p.startswith(pre): return Path(root).joinpath(*[x for x in p[len(pre):].split("/") if x])
    return Path(p)
def published(r): return flat(r.get("发布情况")) == "已发布" or flat(r.get("当前步骤")) == "已发布" or bool(TT.search(flat(r.get("发布连接"))))
def dup_reasons(rows, rid, sha, no, c):
    """重复 = 自己发过 / 同脚本已有有效账号行 / 同编号的另一条发过 / 同一个成片文件在别处出现过。"""
    why = []; me = next((r for r in rows if r["record_id"] == rid), None); alias = c["number_alias"]
    if me is None: return [f"{T()}里读不到这一行"]
    if published(me): why.append("这条已经发布过")
    same = {r["record_id"] for r in rows if is_master(r) and num(r.get("脚本编号")) == num(no) and not (r["record_id"] in alias or rid in alias)} | {rid}
    for r in rows:
        x = r["record_id"]
        if is_master(r):
            if x == rid: continue
            if x in same and published(r): why.append(f"同编号的另一条（{x}）已发布")
            elif sha and sha in flat(r.get("成片文件")).lower(): why.append(f"同一个成片文件也记在编号 {num(r.get('脚本编号'))} 上")
        elif flat(r.get("发布情况")) in ACTIVE:
            who = f"{flat(r.get('发布账号'))} {flat(r.get('发布情况'))}"
            if links(r) & same: why.append(f"这条脚本已经排过（{who}）")
            elif sha and sha in flat(r.get("素材链接")).lower(): why.append(f"同一个成片文件已经排过（{who}）")
    return sorted(set(why))
def occupancy(rows, c):
    """已占用：(坐席, 北京时刻)、(坐席, 洛杉矶日期) → 条数、参考视频；读不出时间的坐席整个先不排。"""
    seat_of = {s["feishu_account"]: n for n, s in c["seats"].items()}; by = {r["record_id"]: r for r in rows}
    occ, day, refs, bad = set(), {}, {}, {}
    for r in rows:
        if is_master(r) or flat(r.get("发布情况")) not in ACTIVE: continue
        s = seat_of.get(flat(r.get("发布账号")))
        if not s: continue
        t = bj_of(r.get("发布日期"))
        if t is None:
            if flat(r.get("发布情况")) in WAITING: bad[s] = f"{T()}里 {r['record_id']} 这一行已定时，但看不出是几点"
            continue
        d = bj_to_la(t).date().isoformat(); occ.add((s, t.strftime("%Y-%m-%d %H:%M"))); day[(s, d)] = day.get((s, d), 0) + 1
        for m in links(r):
            v = flat((by.get(m) or {}).get("参考视频"))
            if v: refs.setdefault((s, d), set()).add(v)
    return occ, day, refs, bad
def in_season(r, c):
    s = c.get("season"); return bool(s and re.search(s["match"], flat(r.get("备注")) + " " + flat(r.get("内容主题")), re.I))
def load_holds(): return load_json(profile_dir() / "holds.json", {}) or {}
def hold_reason(no, sha, h):
    if no in (h.get("numbers") or {}): return "暂停名单：" + h["numbers"][no]
    if sha and sha[:16] in (h.get("sha256") or []): return "质检拦下过这个成片版本"
    return None

def build_plan(rows, c, now=None, start=None, only=None, product=None, limit=None, file_check=True, holds=None):
    now = now or now_bj(); holds = load_holds() if holds is None else holds; occ, day, refs, bad = occupancy(rows, c)
    cand, skip, no_pick = [], [], 0
    for r in rows:
        if not is_master(r) or flat(r.get("当前步骤")) != "待排期": continue
        raw = num(r.get("脚本编号")); no = c["number_alias"].get(r["record_id"], raw); name = flat(r.get("产品")) or flat(r.get("脚本产品"))
        if only and no not in only and raw not in only: continue
        k, why = product_kind(r, c)
        if product and k != product: continue
        fin = final_of(r, raw) if raw else None; vt = video_type(r)
        if not raw: why = "没有脚本编号"
        elif flat(r.get("异常原因")).strip(): why = "「异常原因」有内容：" + " ".join(flat(r.get("异常原因")).split())[:60]
        elif flat(r.get("发布情况")) == "不发布": why = f"已标「{shown('发布情况', '不发布')}」"
        elif "发布前须解除" in flat(r.get("备注")): why = "备注写着「发布前须解除」"
        elif publish_kind() == "takeflow" and vt not in c["video_types_on_takeflow"]: why = f"{TYPE_ZH[vt]} {c.get('other_channel_note') or '不走 TakeFlow 账号'}"
        elif k is None: pass
        elif not fin: why = "「成片文件」列里没有这条的文件路径和校验码"
        elif review_on() and not reviewed(r): why = "还没过审片（review.py list 看，负责人说通过才能排）"
        elif hold_reason(no, fin[1], holds): why = hold_reason(no, fin[1], holds)
        elif file_check and not local_path(fin[0], c).exists(): why = "素材盘上找不到成片：" + str(local_path(fin[0], c))
        else: why = "；".join(dup_reasons(rows, r["record_id"], fin[1], raw, c))
        cap = make_caption(flat(r.get("英语脚本")), k, c) if not why else ""
        if not why: why = "；".join(caption_problems(cap, k, c))
        if why: skip.append({"number": no or "-", "product": name, "why": why}); continue
        cand.append((no, raw, r, k, name, fin, cap))
    cand.sort(key=lambda x: (c["products"][x[3]].get("priority", 0), not in_season(x[2], c), x[0]))
    first = max(start or bj_to_la(now).date(), bj_to_la(now).date()); items = []; limit = limit or c["max_per_plan"]; used_sha = {}
    for no, raw, r, k, name, fin, cap in cand:
        if fin[1] in used_sha: skip.append({"number": no, "product": name, "why": f"和本次清单里的 {used_sha[fin[1]]} 是同一个成片文件"}); continue
        if len(items) >= limit: skip.append({"number": no, "product": name, "why": f"本次已排满 {limit} 条，下次再排"}); continue
        ref = flat(r.get("参考视频")); xm = in_season(r, c); pick = None
        for i in range(c["horizon_days"]):
            d = first + dt.timedelta(days=i); ds = d.isoformat()
            if xm and d > dt.date(d.year, *map(int, c["season"]["last_la_date"].split("-"))): break
            for hm in c["slots_la"]:
                t = la_to_bj(d, hm); bj = t.strftime("%Y-%m-%d %H:%M")
                if t < now + dt.timedelta(minutes=c["lead_minutes"]): continue
                for s, sc in c["seats"].items():
                    if k not in sc["products"] or s in bad or (s, bj) in occ or day.get((s, ds), 0) >= c["per_seat_per_day"]: continue
                    if ref and ref in refs.get((s, ds), set()): continue
                    pick = (s, sc, ds, hm, bj); break
                if pick: break
            if pick: break
        if not pick: skip.append({"number": no, "product": name, "why": f"{c['season']['label']}题材，{c['season']['last_la_date']} 前没有空位了" if xm else f"接下来 {c['horizon_days']} 天没有空位"}); continue
        s, sc, ds, hm, bj = pick; occ.add((s, bj)); day[(s, ds)] = day.get((s, ds), 0) + 1; used_sha[fin[1]] = no
        if ref: refs.setdefault((s, ds), set()).add(ref)
        items.append({"number": no, "script_number": raw, "record_id": r["record_id"], "product": k, "feishu_product": name, "seat": s, "feishu_account": sc["feishu_account"], "handle": sc["handle"],
                      "la": f"{ds} {hm}", "bj": bj, "caption": cap, "smb_path": fin[0], "sha256": fin[1]})
    items.sort(key=lambda x: (x["bj"], int(x["seat"])))
    skip += [{"number": f"{s} 号坐席", "product": "", "why": "这个坐席先不排：" + w} for s, w in bad.items()]
    return items, skip

def code_of(items): return hashlib.sha256(json.dumps(items, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:6]
def check_items(items, c):
    """清单改过也要守的规则：坐席、产品、时段、上限、文案。"""
    out, seen, day = [], set(), {}
    for x in items:
        s, n = str(x["seat"]), x["number"]; sc = c["seats"].get(s); t = bj_of(x["bj"])
        if s in c["never_seats"]: out.append(f"{n}：{s} 号坐席不能用（{c['never_seats'][s]}）"); continue
        if not sc: out.append(f"{n}：{s} 号坐席不在配置里"); continue
        if x["product"] not in sc["products"]: out.append(f"{n}：{x['feishu_product']} 不发 {s} 号坐席")
        if x["feishu_account"] != sc["feishu_account"] or x["handle"] != sc["handle"]: out.append(f"{n}：账号和 {s} 号坐席对不上")
        if t is None: out.append(f"{n}：时间看不懂 {x['bj']}"); continue
        la = bj_to_la(t)
        if la.strftime("%Y-%m-%d %H:%M") != x["la"]: out.append(f"{n}：洛杉矶时间和北京时间对不上（应是 LA {la:%Y-%m-%d %H:%M}）")
        if t < now_bj() + dt.timedelta(minutes=30): out.append(f"{n}：{x['bj']} 离现在不到 30 分钟，来不及定时")
        if (s, x["bj"]) in seen: out.append(f"{n}：{s} 号坐席 {x['bj']} 排了两条")
        seen.add((s, x["bj"])); day[(s, la.date())] = day.get((s, la.date()), 0) + 1
        if day[(s, la.date())] > c["per_seat_per_day"]: out.append(f"{n}：{s} 号坐席 LA {la.date()} 超过每天 {c['per_seat_per_day']} 条")
        out += [f"{n}：{p}" for p in caption_problems(x["caption"], x["product"], c)]
    return out


# ---------- 命令 ----------
def out_dir(tag):
    d = Path(local().get("out") or HOME / "runs") / f"{now_bj():%Y%m%d-%H%M%S}-{tag}"; d.mkdir(parents=True, exist_ok=True); return d
def write_tables(d, items, skip):
    with open(d / "排期表.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["编号", "产品", "坐席", "账号", "洛杉矶时间", "北京时间", "文案", "成片文件"])
        w.writerows([["\t" + x["number"], x["feishu_product"], x["seat"], "@" + x["handle"], x["la"], x["bj"], x["caption"], x["smb_path"]] for x in items])
    with open(d / "没排的.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["编号", "产品", "原因"]); w.writerows([["\t" + x["number"], x["product"], x["why"]] for x in skip])
def print_plan(items, skip, path):
    print(f"\n可以排 {len(items)} 条：")
    for x in items: print(f"  {x['number']}  {x['feishu_product']}  {str(x['seat']) + '号 ' if publish_kind() == 'takeflow' else ''}@{x['handle']}  LA {x['la']} / 北京 {x['bj']}\n      {x['caption']}")
    if skip:
        g = {}
        for x in skip: g.setdefault(re.sub(r"[：:].*", "", x["why"]) if x["why"].startswith(("素材盘", "「异常原因」")) else x["why"], []).append(x["number"])
        print(f"\n没排 {len(skip)} 条：")
        for w, n in sorted(g.items(), key=lambda kv: -len(kv[1])): print(f"  {len(n)} 条  {w}  （{'、'.join(n[:6])}{'…' if len(n) > 6 else ''}）")
    print(f"\n清单文件：{path}")
def cmd_plan(a):
    c = cfg()
    if a.product and a.product not in c["products"]: raise Stop(f"没有产品 {a.product}，可选：{'、'.join(c['products'])}")
    rows = load_rows()
    start = dt.date.fromisoformat(a.start) if a.start else None; only = set(re.split(r"[,，\s]+", a.only)) if a.only else None
    items, skip = build_plan(rows, c, start=start, only=only, product=a.product, limit=a.max, file_check=not a.no_file_check)
    d = out_dir("plan"); write_tables(d, items, skip); p = d / "plan.json"
    save_json(p, {"made_at": now_bj().isoformat(timespec="seconds"), "file_checked": not a.no_file_check, "items": items, "skipped": skip})
    print_plan(items, skip, p)
    if items: print(f"确认码：{code_of(items)}   （人看过、同意之后，才用它" + ("提交）" if publish_kind() == "takeflow" else "记排期：manual）"))
def cmd_show(a):
    j = load_json(a.plan); bad = check_items(j["items"], cfg()); write_tables(Path(a.plan).resolve().parent, j["items"], j.get("skipped", [])); print_plan(j["items"], [], a.plan)
    if bad: raise Stop("清单有问题，先改：\n  " + "\n  ".join(bad))
    print(f"确认码：{code_of(j['items'])}")

def legacy_block(c, now):
    l = c.get("legacy_automation") or {}
    if l and now.date().isoformat() <= l["until"] and l["blocked_bj"][0] <= now.strftime("%H:%M") < l["blocked_bj"][1]:
        return f"现在不能提交：{l['note']}。北京 {l['blocked_bj'][1]} 以后再提交"
    return None
def ev_file(no): return HOME / "evidence" / f"{no}.json"
def submit_one(tf, it, seats, c):
    """一条的完整流程。每一步先记意图再做；断了重跑会接着做；结果不明就停在这一条，绝不重发。"""
    no, rid, s = it["number"], it["record_id"], str(it["seat"]); f = ev_file(no); st = load_json(f, {}) or {}
    def save(): save_json(f, st)
    if st.get("sha256") and st["sha256"] != it["sha256"] or st.get("closed"):   # 上一次已退回，或换了新成片：旧记录归档
        if st.get("intent") and not st.get("main") and not st.get("closed"): raise Stop("上次提交结果不明，先到 TakeFlow 后台核对")
        st = {"history": (st.get("history") or []) + [{k: v for k, v in st.items() if k != "history"}]}
    if st.get("intent") and not st.get("main"): raise Stop(f"上次提交到一半断了，不知道 TakeFlow 建没建任务。先到 TakeFlow 后台查素材目录「{st.get('folder_name')}」有没有任务，不要重发")
    if st.get("main") and (st.get("bj") != it["bj"] or st.get("seat") != s): raise Stop(f"这条之前已在 TakeFlow 建了任务 {st['main']}（{st.get('seat')}号 {st.get('bj')}），和这次的坐席或时间不一样")
    if not st.get("main"):
        src = local_path(it["smb_path"], c)
        if not src.exists(): raise Stop(f"找不到成片 {src}")
        h = hashlib.sha256()
        with open(src, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 20), b""): h.update(b)
        if h.hexdigest() != it["sha256"]: raise Stop("成片文件和登记的不是同一个版本（校验码不一致）")
        # 提交前现读全表：防止出清单之后别人已经排了
        rows = load_rows(); me = next((r for r in rows if r["record_id"] == rid), {}); ex = flat(me.get("异常原因")).strip()
        why = dup_reasons(rows, rid, it["sha256"], it["script_number"], c) + [x for x in [hold_reason(no, it["sha256"], load_holds())] if x]
        if why: raise Stop("；".join(why))
        if review_on() and not reviewed(me): raise Stop("还没过审片，或审过以后换了成片")
        if flat(me.get("当前步骤")) != "待排期": raise Stop(f"{T()}里的步骤现在是「{shown('当前步骤', flat(me.get('当前步骤')))}」，不是「{shown('当前步骤', '待排期')}」")
        if ex and not (LOCK in ex and st.get("token") and st["token"] in ex): raise Stop(f"「异常原因」有内容：{ex[:80]}")
        occ, day, _, bad = occupancy(rows, c)
        if s in bad: raise Stop(bad[s])
        if (s, it["bj"]) in occ: raise Stop(f"{s} 号坐席 {it['bj']} 已经有别的视频，重新出一次清单")
        if day.get((s, it["la"][:10]), 0) >= c["per_seat_per_day"]: raise Stop(f"{s} 号坐席 LA {it['la'][:10]} 已满 {c['per_seat_per_day']} 条")
        # 在飞书上占住这一行，别的电脑看到就不会同时提交
        if not (ex and st.get("token")):
            st.update(token=f"{local().get('name') or '未署名'} {now_bj():%m-%d %H:%M:%S} {os.urandom(2).hex()}", sha256=it["sha256"], seat=s, bj=it["bj"], number=no, record_id=rid); save()
            put(rid, {"异常原因": f"{LOCK}：{st['token']}"}); time.sleep(3)
        if st["token"] not in flat(get(rid, "异常原因").get("异常原因")): raise Stop("另一个人正在提交这一条，跳过")
        st.update(seat=s, bj=it["bj"])
        if not st.get("folder"):
            for x in ["", "2", "3", "4", "5"]:   # 一条成片一个目录：TakeFlow 按目录发，目录里多一个文件就可能发错
                r = tf.call("create_material_folder", {"name": f"{no}-F{x}"})
                if not r.get("file_count"): break
            else: raise Stop(f"TakeFlow 上 {no}-F 到 F5 目录都有旧文件，先在网页清理")
            st.update(folder=str(r["folder_id"]), folder_name=r["folder_name"]); save()
        def count():
            fl = tf.call("list_material_files", {"folder_id": st["folder"]}); return len(fl.get("list", []) if isinstance(fl, dict) else fl)
        def upload(path):
            r = tf.call("upload_material_file", {"file_path": str(path), "folder_id": st["folder"], "content_type": 2}, timeout=1800)
            if not r.get("file_id"): raise TakeFlowError("上传没成功：" + json.dumps(r, ensure_ascii=False)[:200])
            st["uploaded"] = r["file_id"]; save()
        n = count()
        if n == 0 and st["folder_name"] == f"{no}-F": upload(src.resolve()); n = count()
        if n == 0:   # 同一个文件以前传过：TakeFlow 会秒传到旧目录，新目录是空的。传一份画面声音完全一样、只在末尾多一个空白块的副本
            with tempfile.TemporaryDirectory() as d:
                cp = Path(d) / f"{st['folder_name']}{src.suffix}"; shutil.copyfile(src, cp)
                with open(cp, "ab") as fh: fh.write((24).to_bytes(4, "big") + b"free" + os.urandom(16))
                upload(cp); n = count()
        if n != 1: raise Stop(f"TakeFlow 目录 {st['folder_name']} 里有 {n} 个文件，应该正好 1 个，到 TakeFlow 网页看一下")
        st["intent"] = now_bj().isoformat(timespec="seconds"); save()
        try:
            r = tf.call("create_publish_task", {"seat_ids": [seats[s]["id"]], "folder_id": st["folder"], "content_type": 2, "plan_publish_count": 1, "release_order": 1,
                                                "caption": [it["caption"]], "ai_flag": 0, "mute": False, "scheduled_time": it["bj"] + ":00"})
        except TakeFlowError as e:
            raise Stop(f"建任务时 TakeFlow 报错，结果不明：{e}。先到 TakeFlow 后台查有没有这条任务")
        if not r.get("main_task_id"): raise Stop("TakeFlow 没返回任务号，结果不明，先到后台查")
        st["main"] = str(r["main_task_id"]); save()
    tl = sub_tasks(tf, st["main"])
    if len(tl) != 1 or str(tl[0].get("seatsId")) != seats[s]["id"]: raise Stop(f"TakeFlow 任务 {st['main']} 的坐席不对，到后台取消它")
    try: content = json.loads(tl[0].get("content") or "{}").get("content")
    except ValueError: content = None
    if content is not None and content != it["caption"]: raise Stop(f"TakeFlow 任务 {st['main']} 的文案和清单不一致，到后台核对")
    st["sub"] = str(tl[0].get("taskId")); prt = tl[0].get("planRunTime"); save()
    if not st.get("feishu_row"):
        # 查有没有上次建过、但没记下来的账号行
        tag = f"[takeflow-planned:{st['main']}/{st['sub']}]"
        old = [r["record_id"] for r in load_rows(["发布核验说明", "主记录"]) if tag in flat(r.get("发布核验说明"))]
        plan_t = f"；云机实际计划 {dt.datetime.fromtimestamp(int(prt) / 1000, BJ):%Y-%m-%d %H:%M:%S}（北京）；planRunTime={prt}" if prt else ""
        st["feishu_row"] = old[0] if old else put(None, {
            "关联脚本": [{"id": rid}], "发布账号": [it["feishu_account"]], "产品": [it["feishu_product"]], "视频标题": it["caption"],
            "素材链接": f"[takeflow:{st['main']}/{st['sub']}]\n\n{it['smb_path']}\n账号：@{it['handle']}\n成片 SHA256：{it['sha256']}",
            "发布日期": it["bj"], "发布时间说明": f"洛杉矶 {it['la']}；北京时间 {it['bj']}", "发布情况": ["已定时"], "当前步骤": ["已排期"],
            "发布核验说明": f"{tag} TakeFlow 主任务 {st['main']} / 子任务 {st['sub']}{plan_t}。提交人 {local().get('name') or '未署名'}。公开后再填 TikTok 链接。"}); save()
    b = get(st["feishu_row"], "发布情况", "发布核验说明")
    if flat(b.get("发布情况")) not in ACTIVE or st["main"] not in flat(b.get("发布核验说明")): raise Stop(f"{T()}里的账号行 {st['feishu_row']} 读回来不对")
    if not st.get("done"):
        cur = get(rid, "当前步骤", "异常原因")
        if flat(cur.get("当前步骤")) == "待排期": put_check(rid, {"当前步骤": ["已排期"]})
        if LOCK in flat(cur.get("异常原因")): put_check(rid, {"异常原因": None})
        st["done"] = now_bj().isoformat(timespec="seconds"); save()
    return st
def submit_safe(tf, it, seats, c):
    try: return submit_one(tf, it, seats, c)
    except Exception:   # 还没走到「建任务」就停了：TakeFlow 上肯定没有任务，把飞书的占位还回去，别的电脑可以接着排
        f = ev_file(it["number"]); st = load_json(f, {}) or {}
        if st.get("token") and not st.get("intent"):
            try:
                if st["token"] in flat(get(it["record_id"], "异常原因").get("异常原因")): put(it["record_id"], {"异常原因": None})
                st.pop("token"); save_json(f, st)
            except (Stop, OSError, subprocess.SubprocessError): print(f"  {it['number']} 的「{LOCK}」标记没清掉，之后用 unlock 解除", flush=True)
        raise
# ---------- 第一次：一条一条来 ----------
def first_state(**kw):
    """这台电脑第一次走通用的小记事本：试跑过没有、第一条登记的是哪个编号。只记第一次，不影响别的。"""
    f = HOME / "first.json"; j = load_json(f, {}) or {}
    if any(k not in j for k in kw): j = {**kw, **j}; HOME.mkdir(parents=True, exist_ok=True); save_json(f, j)
    return j
def first_gate(todo, checked):
    """新电脑第一次用 TakeFlow：先只交 1 条，看到它公开了再放开。没人在旁边看着时，配置错了也最多错一条。"""
    past = [x for x in (load_json(f, {}) or {} for f in (HOME / "evidence").glob("*.json")) if x.get("main")]
    if checked or len(past) > 1 or not todo: return
    if not past:
        if len(todo) > 1: raise Stop(f"这台电脑第一次提交，先只交 1 条：在命令后面加 --only {todo[0]['number']}。这条公开以后，就能一次交多条")
        return
    row = past[0].get("feishu_row")
    if row and flat(get(row, "发布连接").get("发布连接")): return
    raise Stop("第一条还没确认公开，先别交下一条。到点以后运行 verify 核对，把链接写回去就放开了。已经在 TikTok 主页亲眼看到它，也可以在命令后面加 --first-checked")
def cmd_first(a):
    """只读：第一条视频走到哪一步，下一步做什么。换了对话、关了电脑，都能接着来。"""
    j = first_state(); tf = publish_kind() == "takeflow"; ads = bool(cfg().get("ads")); rows = load_rows(); no = a.number or j.get("number")
    main = next((r for r in rows if no and is_master(r) and num(r.get("脚本编号")) == no), None)
    kids = [r for r in rows if main and not is_master(r) and main["record_id"] in links(r) and flat(r.get("发布情况")) in ACTIVE]; kid = kids[0] if kids else {}
    url = flat(kid.get("发布连接")); t = planned(kid) if kid else None; when = f"北京时间 {t:%m-%d %H:%M}" if t else "排好的时间"; late = bool(t and now_bj() >= t + dt.timedelta(minutes=20))
    steps = [("体检通过，试跑过一遍", bool(j.get("tried")), "说「体检，然后试跑一遍」。看到「试跑完成」就成了"),
             ("剪好一条正式版并登记", bool(main), "先只做一条：写稿、配音、试片、正式版，再说「登记这条，先给我看预览」。看到「登记好了」就成了"),
             *([("负责人审过片", bool(main and (reviewed(main) or kid)), "说「把待审的片子给我看」，看完告诉 AI 通过，或者哪里要改")] if review_on() else []),
             ("排好发布时间", bool(kid), "说「排这一条的发布，先给我看账号、时间、文案」。" + ("看过没问题，AI 会给你一条命令，由你自己在终端运行" if tf else "看过没问题，让 AI 记下来，到点你自己发")),
             ("公开了，链接也写回记录表", bool(url), (f"到点了，说「核对刚才那条发出去没有」" if late else f"现在不用做事。等到{when}" + ("" if tf else "自己在 TikTok 上发出去") + "，过 20 分钟再说「核对刚才那条发出去没有」"))]
    if ads: steps.append(("加进广告计划", bool(flat(kid.get("广告绑定情况")) and flat(kid.get("广告素材添加状态"))), "说「把刚公开的这条加进广告，点确认前先给我看计划名」"))
    now = next((i for i, x in enumerate(steps) if not x[1]), None)
    print("第一条视频" + (f"（编号 {no}）" if main else "") + "：" + ("全部走通了，可以照平常的节奏做了。" if now is None else f"共 {len(steps)} 步，现在是第 {now + 1} 步。"))
    for i, (n, ok, tip) in enumerate(steps): print(f"{'✓' if ok else '→' if i == now else '○'} {i + 1}. {n}" + (f"\n     现在做：{tip}" if i == now else ""))
    if no and not main: print(f"注意：编号 {no} 在{T()}里找不到，可能换过表格，或者被人删了。")
    if now is not None: print("\n以上只是查看，什么都没改。卡住了看 docs/first-run.md 的「卡住了怎么办」。")
def cmd_submit(a):
    c = cfg(); j = load_json(a.plan); items = j["items"]
    if publish_kind() != "takeflow": raise Stop("现在选的是手动发布，不会用 TakeFlow。记排期用 manual；想改用 TakeFlow，先运行 start.py choose publish=takeflow")
    if a.confirm != code_of(items): raise Stop("确认码不对。清单出完之后改过的话，先运行 show 重新给人看一遍")
    if not local().get("name"): raise Stop("先运行 publish.py config --name 你的名字（会记在记录表里，几个人一起用时，知道是谁提交的）")
    if a.only: keep = set(re.split(r"[,，\s]+", a.only)); items = [x for x in items if x["number"] in keep]
    if not items: raise Stop("没有要提交的条")
    todo = [x for x in items if not (load_json(ev_file(x["number"]), {}) or {}).get("main")]
    bad = check_items(todo, c)
    first_gate(todo, a.first_checked)
    if bad: raise Stop("清单有问题，一条都没提交：\n  " + "\n  ".join(bad))
    w = legacy_block(c, now_bj())
    if w: raise Stop(w)
    if todo: FT.require(M, [k for k in FT.SPEC if k not in FT.READ_ONLY and not k.startswith("广告")])   # 先确认写得进飞书，再去 TakeFlow 建任务
    ok, fail = [], []
    with TakeFlow() as tf:
        seats = seat_ids(tf); miss = sorted({str(x["seat"]) for x in items} - set(seats))
        if miss: raise Stop(f"TakeFlow 里没有 {'、'.join(miss)} 号坐席（退租或换号了？），一条都没提交")
        for i, it in enumerate(items):
            w = legacy_block(c, now_bj())
            if w: fail += [(x["number"], w) for x in items[i:]]; break
            try: st = submit_safe(tf, it, seats, c); ok.append(it); print(f"✓ {it['number']}  TakeFlow {st['main']}  @{it['handle']}  北京 {it['bj']}", flush=True)
            except (Stop, TakeFlowError, TimeoutError, OSError, subprocess.SubprocessError, KeyError) as e:
                m = f"{type(e).__name__} {e}" if not isinstance(e, (Stop, TakeFlowError)) else str(e)
                if "1005008021" in m: m = "TakeFlow 云盘满了：到网页素材库删掉已经公开的旧素材，再重新运行这条命令"
                fail.append((it["number"], m)); print(f"✗ {it['number']}  {m}", flush=True)
                if "云盘满" in m or isinstance(e, TimeoutError): fail += [(x["number"], "前一条出问题，后面的先没动") for x in items[i + 1:]]; break
    print(f"\n定时成功 {len(ok)} 条，没成功 {len(fail)} 条。定时不等于公开，到点后运行 verify 核对。")
    return 1 if fail else 0

def norm(t): return re.sub(r"[^0-9a-z]+", " ", re.sub(r"#\S+", " ", str(t or "")).lower()).strip()
def cap_match(a, b):
    k = min(len(a), len(b)); return k >= 15 and (a == b or (k >= 30 and a[:k] == b[:k]))
def planned(r):
    """计划时刻：优先云机实际计划（planRunTime），其次飞书「发布日期」。"""
    m = re.search(r"planRunTime=(\d{12,})", flat(r.get("发布核验说明"))); return dt.datetime.fromtimestamp(int(m.group(1)) / 1000, BJ) if m else bj_of(r.get("发布日期"))
def accounts(c):
    """要核对的账号：能排期的坐席，加上 other_accounts 里只核对、不排期的。"""
    return [*c["seats"].values(), *(c.get("other_accounts") or [])]
def known_id(r):
    """网页定时的，TikTok 当场就给了视频号，记在「发布核验说明」里。"""
    m = re.search(r"\[web-studio-planned:(\d+)\]", flat(r.get("发布核验说明"))); return m.group(1) if m else None
def due_rows(rows, c, now, days):
    seat_of = {s["feishu_account"]: s for s in accounts(c)}; out = []
    for r in rows:
        if is_master(r) or flat(r.get("发布情况")) not in WAITING or flat(r.get("发布账号")) not in seat_of: continue
        t = planned(r)
        if t is None or not now - dt.timedelta(days=days) <= t <= now - dt.timedelta(minutes=20): continue
        k = re.search(r"\[takeflow-planned:(\d+)/(\d+)\]", flat(r.get("发布核验说明")))
        out.append({"rid": r["record_id"], "t": t, "handle": seat_of[flat(r.get("发布账号"))]["handle"], "cap": flat(r.get("视频标题")), "main": k and k.group(1), "sub": k and k.group(2), "vid": known_id(r), "manual": BY_HAND in flat(r.get("发布核验说明"))})
    return sorted(out, key=lambda x: x["t"])
def match_public(due, vids, used):
    """文案对上、发布时间在计划后 -5 到 60 分钟、行和视频互为唯一，才算同一条。"""
    cand = {d["rid"]: [v for v in vids.get(d["handle"], []) if v["id"] not in used and (v["id"] == d.get("vid") if d.get("vid") else cap_match(norm(d["cap"]), norm(v["desc"])) and v["t"]
                       and dt.timedelta(minutes=-5) <= v["t"] - d["t"] <= dt.timedelta(minutes=60))] for d in due}
    n = {}
    for vs in cand.values():
        for v in vs: n[v["id"]] = n.get(v["id"], 0) + 1
    return {rid: vs[0] for rid, vs in cand.items() if len(vs) == 1 and n[vs[0]["id"]] == 1}
def id_time(vid):
    """TikTok 视频号的前半段就是创建时刻，实测都在计划时间后几分钟内。"""
    n = int(vid) >> 32; return dt.datetime.fromtimestamp(n, BJ) if 1_400_000_000 < n < 4_000_000_000 else None
def match_links(due, urls, used):
    """链接 → 账号行：同账号、视频时刻在计划前 5 分钟到后 30 分钟（手动发的放宽到前 12 小时到后 24 小时）、互为唯一。返回 ({行: 链接}, 没对上的 [(链接, 原因)])。"""
    hit, left, n = {}, [], {}
    for u, h, v in urls:
        t = id_time(v)
        if v in used: continue   # 已经填过，正常
        c = [d for d in due if d.get("vid") == v and d["handle"].lower() == h.lower()] or [d for d in due if not d.get("vid") and d["handle"].lower() == h.lower() and t and (dt.timedelta(hours=-12) <= t - d["t"] <= dt.timedelta(hours=24) if d.get("manual") else dt.timedelta(minutes=-5) <= t - d["t"] <= dt.timedelta(minutes=30))]
        if len(c) == 1: hit.setdefault(c[0]["rid"], []).append(u)
        elif c: left.append((u, "对上了不止一行，用 mark 单独写"))
    for rid in [r for r, us in hit.items() if len(us) > 1]: left += [(u, "同一行对上了不止一个视频，用 mark 单独写") for u in hit.pop(rid)]
    return {r: us[0] for r, us in hit.items()}, left
def public_videos(tf, handles):
    vids, unread = {}, {}
    for h in handles:
        try:
            j = tf.call("query_tiktok_play_data", {"username": h}, timeout=90); vids[h] = []
            for v in j.get("videos") or []:
                if v.get("private") or not v.get("video_id"): continue
                vid = str(v["video_id"]); vids[h].append({"id": vid, "desc": v.get("desc") or "", "t": (id_time(vid) if vid.isdigit() else None) or bj_of(v.get("posted_at"))})
        except (TakeFlowError, TimeoutError) as e: unread[h] = str(e).splitlines()[0][:80]
        time.sleep(1.5)
    return vids, unread
STATUS = {"0": "还在排队", "1": "执行中", "2": "已发出", "3": "失败", "4": "超时", "5": "已取消", "6": "取消中", "7": "结果未知"}
def cmd_verify(a):
    c = cfg(); rows = load_rows(); now = now_bj(); due = due_rows(rows, c, now, a.days)
    if not due: print("没有到点还没核对的视频。"); return 0
    used = {v for r in rows for _, v in TT.findall(flat(r.get("发布连接")))}
    for d in due: d["st"] = None
    vids, unread = {}, {}
    def takeflow():   # 核对不是非要 TakeFlow：没装、没登录，就全部改成让人看主页
        try: return TakeFlow()
        except (Stop, TakeFlowError, TimeoutError, OSError) as e: print(f"没连上 TakeFlow（{str(e).splitlines()[0][:80]}），改成看主页核对，一样能补链接。"); return contextlib.nullcontext()
    with (takeflow() if any(d["main"] for d in due) else contextlib.nullcontext()) as tf:
        for d in due if tf else []:
            if d["main"]:
                try: x = next((x for x in sub_tasks(tf, d["main"]) if str(x.get("taskId")) == d["sub"]), None); d["st"] = x and str(x.get("status")); d["pub"] = x and str(x.get("publishStatus"))
                except (TakeFlowError, TimeoutError): pass
        if tf: vids, unread = public_videos(tf, sorted({d["handle"] for d in due}))
    hit = match_public(due, vids, used); done, bad, ask = [], [], []
    for d in due:
        d["url"] = f"https://www.tiktok.com/@{d['handle']}/video/{hit[d['rid']]['id']}" if d["rid"] in hit else ""
        if d["url"]: d["r"] = "已公开"; done.append(d)
        elif d["st"] in ("3", "4", "5"): d["r"] = f"TakeFlow {STATUS[d['st']]}，主页{'没读到' if d['handle'] in unread else '最近 10 条里没有'}"; bad.append(d)
        elif d["vid"]: d["r"] = "网页定时的，用无痕窗口打开这个链接，能播放才算公开"; d["url"] = f"https://www.tiktok.com/@{d['handle']}/video/{d['vid']}"; ask.append(d)
        elif d["manual"]: d["r"] = "手动发的，把视频链接给我就能记上"; ask.append(d)
        else: d["r"] = f"TakeFlow {STATUS.get(d['st'], '查不到')}，要人到主页找"; ask.append(d)
    p = out_dir("verify") / "核对结果.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["账号行", "账号", "计划时间（北京）", "结果", "链接", "文案"])
        w.writerows([[d["rid"], "@" + d["handle"], f"{d['t']:%Y-%m-%d %H:%M}", d["r"], d["url"], d["cap"]] for d in due])
    print(f"到点 {len(due)} 条：确认公开 {len(done)}，没发出去 {len(bad)}，要人看 {len(ask)}")
    for d in done + bad + ask: print(f"  {d['r']}  @{d['handle']}  北京 {d['t']:%m-%d %H:%M}  {d['rid']}  {d['url'] or d['cap'][:50]}")
    for h in unread: print(f"  @{h} 的公开数据没读到（第三方接口不可用），这不代表没发")
    if any(d["vid"] for d in ask): print("\n网页定时的：能播放的，把上面的链接交给 links 命令写回；打不开的先放着，到 TikTok Studio 看还在不在排队。")
    look = [d for d in ask + bad if not d["vid"]]
    if look:
        print("\n打开这些主页，把最近的视频链接复制出来（多复制几条没关系），交给 links 命令自动对：")
        for h in sorted({d["handle"] for d in look}): print(f"  https://www.tiktok.com/@{h}   找北京时间 " + "、".join(f"{d['t']:%m-%d %H:%M}" for d in look if d["handle"] == h))
    if done and not a.write: print(f"\n确认公开的还没写回{T()}。加 --write 写回。")
    n = 0
    for d in done if a.write else []:
        try: mark(d["rid"], d["url"], rows, c); n += 1
        except Stop as e: print(f"  ✗ {d['rid']} {e}")
    if a.write: print(f"写回{T()}「已发布」{n} 条。")
    print(f"结果表：{p}")
def why_no_match(h, v, c, due):
    """链接没对上任何一行时，说清楚是哪里不对。"""
    if h.lower() not in {s["handle"].lower() for s in accounts(c)}: return f"@{h} 不是配置里的账号，看看是不是贴错了"
    t = id_time(v)
    if not t: return "视频号不对，看不出是什么时候发的。链接可能没复制完整"
    mine = [d["t"] for d in due if d["handle"].lower() == h.lower()]
    if not mine: return f"这个视频是北京 {t:%Y-%m-%d %H:%M} 发的，但 @{h} 现在没有到点待填链接的行。排期时间过了 20 分钟才能填"
    return f"这个视频是北京 {t:%Y-%m-%d %H:%M} 发的，和 @{h} 的排期时间差太远（最近的是 {min(mine, key=lambda x: abs(x - t)):%Y-%m-%d %H:%M}）"
def cmd_links(a):
    text = "\n".join(Path(x).read_text(encoding="utf-8") if len(x) < 300 and Path(x).is_file() else x for x in a.links)
    urls = sorted({(m.group(0), m.group(1), m.group(2)) for m in TT.finditer(text)})
    if not urls: raise Stop("没看到完整的视频链接，要像 https://www.tiktok.com/@账号/video/数字")
    c = cfg(); rows = load_rows(); due = due_rows(rows, c, now_bj(), a.days); used = {v for r in rows for _, v in TT.findall(flat(r.get("发布连接")))}
    hit, left = match_links(due, urls, used); by = {d["rid"]: d for d in due}; n = 0
    print(f"收到 {len(urls)} 个链接，对上 {len(hit)} 行；还有 {len(due) - len(hit)} 行到点了没对上")
    for rid, u in hit.items(): print(f"  @{by[rid]['handle']}  北京 {by[rid]['t']:%Y-%m-%d %H:%M}  {rid}  {u}\n      {by[rid]['cap'][:70]}")
    seen = set(hit.values()) | {u for u, _ in left}; left += [(u, why_no_match(h, v, c, due)) for u, h, v in urls if u not in seen and v not in used]
    for u, h, v in urls:
        if v in used: print(f"  · {u}  以前填过了，不用再填")
    for u, w in left: print(f"  ✗ 没对上：{u}\n      {w}")
    if hit and not a.write: print(f"\n还没写回{T()}。加 --write 写回。")
    for rid, u in hit.items() if a.write else []:
        try: mark(rid, u, rows, c); n += 1
        except Stop as e: print(f"  ✗ {rid} {e}")
    if a.write: print(f"写回{T()}「已发布」{n} 条。")
    return 1 if (left and not hit) or (a.write and n < len(hit)) else 0
def mark(rid, url, rows, c, time_checked=True):
    m = TT.fullmatch(url.split("?")[0].strip())
    if not m: raise Stop("要完整的 TikTok 视频链接，像 https://www.tiktok.com/@账号/video/数字")
    url = m.group(0); r = get(rid, "主记录", "发布情况", "发布连接", "关联脚本", "发布账号", "发布日期", "发布核验说明")
    if is_master(r): raise Stop("这是脚本的主记录，要填的是账号那一行")
    want = next((s["handle"] for s in accounts(c) if s["feishu_account"] == flat(r.get("发布账号"))), None)
    if want and want.lower() != m.group(1).lower(): raise Stop(f"链接是 @{m.group(1)} 的，这一行是 @{want} 的")
    p, v = planned(r), id_time(m.group(2)); time_checked = time_checked or known_id(r) == m.group(2)
    if not time_checked and p and not v: raise Stop("视频号不对，看不出是什么时候发的。链接可能没复制完整，到 TikTok 重新复制一次")
    if not time_checked and p and v and not dt.timedelta(minutes=-5) <= v - p <= dt.timedelta(minutes=60):
        raise Stop(f"这个视频是北京 {v:%Y-%m-%d %H:%M} 发的，这一行计划是 {p:%Y-%m-%d %H:%M}，多半不是同一条。确认没错再加 --time-checked")
    if any(x["record_id"] != rid and f"/video/{m.group(2)}" in flat(x.get("发布连接")) for x in rows): raise Stop("这个视频链接已经填在别的行")
    if flat(r.get("发布情况")) not in ACTIVE: raise Stop(f"这一行现在是「{flat(r.get('发布情况'))}」")
    if flat(r.get("发布情况")) in WAITING:   # 先链接、后状态：改成「已发布」时飞书会往群里发带链接的卡片
        put_check(rid, {"发布连接": url}); put_check(rid, {"发布情况": ["已发布"], "当前步骤": ["已发布"]})
    elif m.group(2) not in flat(r.get("发布连接")): raise Stop("这一行已发布，但填的是另一个链接")
    for x in links(r):
        if flat(get(x, "当前步骤").get("当前步骤")) in ("已排期", "待排期"): put_check(x, {"当前步骤": ["已发布"]})
    print(f"  ✓ 已写回 {rid} {url}")
def cmd_mark(a): mark(a.record_id, a.url, load_rows(["发布连接"]), cfg(), a.time_checked)
def cmd_manual(a):
    """不用 TakeFlow 时：把看过的排期记进记录表，到点由人自己发。不发布任何东西。"""
    c = cfg(); items = (load_json(a.plan) or {}).get("items") or []
    if a.confirm != code_of(items): raise Stop("确认码不对。清单改过的话，先运行 show 重新给人看一遍")
    if a.only: keep = set(re.split(r"[,，\s]+", a.only)); items = [x for x in items if x["number"] in keep]
    if not items: raise Stop("没有要记的条")
    bad = check_items(items, c)
    if bad: raise Stop("清单有问题，一条都没记：\n  " + "\n  ".join(bad))
    FT.require(M, [k for k in FT.SPEC if k not in FT.READ_ONLY and not k.startswith("广告")]); ok = 0
    opts = FT.read_fields(M).get(col("发布情况"), {}).get("options") or []; wait = BY_HAND_WAIT if any(o.get("name") == shown("发布情况", BY_HAND_WAIT) for o in opts) else "已定时"
    for it in items:
        rows = load_rows(); rid = it["record_id"]; me = next((r for r in rows if r["record_id"] == rid), {}); occ = occupancy(rows, c)[0]
        why = dup_reasons(rows, rid, it["sha256"], it["script_number"], c)
        if flat(me.get("当前步骤")) != "待排期": why.append(f"步骤不是「{shown('当前步骤', '待排期')}」")
        if review_on() and not reviewed(me): why.append("还没过审片，或审过以后换了成片")
        if flat(me.get("异常原因")).strip(): why.append("「异常原因」有内容")
        if (str(it["seat"]), it["bj"]) in occ: why.append("这个账号这个时间已经有别的视频")
        if why: print(f"✗ {it['number']}  {'；'.join(why)}"); continue
        new = put(None, {"关联脚本": [{"id": rid}], "发布账号": [it["feishu_account"]], "产品": [it["feishu_product"]], "视频标题": it["caption"], "素材链接": f"{it['smb_path']}\n账号：@{it['handle']}\n成片 SHA256：{it['sha256']}",
                         "发布日期": it["bj"], "发布时间说明": f"洛杉矶 {it['la']}；北京时间 {it['bj']}", "发布情况": [wait], "当前步骤": ["已排期"], "发布核验说明": f"{BY_HAND} 到点由人自己发，发完填 TikTok 链接。"})
        if flat(get(new, "发布情况").get("发布情况")) != wait: raise Stop(f"{T()}里的账号行 {new} 读回来不对")
        put_check(rid, {"当前步骤": ["已排期"]}); ok += 1
        print(f"✓ {it['number']}  北京 {it['bj']}  @{it['handle']}  账号行 {new}\n    视频：{local_path(it['smb_path'], c)}\n    文案：{it['caption']}")
    print(f"\n记好 {ok} 条，没记 {len(items) - ok} 条。" + ("**还没有发布**，到点在 TikTok 上自己发。发完把视频链接给我，用 links 记上。" if ok else "这次什么都没写，原因见上面。")); return 0 if ok == len(items) else 1
def cmd_web(a):
    """自己在 TikTok 网页上定时好的，记进记录表，到点才核对得到。只记，不发布。"""
    c = cfg(); m = TT.search(a.url)
    if not m: raise Stop("要完整的 TikTok 视频链接，像 https://www.tiktok.com/@账号/video/数字。在 TikTok Studio 的作品列表里能复制到")
    acc = next((x for x in accounts(c) if x["handle"].lower() == m.group(1).lower()), None)
    if not acc: raise Stop(f"@{m.group(1)} 不是配置里的账号")
    try: la = dt.datetime.strptime(a.la, "%Y-%m-%d %H:%M")
    except ValueError: raise Stop("时间写成洛杉矶时间，例如 --la \"2030-01-15 08:00\"") from None
    t = la_to_bj(la.date(), la.strftime("%H:%M")); bj = f"{t:%Y-%m-%d %H:%M}"; rows = load_rows(); hit = [r for r in rows if is_master(r) and num(r.get("脚本编号")) == a.number]
    if len(hit) != 1: raise Stop(f"编号 {a.number} 的主记录有 {len(hit)} 行，应该正好 1 行")
    r = hit[0]; rid = r["record_id"]; f = final_of(r, a.number); why = dup_reasons(rows, rid, f[1] if f else "", a.number, c)
    if any(m.group(2) in flat(x.get("发布核验说明")) + flat(x.get("发布连接")) for x in rows): raise Stop("这个视频已经记过了，没有重复写")
    if flat(r.get("当前步骤")) != "待排期": why.append(f"步骤现在是「{shown('当前步骤', flat(r.get('当前步骤')))}」，不是「{shown('当前步骤', '待排期')}」")
    if any(planned(x) == t and flat(x.get("发布账号")) == acc["feishu_account"] and flat(x.get("发布情况")) in WAITING for x in rows): why.append("这个账号这个时间已经记了别的视频")
    if why: raise Stop("；".join(why))
    print(f"记一条网页定时：{a.number}  @{acc['handle']}\n洛杉矶 {a.la}，北京 {bj}\n文案：{a.caption}\n链接：{m.group(0)}")
    if review_on() and not reviewed(r): print("提醒：这一版没有审片通过的记录。已经定时的不受影响，请负责人补看一眼")
    if not a.write: print(f"\n以上是预览，还没有写进{T()}。用户说可以，再加 --write。"); return 0
    p = {"关联脚本": [{"id": rid}], "发布账号": [acc["feishu_account"]], "视频标题": a.caption, "素材链接": f"{f[0] if f else ''}\n账号：@{acc['handle']}\n成片 SHA256：{f[1] if f else ''}", "发布日期": bj, "发布时间说明": f"洛杉矶 {a.la}；北京时间 {bj}",
         "发布情况": ["已定时"], "当前步骤": ["已排期"], "发布核验说明": f"[web-studio-planned:{m.group(2)}] TikTok 网页自己定时，{local().get('name') or '本人'} 记。公开后再填发布链接。"}
    if flat(r.get("产品")): p["产品"] = [flat(r.get("产品"))]
    FT.require(M, list(p)); new = put(None, p)
    if flat(get(new, "发布情况").get("发布情况")) != "已定时": raise Stop(f"{T()}里的账号行 {new} 读回来不对")
    put_check(rid, {"当前步骤": ["已排期"]}); print(f"\n✓ 记好了，账号行 {new}。到点以后 verify 会列出它")
def cmd_hold(a):
    if bool(a.reason) == a.clear: raise Stop("写 --reason 原因 拦住，或 --clear 放行，二选一")
    hit = [r for r in load_rows(["脚本编号", "主记录", "异常原因"]) if is_master(r) and num(r.get("脚本编号")) == a.number]
    if len(hit) != 1: raise Stop(f"编号 {a.number} 找到 {len(hit)} 行，应该正好 1 行")
    if LOCK in flat(hit[0].get("异常原因")): raise Stop("这一条正在提交，不能改。提交断了的话用 unlock")
    put_check(hit[0]["record_id"], {"异常原因": a.reason}); print(f"✓ {a.number} " + ("放行了，下次会排" if a.clear else f"拦住了，不会被排：{a.reason}"))
def cmd_requeue(a):
    rows = load_rows(); r = next((x for x in rows if x["record_id"] == a.record_id), None)
    if not r or is_master(r): raise Stop("找不到这个账号行")
    if flat(r.get("发布情况")) not in WAITING: raise Stop(f"这一行现在是「{flat(r.get('发布情况'))}」，不能退回")
    k = re.search(r"\[takeflow-planned:(\d+)/(\d+)\]", flat(r.get("发布核验说明")))
    hand = BY_HAND in flat(r.get("发布核验说明"))
    if not k and not hand: raise Stop("这一行没有 TakeFlow 任务号，不能自动退回")
    if hand:
        if not a.profile_checked: raise Stop("先打开账号主页看一眼，确认这条没发出去，再加 --profile-checked")
        put_check(a.record_id, {"发布情况": ["不发布"]})
        for m in links(r):
            if flat(get(m, "当前步骤").get("当前步骤")) == "已排期": put_check(m, {"当前步骤": ["待排期"]})
        print("已退回，下次 plan 会重新排。"); return
    with TakeFlow() as tf: x = next((x for x in sub_tasks(tf, k.group(1)) if str(x.get("taskId")) == k.group(2)), None)
    s = x and str(x.get("status"))
    if s not in ("3", "4", "5"): raise Stop(f"TakeFlow 状态是「{STATUS.get(s, '查不到')}」，不是失败、超时或取消，不能退回（会发两遍）")
    if s != "5":
        if not a.profile_checked: raise Stop("TakeFlow 记失败或超时，视频也可能其实发出去了。先打开账号主页看一眼，确认没有，再加 --profile-checked")
        t = bj_of(r.get("发布日期"))
        if t and now_bj() < t + dt.timedelta(hours=2): raise Stop("离计划时间不到 2 小时，再等等，TakeFlow 可能还在处理")
    note = flat(r.get("发布核验说明")).rstrip() + f"\n[takeflow-timeout:{k.group(1)}/{k.group(2)}] {STATUS[s]}，没发出，{now_bj():%m-%d %H:%M} 由 {local().get('name') or '未署名'} 退回重排"
    put_check(a.record_id, {"发布情况": ["不发布"], "发布核验说明": note})
    for m in links(r):
        others = [y for y in rows if y["record_id"] != a.record_id and not is_master(y) and m in links(y) and flat(y.get("发布情况")) in ACTIVE]
        if not others and flat(get(m, "当前步骤").get("当前步骤")) == "已排期": put_check(m, {"当前步骤": ["待排期"]})
    for f in (HOME / "evidence").glob("*.json"):
        st = load_json(f, {})
        if st.get("main") == k.group(1): st["closed"] = now_bj().isoformat(timespec="seconds"); save_json(f, st)
    print("已退回，下次 plan 会重新排。")
def cmd_unlock(a):
    if not a.takeflow_checked: raise Stop("先到 TakeFlow 后台看这条有没有建成任务。确认没有，再加 --takeflow-checked")
    rows = load_rows(["脚本编号", "主记录", "异常原因"]); al = {v: k for k, v in cfg()["number_alias"].items()}
    hit = [r for r in rows if is_master(r) and LOCK in flat(r.get("异常原因")) and (r["record_id"] == al.get(a.number) or num(r.get("脚本编号")) == a.number)]
    if len(hit) != 1: raise Stop(f"找到 {len(hit)} 行带「{LOCK}」标记，应该正好 1 行")
    put_check(hit[0]["record_id"], {"异常原因": None}); f = ev_file(a.number); st = load_json(f, {}) or {}
    if st and not st.get("main"): st["closed"] = now_bj().isoformat(timespec="seconds"); save_json(f, st)
    print("已解除，下次 plan 会重新排。")
def cmd_config(a):
    l = local()
    for k, v in (("share_root", a.share_root), ("takeflow", a.takeflow), ("lark", a.lark), ("name", a.name), ("node", a.node), ("out", a.out)):
        if v: l[k] = v
    save_json(LOCAL, l); print(json.dumps(l, ensure_ascii=False, indent=1))
def cmd_table(a): return FT.run(M, a.write, a.map, a.map_option)
def cmd_doctor(a):
    c = cfg(); bad = 0
    def chk(name, fn, fix):
        nonlocal bad
        if a.only and name != a.only: return
        try: print(f"✓ {name}：{fn()}")
        except Exception as e: bad += 1; print(f"✗ {name}：{str(e).splitlines()[0][:200] if str(e) else type(e).__name__}\n    怎么办：{fix}")
    def py():
        if sys.version_info < (3, 9): raise Stop(sys.version.split()[0])
        return sys.version.split()[0]
    def feishu():   # 记录表：飞书、Notion 或本机
        r = FT.inspect(M, c, FT.read_fields(M), skip=FT.ready(M, c))
        if not r["ok"]: raise Stop("能读到表格，但列或选项还不满足")
        return f"{T()}能读，{len(FT.SPEC)} 列的类型和选项都对得上"
    def tfc():
        with TakeFlow() as tf:
            i = tf.call("get_server_info")
            if i.get("token_expired") and not i.get("refresh_token_present"): raise Stop("登录过期了")
            s = seat_ids(tf); miss = [x for x in c["seats"] if x not in s]
            if miss: raise Stop("缺坐席：" + "、".join(miss) + " 号")
            return f"连接器 {i.get('version')}，{len(c['seats'])} 个可发坐席都在"
    def share():
        p = Path(local().get("share_root") or c["share_prefix"])
        if not p.is_dir(): raise Stop(f"打不开 {p}")
        return str(p)
    def who():
        if not local().get("name"): raise Stop("还没填")
        return local()["name"]
    chk("Python", py, "装 3.9 或更新的 Python")
    chk("记录表", feishu, "连不上就运行 start.py connect，步骤见 docs/connect.md；列或选项不满足就运行 publish.py table，看缺什么")
    if publish_kind() == "takeflow" or a.only == "TakeFlow": chk("TakeFlow", tfc, "装 Node.js 18+ 和 TakeFlow 本地连接器，运行它的一键安装，用你的 TakeFlow 账号登录；连接器不在默认位置时 publish.py config --takeflow <文件夹>")
    chk("素材盘", share, "先连上素材盘（config.json 的 share_prefix）；Windows 或挂载位置不同时 publish.py config --share-root <这台电脑上的位置>")
    if table_kind() != "local" or a.only == "你的名字": chk("你的名字", who, "publish.py config --name 你的名字")
    if a.only: return 1 if bad else 0
    print("\n连接检查通过，尚未验证写权限和真实发布。" if not bad else f"\n还差 {bad} 项。"); return 1 if bad else 0

def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except AttributeError: pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); s = p.add_subparsers(dest="cmd", required=True)
    def add(n, f, *args):
        q = s.add_parser(n); q.set_defaults(fn=f)
        for x, kw in args: q.add_argument(x, **kw)
    flag = {"action": "store_true"}
    add("doctor", cmd_doctor, ("--only", {}))
    add("bind", cmd_bind)
    add("table", cmd_table, ("--write", flag), ("--map", {"action": "append"}), ("--map-option", {"action": "append"}))
    add("config", cmd_config, *[(x, {}) for x in ("--share-root", "--takeflow", "--lark", "--name", "--node", "--out")])
    add("plan", cmd_plan, ("--max", {"type": int}), ("--product", {}), ("--only", {}), ("--start", {}), ("--no-file-check", flag))
    add("show", cmd_show, ("plan", {}))
    add("submit", cmd_submit, ("plan", {}), ("--confirm", {"required": True}), ("--only", {}), ("--first-checked", flag))
    add("first", cmd_first, ("--number", {}))
    add("manual", cmd_manual, ("plan", {}), ("--confirm", {"required": True}), ("--only", {}))
    add("hold", cmd_hold, ("number", {}), ("--reason", {}), ("--clear", flag))
    add("verify", cmd_verify, ("--days", {"type": int, "default": 30}), ("--write", flag))
    add("web", cmd_web, ("number", {}), ("url", {}), ("--la", {"required": True, "help": "洛杉矶时间，2030-01-15 08:00"}), ("--caption", {"required": True}), ("--write", flag))
    add("links", cmd_links, ("links", {"nargs": "+"}), ("--days", {"type": int, "default": 30}), ("--write", flag))
    add("mark", cmd_mark, ("record_id", {}), ("url", {}), ("--time-checked", flag))
    add("requeue", cmd_requeue, ("record_id", {}), ("--profile-checked", flag))
    add("unlock", cmd_unlock, ("number", {}), ("--takeflow-checked", flag))
    a = p.parse_args(argv)
    try: return a.fn(a) or 0
    except (Stop, TakeFlowError, TimeoutError) as e: print(f"停：{e}", file=sys.stderr); return 2
def unlock_dir(lock):
    """有的 AI 工具不让程序直接删文件夹，删不掉就挪走，别让已经写成功的命令报错，也别把下一条命令挡住。"""
    try:lock.rmdir()
    except OSError:
        try:lock.rename(Path(tempfile.mkdtemp(prefix="old-lock-",dir=lock.parent))/lock.name)
        except OSError:print(f"注意：上面的结果已经完成。锁文件夹没清掉，请手动删除：{lock}",file=sys.stderr)
def cli(fn):
    # Offline by default. A switch is only a safety interlock, not a grant of authority.
    os.umask(0o077)
    op=sys.argv[1] if len(sys.argv)>1 else ""
    if op in ("-h","--help","config","bind") or not op:return fn()
    changes=op in ("submit","manual","hold","release","mark","unlock","requeue") or any(x.startswith("--w") for x in sys.argv[2:])
    if changes:
        # 提交会真的发出去，unlock 和 requeue 用错会重复发：这三个要本人在终端确认。其余的先预览、用户在对话里同意即可。
        if op in ("submit","unlock","requeue") and (not sys.stdin.isatty() or not typed("核对过本批清单和 TakeFlow 了吗？确认执行就输入 "+op+"，再按回车：",(op,))):
            print("未确认，没有执行。这一步要本人在自己的终端里运行",file=sys.stderr);return 2
        HOME.mkdir(parents=True,exist_ok=True)
        lock=HOME/"video-operation.lock"
        try:lock.mkdir()
        except FileExistsError:
            print("存在在途操作或上次异常退出，请先人工核对",file=sys.stderr);return 2
        try:
            check_user()
            return fn()
        except Stop as exc:
            print(str(exc),file=sys.stderr);return 2
        finally:unlock_dir(lock)
    return fn()
if __name__ == "__main__": sys.exit(cli(main))
