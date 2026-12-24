"""python3 tests/test_tables.py —— 本机记录表和假的 Notion。不连网。"""
import contextlib, datetime as dt, hashlib, importlib.util, io, json, os, sys, unittest, urllib.error
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location("tp", Path(__file__).resolve().parent / "test_publish.py"); tp = importlib.util.module_from_spec(spec); spec.loader.exec_module(tp)
P, FT, tables = tp.P, tp.P.FT, tp.P.tables
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "crew-daily" / "scripts"))
import daily as D
DB, DS, OTHER = "a" * 32, "b" * 32, "c" * 32

class FakeNotion:
    """按 Notion 的规矩拒收：每段最多 2000 字符、选项不能有逗号、类型对不上就 400。"""
    def __init__(self, props): self.props, self.pages, self.fail, self.calls, self.size = props, [], [], [], 2
    def err(self, code, msg="", **h): return urllib.error.HTTPError("u", code, msg, {k.replace("_", "-"): v for k, v in h.items()}, io.BytesIO(json.dumps({"message": msg}).encode()))
    def open(self, req, timeout=0):
        path = req.full_url[len(tables.API):]; m = req.method; b = json.loads(req.data) if req.data else {}; self.calls.append((m, path))
        assert req.get_header("Notion-version") == tables.VERSION and req.get_header("Authorization") == "Bearer secret"
        if self.fail:
            f = self.fail.pop(0)
            if f: raise f
        return io.BytesIO(json.dumps(self.answer(m, path, b)).encode())
    def answer(self, m, path, b):
        if path == "users/me": return {"id": "bot", "name": "测试"}
        if path == "databases/" + DB: return {"data_sources": [{"id": DS, "name": "表"}]}
        if path == "data_sources/" + DS:
            if m == "PATCH":
                for n, p in b["properties"].items(): assert n not in self.props, n; self.props[n] = p
            return {"id": DS, "properties": self.props}
        if path == f"data_sources/{DS}/query":
            i = int(b.get("start_cursor") or 0); part = self.pages[i:i + self.size]; more = i + self.size < len(self.pages); return {"results": part, "has_more": more, "next_cursor": str(i + self.size) if more else None}
        if path == "pages": pg = {"id": f"page{len(self.pages)}", "properties": {n: {"type": p["type"], p["type"]: [] if p["type"] in ("title", "rich_text", "multi_select", "relation") else False if p["type"] == "checkbox" else None} for n, p in self.props.items()}}; self.pages.append(pg)
        else: pg = next(x for x in self.pages if x["id"] == path.split("/")[1])
        for n, v in (b.get("properties") or {}).items():
            t = self.props[n]["type"]; assert list(v) == [t], (n, v)
            if t in ("title", "rich_text"): assert len(v[t]) <= 100 and all(len(x["text"]["content"]) <= 2000 for x in v[t]); v = {t: [{"plain_text": x["text"]["content"]} for x in v[t]]}
            if t == "select" and v[t]: assert "," not in v[t]["name"] and v[t]["name"] in [o["name"] for o in self.props[n]["select"]["options"]], v
            pg["properties"][n] = {"type": t, **v}
        return pg

class Flow(tp.Base):
    """登记 → 排期 → 记手动发布 → 填链接，换一种记录表要走得一样通。"""
    kind = "local"
    def setUp(self):
        super().setUp(); pf = self.d / "profile"; pf.mkdir(); old = P.profile_dir, P.cfg, P.table_kind, P.publish_kind
        def back(): P.profile_dir, P.cfg, P.table_kind, P.publish_kind = old
        self.addCleanup(back); self.pf = pf; c = json.loads((P.profile_dir() / "config.json").read_text(encoding="utf-8").replace("示例", ""))
        c["tools"].update(table=self.kind); c["share_prefix"] = str(self.d / "share"); c["notion"]["database"] = f"https://app.notion.com/x/My-{DB}?v={OTHER}"; P.save_json(pf / "config.json", c)
        P.profile_dir = lambda: pf; P.cfg = lambda: P.read_cfg.__wrapped__(pf / "config.json", 0); P.table_kind, P.publish_kind = tp.REAL_KINDS; P.save_json(P.LOCAL, {"name": "测试"}); self.c = P.cfg(); self.more()
    def more(self): pass
    def go(self, main, *a):
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = main([str(x) for x in a])
        return rc, o.getvalue()
    def register(self, name="a", text="Your coffee goes cold halfway through the call. This little plate keeps it warm.\n"):
        v = self.d / f"{name}.mp4"; v.write_bytes(name.encode()); t = self.d / f"{name}.txt"; t.write_text(text, encoding="utf-8")
        rc, o = self.go(D.main, "register", v, "--product", "mug", "--script", t, "--video-type", "实拍", "--write"); self.assertEqual(rc, 0, o); return o
    def table_rows(self): return P.load_rows()
    def test_whole_way(self):
        self.register(); m = self.table_rows()[0]; self.assertTrue(P.is_master(m)); no = P.num(m["脚本编号"]); self.assertEqual(self.go(D.main, "today")[0], 0)
        rc, o = self.go(P.main, "hold", no, "--reason", "等审核"); self.assertEqual(rc, 0, o); self.assertEqual(self.plan()[1], []); self.assertEqual(self.go(P.main, "hold", no, "--clear")[0], 0)
        p, items, skip = self.plan(); self.assertEqual(len(items), 1, skip); code = P.code_of(items); self.assertEqual(self.go(P.main, "submit", p, "--confirm", code)[0], 2); self.assertEqual(self.go(P.main, "manual", p, "--confirm", "x")[0], 2)
        rc, o = self.go(P.main, "manual", p, "--confirm", code); self.assertEqual(rc, 0, o); self.assertIn("还没有发布", o); self.assertEqual(self.tf.calls, [])
        rc, o = self.go(P.main, "manual", p, "--confirm", code); self.assertEqual(rc, 1, o); self.assertEqual(len(self.table_rows()), 2); self.assertEqual(self.plan()[1], [])
        a = next(r for r in self.table_rows() if not P.is_master(r)); self.assertEqual(P.flat(a["发布情况"]), "待手动发布"); self.assertEqual(P.links(a), {m["record_id"]}); self.assertEqual(P.bj_of(a["发布日期"]).strftime("%Y-%m-%d %H:%M"), items[0]["bj"])
        self.assertIn("等你到点自己发：1 条", self.go(D.main, "today")[1])
        when = P.now_bj() - dt.timedelta(hours=3); P.put(a["record_id"], {"发布日期": when.strftime("%Y-%m-%d %H:%M")}); url = f"https://www.tiktok.com/@{items[0]['handle']}/video/{(int(when.timestamp()) + 7200) << 32}"
        rc, o = self.go(P.main, "verify"); self.assertIn("把视频链接给我", o); self.assertEqual(self.tf.calls, [])
        rc, o = self.go(P.main, "links", url, "--write"); self.assertIn("「已发布」1 条", o); self.assertEqual({P.flat(r["当前步骤"]) for r in self.table_rows()}, {"已发布"}); self.assertIn(url, [P.flat(r["发布连接"]) for r in self.table_rows()])
        self.assertIn("1 条", self.go(D.main, "today")[1])
    def test_first_run_steps(self):
        """第一条视频走到哪一步，每一步都认得出来。"""
        f = lambda: self.go(P.main, "first")[1]
        self.assertIn("现在是第 1 步", f()); P.first_state(tried="x"); self.assertIn("现在是第 2 步", f())
        no = self.register(); self.assertIn("现在是第 3 步", f()); self.assertTrue(P.first_state()["number"])
        p, items, _ = self.plan(); self.go(P.main, "manual", p, "--confirm", P.code_of(items)); o = f(); self.assertIn("现在是第 4 步", o); self.assertIn("现在不用做事", o)
        a = next(r for r in self.table_rows() if not P.is_master(r)); when = P.now_bj() - dt.timedelta(hours=3); P.put(a["record_id"], {"发布日期": when.strftime("%Y-%m-%d %H:%M")}); self.assertIn("到点了", f())
        self.go(P.main, "links", f"https://www.tiktok.com/@{items[0]['handle']}/video/{(int(when.timestamp()) + 60) << 32}", "--write"); self.assertNotIn("现在是第 4 步", f())
    def test_lock_cannot_be_deleted(self):
        """有的 AI 工具拦住删文件夹：写成功就算成功，下一条命令也不能被挡住。"""
        lock = P.HOME / "video-operation.lock"; lock.mkdir(parents=True)
        with patch.object(Path, "rmdir", side_effect=OSError(5, "x")): P.unlock_dir(lock)
        self.assertFalse(lock.exists())
    def test_old_table(self):
        """老表没有「待手动发布」这个选项：照旧写「已定时」，后面照样走得通。"""
        old = FT.read_fields
        def fields(M): f = old(M); x = f["发布情况"]; x["options"] = [o for o in x["options"] if o["name"] != "待手动发布"]; return f
        FT.read_fields = fields; self.addCleanup(setattr, FT, "read_fields", old)
        self.register(); p, items, _ = self.plan(); rc, o = self.go(P.main, "manual", p, "--confirm", P.code_of(items)); self.assertEqual(rc, 0, o)
        self.assertEqual(P.flat(next(r for r in self.table_rows() if not P.is_master(r))["发布情况"]), "已定时")
    def test_smallest_profile(self):
        """docs/first-account.md 那份：一个账号、一个产品，不写 feishu_account。"""
        f = self.pf / "config.json"; c = json.loads(f.read_text(encoding="utf-8")); c.update(seats={"1": {"handle": "my_lamp_shop", "products": ["mug"]}}, never_seats={}, products={"mug": {"name": "白色折叠台灯", "tags": "#DeskLamp", "ad_tag": "#DeskLamp"}}, product_rules=[{"name": "白色折叠台灯", "product": "mug"}])
        c.pop("season"); c.pop("ads"); P.save_json(f, c); self.c = P.cfg(); self.more()
        o = self.register(text="Would you pack a desk lamp? This white one folds up. Now it fits right in a laptop bag.\n"); self.assertIn("fits right in a laptop bag. #DeskLamp", o)
        p, items, skip = self.plan(); self.assertEqual(len(items), 1, skip); rc, o = self.go(P.main, "manual", p, "--confirm", P.code_of(items)); self.assertEqual(rc, 0, o); self.assertNotIn("1号", self.go(P.main, "show", p)[1])
    def test_manual_requeue(self):
        self.register(); p, items, _ = self.plan(); self.go(P.main, "manual", p, "--confirm", P.code_of(items)); a = next(r["record_id"] for r in self.table_rows() if not P.is_master(r))
        self.assertEqual(self.go(P.main, "requeue", a)[0], 2); self.assertEqual(self.go(P.main, "requeue", a, "--profile-checked")[0], 0); self.assertEqual(len(self.plan()[1]), 1)
    def test_long_text(self):
        t = "word " * 900; self.register(text=t + "\n"); self.assertEqual(P.flat(self.table_rows()[0]["英语脚本"]).split(), t.split())
    def test_ad_columns(self):
        rid = P.put(None, {"主记录": False}); P.put_check(rid, {"广告绑定情况": ["杯垫计划"]}); self.assertEqual(P.get(rid, "广告绑定情况")["广告绑定情况"], ["杯垫计划"]); P.put_check(rid, {"备注": "x"}); P.put_check(rid, {"备注": None})

class LocalOnly(Flow):
    def test_files(self):
        self.register(); self.register("b", "Another line about a warm mug on a cold desk.\n"); f = self.pf / "记录表.json"; self.assertEqual(len(json.loads((self.pf / "记录表.json.bak").read_text())["rows"]), 1)
        t = (self.pf / "记录表（只供查看）.csv").read_text(encoding="utf-8-sig"); self.assertIn("脚本编号", t.splitlines()[0]); self.assertEqual(self.go(P.main, "table")[0], 0)
        f.write_text("{坏"); rc, o = self.go(D.main, "today"); self.assertEqual(rc, 2); self.assertIn("记录表.json.bak", o); self.assertEqual(f.read_text(), "{坏")
        with self.assertRaises(P.Stop): P.put(None, {"备注": "x"})

class NotionOnly(Flow):
    kind = "notion"
    def more(self):
        self.n = FakeNotion({"Name": {"type": "title", "title": {}}, "Tags": {"type": "multi_select", "multi_select": {"options": []}}})
        for x in (patch.object(tables.urllib.request, "urlopen", self.n.open), patch.dict(os.environ, NOTION_TOKEN="secret")): x.start(); self.addCleanup(x.stop)
        P._backend.cache_clear(); self.first = self.go(P.main, "table"); self.before = list(self.n.props); rc, o = self.go(P.main, "table", "--write"); self.assertEqual(rc, 0, o)
    def test_table(self):
        self.assertEqual(self.first[0], 1); self.assertIn("你的「Name」当作「标题」", self.first[1]); self.assertEqual(self.before, ["Name", "Tags"]); self.assertEqual(P.cfg()["fields"], {"标题": "Name"}); self.assertEqual(len(self.n.props), len(FT.SPEC) + 1)
        self.assertEqual(self.n.props["关联脚本"]["relation"], {"data_source_id": DS, "type": "single_property", "single_property": {}}); self.assertEqual(self.go(P.main, "table")[0], 0)
        self.n.props["关联脚本"]["relation"]["data_source_id"] = OTHER; self.assertIn("类型不对", self.go(P.main, "table")[1])
    def test_status_property(self):
        o = [{"name": x} for x in ("待剪辑", "人工剪辑", "待排期", "已排期", "已发布")]; self.n.props["当前步骤"] = {"type": "status", "status": {"options": o}}; P._backend.cache_clear()
        self.assertEqual(self.go(P.main, "table")[0], 0); self.register(); self.assertEqual(len(self.plan()[1]), 1)
    def test_limits_and_errors(self):
        rid = P.put(None, {"备注": "x"}); n = self.n
        n.fail = [n.err(429, Retry_After="1"), n.err(503)]; self.assertEqual(len(P.load_rows()), 1)
        n.fail = [n.err(429, Retry_After="1")]; P.put(rid, {"备注": "y"}); self.assertEqual(P.get(rid, "备注")["备注"], "y")
        for bad, w in ((n.err(502), "不确定"), (TimeoutError(), "不确定"), (n.err(401), "重新运行"), (n.err(404), "Connections"), (n.err(403), "权限")):
            n.fail = [bad]; k = len(n.calls)
            with self.assertRaises(P.Stop) as e: P.put(None, {"备注": "z"})
            self.assertIn(w, str(e.exception)); self.assertEqual(len(n.calls), k + 1); self.assertEqual(len(n.pages), 1)
    def test_no_key(self):
        with patch.dict(os.environ):
            del os.environ["NOTION_TOKEN"]; P._backend.cache_clear(); rc, o = self.go(D.main, "today"); self.assertEqual(rc, 2); self.assertIn("connect notion", o)
    def test_id(self):
        self.assertEqual(tables.find_id(f"https://www.notion.so/w/{DB[:8]}-{DB[8:12]}-{DB[12:16]}-{DB[16:20]}-{DB[20:]}?v={OTHER}&p=1"), DB); self.assertEqual(tables.find_id("https://notion.so/abc"), "")
del tp.Base, tp.Rules, tp.Table, Flow
if __name__ == "__main__": unittest.main(argv=[sys.argv[0]])
