"""飞书以外的记录表：Notion 数据库，和不用登录的本机记录表。

两种都收、都交和飞书一样的数据：文本是字符串，单选多选是名字列表，日期是「2030-01-05 08:00」（北京时间）或带时区的时刻，关联是 [{"id": 行号}]。
"""
import csv, json, os, re, secrets, time, urllib.error, urllib.request

NAMES = {"feishu": "飞书", "notion": "Notion", "local": "本机记录表"}


# ---------- 本机记录表：一个文件，不用账号，不联网 ----------
class Local:
    """数据在资料夹的「记录表.json」。每次写完另存一份「记录表（只供查看）.csv」，用 Excel 打开看。"""
    id = "local"
    def __init__(self, P): self.P = P; self.file = P.profile_dir() / "记录表.json"; self.csv = P.profile_dir() / "记录表（只供查看）.csv"
    def _load(self):
        if not self.file.exists(): return []
        try: rows = json.loads(self.file.read_text(encoding="utf-8"))["rows"]
        except (OSError, ValueError, KeyError, TypeError): raise self.P.Stop(f"记录表读不了：{self.file}。不要新建，先找回同文件夹里的 记录表.json.bak") from None
        return rows
    def _save(self, rows):
        if self.file.exists(): os.replace(self._copy(), self.file.with_name("记录表.json.bak"))
        self.P.save_json(self.file, {"rows": rows}); names = [self.P.col(k) for k in self.P.FT.SPEC]
        try:
            with open(self.csv, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f); w.writerow(["行号"] + names)
                for r in rows: w.writerow([r["record_id"]] + [self._cell(r.get(n)) for n in names])
        except OSError: print(f"（{self.csv.name} 正被别的软件打开，这次没更新。记录已经存好）")
    def _copy(self): t = self.file.with_name("记录表.json.old"); t.write_bytes(self.file.read_bytes()); return t
    def _cell(self, v):
        if v is True: return "是"
        if isinstance(v, list): return "、".join(str(x.get("id")) if isinstance(x, dict) else str(x) for x in v)
        s = "" if v in (None, False) else str(v); return "\t" + s if re.fullmatch(r"\d{10,}", s) or s.startswith(("=", "+", "-", "@")) else s
    def fields(self):
        """本机表的列由本工具定，永远是齐的。"""
        P, c = self.P, self.P.cfg(); return {P.col(k): P.FT.definition(P, c, k, P.col(k)) for k in P.FT.SPEC}
    def create(self, defs): pass
    def rows(self, names): return [{"record_id": r["record_id"], **{n: r.get(n) for n in names}} for r in self._load()]
    def get(self, rid, names): return next((r for r in self.rows(names) if r["record_id"] == rid), None)
    def put(self, rid, payload):
        rows = self._load(); r = next((x for x in rows if x["record_id"] == rid), None)
        if rid and not r: raise self.P.Stop(f"记录表里没有这一行 {rid}")
        if not r: r = {"record_id": "row" + secrets.token_hex(5)}; rows.append(r)
        r.update(payload); self._save(rows); return r["record_id"]


# ---------- Notion ----------
API, VERSION = "https://api.notion.com/v1/", "2026-03-11"
KIND = {"title": "text", "rich_text": "text", "select": "select", "status": "select", "multi_select": "select", "checkbox": "checkbox", "date": "datetime", "relation": "link"}

def find_id(text):
    """从网址或编号里取出 32 位编号。网址里 ?v= 后面那串是视图，不要。"""
    m = re.findall(r"[0-9a-f]{32}", str(text or "").split("?")[0].split("#")[0].replace("-", "").lower()); return m[-1] if m else ""

class Notion:
    def __init__(self, P): self.P = P; self.conf = P.cfg().get("notion") or {}; self._id = None; self._props = None
    @staticmethod
    def key_file(P): return P.HOME / "notion.key"
    def key(self):
        k = os.environ.get("NOTION_TOKEN") or (self.key_file(self.P).read_text(encoding="utf-8").strip() if self.key_file(self.P).is_file() else "")
        if not k: raise self.P.Stop("还没连上 Notion。请本人在终端运行 python3 start.py connect notion，照 docs/connect.md 做")
        return k
    def api(self, method, path, body=None, key=None):
        """读取遇到限流或临时故障会等一等再读；写入只在 Notion 明确说「太快、没收」时重发，其余一律停下，免得写两遍。"""
        P, read = self.P, method == "GET" or path.endswith("/query")
        req = urllib.request.Request(API + path, None if body is None else json.dumps(body).encode(), method=method,
                                     headers={"Authorization": "Bearer " + (key or self.key()), "Notion-Version": VERSION, "Content-Type": "application/json"})
        for i in range(5):
            wait = 0
            try:
                with urllib.request.urlopen(req, timeout=60) as r: return json.loads(r.read())
            except urllib.error.HTTPError as e:
                try: msg = json.loads(e.read()).get("message") or ""
                except (ValueError, AttributeError): msg = ""
                if e.code == 401: raise P.Stop("Notion 不认这把密钥，可能过期或重置过。请本人重新运行 python3 start.py connect notion") from None
                if e.code == 403: raise P.Stop("这个 Notion 连接的权限不够。到连接的 Configuration 里勾上读取、更新、插入内容三项") from None
                if e.code == 404: raise P.Stop("Notion 里找不到这个数据库。多半是没把连接加进去：打开数据库页面，右上角 ••• → Connections → 选你建的连接") from None
                if e.code == 429 or read and e.code >= 500: wait = min(60, float(e.headers.get("Retry-After") or 2 ** i))
                elif e.code >= 500: raise P.Stop("Notion 出故障了，不确定写进去没有。先到 Notion 看那一行，不要重复写") from None
                else: raise P.Stop(f"Notion 没有接受（{e.code}）：{msg[:200]}") from None
            except (OSError, ValueError):
                if not read: raise P.Stop("和 Notion 断开了，不确定写进去没有。先到 Notion 看那一行，不要重复写") from None
                wait = 2 ** i
            if i < 4: time.sleep(wait)
        raise P.Stop("Notion 一直没有回应，过几分钟再试")
    @property
    def id(self):
        if self._id: return self._id
        P = self.P; self.key(); pick = find_id(self.conf.get("data_source_id")); db = find_id(self.conf.get("database"))
        if not pick and not db: raise P.Stop("还不知道用哪个 Notion 数据库。把数据库的网址发给 AI，填进 config.json 的 notion.database")
        if not pick:
            try: got = self.api("GET", "databases/" + db).get("data_sources") or []
            except P.Stop as e: raise P.Stop(f"{e}。也确认一下网址是数据库自己的页面，不是装着它的那一页") from None
            if len(got) != 1: raise P.Stop("这个数据库里有几张表，要指定一张，把编号填进 config.json 的 notion.data_source_id：" + "、".join(f"{x.get('name')}（{x.get('id')}）" for x in got))
            pick = find_id(got[0]["id"])
        self._id = pick; return pick
    def props(self, fresh=False):
        if fresh or self._props is None: self._props = self.api("GET", "data_sources/" + self.id)["properties"]
        return self._props
    def fields(self):
        out = {}
        for n, p in self.props(True).items():
            t = p["type"]; x = {"name": n, "type": KIND.get(t, t)}
            if x["type"] == "select": x.update(multiple=t == "multi_select", options=[{"name": o["name"]} for o in p[t].get("options") or []])
            if t == "title": x["title"] = True
            if t == "relation" and find_id(p[t].get("data_source_id")) != self.id: x["type"] = "关联到别的表"
            out[n] = x
        return out
    def create(self, defs):
        new = {}
        for d in defs:
            t = {"text": "rich_text", "datetime": "date", "link": "relation", "select": "multi_select" if d.get("multiple") else "select"}.get(d["type"], d["type"])
            v = {"options": [{"name": self._option(o["name"])} for o in d["options"]]} if "select" in t else {"data_source_id": self.id, "type": "single_property", "single_property": {}} if t == "relation" else {}
            new[d["name"]] = {"type": t, t: v}
        self.api("PATCH", "data_sources/" + self.id, {"properties": new}); self._props = None
    def _option(self, s):
        if "," in str(s): raise self.P.Stop(f"Notion 的选项里不能有英文逗号：{s}")
        return str(s)
    def _read(self, p):
        t = p["type"]; v = p.get(t)
        if t in ("title", "rich_text"): return "".join(x.get("plain_text") or "" for x in v or [])
        if t in ("select", "status"): return [v["name"]] if v else []
        if t == "multi_select": return [x["name"] for x in v or []]
        if t == "date": return (v or {}).get("start")
        if t == "relation": return [{"id": x["id"]} for x in v or []]
        return v if isinstance(v, (str, int, float, bool)) else None
    def _write(self, name, v):
        p = self.props().get(name)
        if not p: raise self.P.Stop(f"Notion 里没有「{name}」这一列")
        t = p["type"]; one = v[0] if isinstance(v, list) and v else v
        if t in ("title", "rich_text"):
            s = "" if v is None else self.P.flat(v); return {t: [{"text": {"content": s[i:i + 1000]}} for i in range(0, len(s), 1000)]}   # Notion 每段最多 2000 字符
        if t in ("select", "status"): return {t: {"name": self._option(one)} if one else None}
        if t == "multi_select": return {t: [{"name": self._option(x)} for x in (v if isinstance(v, list) else [v] if v else [])]}
        if t == "checkbox": return {t: bool(v)}
        if t == "date":
            d = self.P.bj_of(v) if v else None
            if v and not d: raise self.P.Stop(f"看不懂这个时间：{v}")
            return {t: {"start": d.isoformat(timespec="seconds")} if d else None}
        if t == "relation": return {t: [{"id": x["id"]} for x in v or []]}
        raise self.P.Stop(f"Notion 的「{name}」是 {t} 类型，本工具写不了")
    def _row(self, page, names): p = page["properties"]; return {"record_id": page["id"], **{n: self._read(p[n]) if n in p else None for n in names}}
    def rows(self, names):
        out, cur = [], None
        while True:
            d = self.api("POST", f"data_sources/{self.id}/query", {"page_size": 100, **({"start_cursor": cur} if cur else {})})
            if (d.get("request_status") or {}).get("type") == "incomplete": raise self.P.Stop("Notion 一次最多读 1 万行，这张表超过了。把旧的行移到另一个数据库再来")
            out += [self._row(x, names) for x in d["results"] if not x.get("in_trash")]; cur = d.get("next_cursor")
            if not d.get("has_more"): break
        if len({r["record_id"] for r in out}) != len(out): raise self.P.Moved()
        return out
    def get(self, rid, names): return self._row(self.api("GET", "pages/" + rid), names)
    def put(self, rid, payload):
        props = {k: self._write(k, v) for k, v in payload.items()}
        if rid: self.api("PATCH", "pages/" + rid, {"properties": props}); return rid
        return self.api("POST", "pages", {"parent": {"type": "data_source_id", "data_source_id": self.id}, "properties": props})["id"]
