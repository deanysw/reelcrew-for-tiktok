"""python3 tests/test_publish.py —— 全部用假的飞书和假的 TakeFlow，不连网、不碰真实数据。"""
import contextlib, datetime as dt, hashlib, io, json, os, stat, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT / "scripts"))
TMP = Path(tempfile.mkdtemp()); os.environ["CREW_HOME"] = str(TMP / "home")
os.environ["CREW_PROFILE"] = str(next(d / "profile.example" for d in ROOT.parents if (d / "profile.example").is_dir()) if not os.environ.get("CREW_PROFILE") else os.environ["CREW_PROFILE"])
import publish as P
P.check_user=lambda:None  # only for fake lark in this test process
REAL_KINDS = P.table_kind, P.publish_kind; P.table_kind, P.publish_kind = lambda: "feishu", lambda: "takeflow"   # 这里的用例都走假飞书；其他记录表见 test_tables.py

SHEBANG = "#!/bin/sh\n'''exec' \"%s\" \"$0\" \"$@\"\n' '''\n" % sys.executable   # 路径里有空格也能启动
FAKE_LARK = SHEBANG + '''import json, sys, os
db = os.environ["FAKE_DB"]; a = sys.argv[3:]; rows = json.load(open(db)); o = lambda k: a[a.index(k) + 1]
f = [a[i + 1] for i, x in enumerate(a) if x == "--field-id"]
if a[1] == "+record-list":
    part = rows[int(o("--offset")):][:int(o("--limit"))]
    open(o("--output"), "w").write("\\n".join(json.dumps({"record_id": r["record_id"], **{k: r.get(k) for k in f}}, ensure_ascii=False) for r in part)); print("{}")
elif a[1] == "+record-get":
    r = next(r for r in rows if r["record_id"] == o("--record-id")); print(json.dumps({"ok": True, "data": {"fields": f, "data": [[r.get(k) for k in f]]}}))
elif a[1] == "+record-upsert":
    v = json.loads(o("--json"))
    if "--record-id" in a: r = next(r for r in rows if r["record_id"] == o("--record-id")); r.update(v)
    else: r = {"record_id": "recNEW%d" % len(rows), **v}; rows.append(r)
    json.dump(rows, open(db, "w"), ensure_ascii=False); print(json.dumps({"ok": True, "data": {"record": {"record_id_list": [r["record_id"]]}}}))
elif a[1] == "+record-upload-attachment":
    r = next(r for r in rows if r["record_id"] == o("--record-id")); x = r.setdefault(o("--field-id"), []) or []; t = "tok%d" % (len(os.listdir(db + ".files")) + 1); d = open(o("--file"), "rb").read()
    open(db + ".files/" + t, "wb").write(d + (b"broken" if os.environ.get("FAKE_BROKEN") else b"")); x.append({"file_token": t, "name": os.path.basename(o("--file"))}); r[o("--field-id")] = x; json.dump(rows, open(db, "w"), ensure_ascii=False); print("{}")
elif a[1] == "+record-download-attachment":
    open(o("--output"), "wb").write(open(db + ".files/" + o("--file-token"), "rb").read()); print("{}")
elif a[1] == "+record-remove-attachment":
    r = next(r for r in rows if r["record_id"] == o("--record-id")); r[o("--field-id")] = [x for x in r[o("--field-id")] if x["file_token"] != o("--file-token")]; json.dump(rows, open(db, "w"), ensure_ascii=False); print("{}")
elif a[1] == "+field-list":
    x = json.load(open(db + ".fields")); n = int(o("--offset")); print(json.dumps({"ok": True, "data": {"fields": x[n:n + 100], "total": len(x)}}))
elif a[1] == "+field-create":
    x = json.load(open(db + ".fields")); new = json.loads(o("--json")); keep = new[:int(os.environ.get("FAKE_CREATE_MAX", 99))]
    json.dump(x + keep, open(db + ".fields", "w")); print(json.dumps({"ok": len(keep) == len(new), "data": {}})); sys.exit(len(keep) != len(new))
'''

class FakeTF:
    """按真实返回的字段名造。files: 目录 → 文件；md5 秒传会归到旧目录，和真的一样。"""
    def __init__(self): self.folders, self.files, self.md5, self.tasks, self.boom, self.calls = {}, {}, {}, {}, None, []
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def call(self, t, a=None, timeout=0):
        self.calls.append(t); a = a or {}
        if t == self.boom: raise TimeoutError("boom")
        if t == "list_seats": return {"list": [{"id": f"id{n}", "seatsNum": f"{n}号坐席"} for n in range(1, 11)]}
        if t == "create_material_folder":
            i = self.folders.setdefault(a["name"], str(len(self.folders) + 1)); return {"folder_id": i, "folder_name": a["name"], "file_count": len(self.files.get(i, []))}
        if t == "upload_material_file":
            m = hashlib.md5(Path(a["file_path"]).read_bytes()).hexdigest(); d = self.md5.setdefault(m, a["folder_id"])
            if m not in self.files.setdefault(d, []): self.files[d].append(m)
            return {"file_id": 1}
        if t == "list_material_files": return {"list": self.files.get(a["folder_id"], [])}
        if t == "create_publish_task":
            i = 900 + len(self.tasks); self.tasks[str(i)] = {"taskId": i * 10, "seatsId": a["seat_ids"][0], "status": 0, "publishStatus": 0, "content": json.dumps({"content": a["caption"][0]}),
                "planRunTime": int(P.bj_of(a["scheduled_time"]).timestamp() * 1000)}; return {"main_task_id": i}
        if t == "get_task_detail": return {"taskList": [self.tasks[a["main_task_id"]]]}
        if t == "query_tiktok_play_data": return {"videos": self.videos}

NOW = P.now_bj()
class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(dir=TMP)); P.HOME = self.d / "home"; P.LOCAL = P.HOME / "local.json"
        for i in "ab": P.save_json(P.HOME / "evidence" / f"old-{i}.json", {"main": "old"})   # 用过两条以上的电脑，不受「第一次只交一条」限制
        share = self.d / "share"; share.mkdir(); (self.d / "lark-cli").write_text(FAKE_LARK); (self.d / "lark-cli").chmod(0o755)
        P.save_json(P.LOCAL, {"name": "测试", "lark": str(self.d / "lark-cli"), "share_root": str(share)}); os.environ["FAKE_DB"] = str(self.d / "db.json")
        self.rows = [self.master(i, share) for i in (1, 2, 3)]; self.save(); self.tf = FakeTF(); P.TakeFlow = lambda: self.tf
        P.time.sleep = lambda *_: None; c = json.loads(json.dumps(P.read_cfg.__wrapped__(P.profile_dir() / "config.json", 0))); c["legacy_automation"] = {}; P.cfg = lambda: c; self.c = c
        P.load_holds = lambda: {}; self.fields([P.FT.definition(P, c, k, k) for k in P.FT.SPEC])
    def fields(self, x=None):
        f = Path(os.environ["FAKE_DB"] + ".fields")
        if x is not None: f.write_text(json.dumps(x))
        return json.loads(f.read_text())
    def master(self, i, share, **kw):
        no = f"2026122210{i}"; f = share / f"{no}.mp4"; f.write_bytes(b"video%d" % i); sha = hashlib.sha256(f.read_bytes()).hexdigest()
        return {"record_id": f"recM{i}", "脚本编号": no, "主记录": True, "当前步骤": ["待排期"], "脚本产品": ["示例台灯"],
                "英语脚本": f"This is test sentence number {i} for the caption. Second one.", "成片文件": f"【{no}-F】\nSMB: /Volumes/素材盘名字/{no}.mp4\nSHA256: {sha}", **kw}
    def save(self): Path(os.environ["FAKE_DB"]).write_text(json.dumps(self.rows, ensure_ascii=False),encoding="utf8")
    def db(self): return {r["record_id"]: r for r in json.loads(Path(os.environ["FAKE_DB"]).read_text(encoding="utf8"))}
    def plan(self, **k):
        items, skip = P.build_plan(P.load_rows(), self.c, **k); p = self.d / "plan.json"; P.save_json(p, {"items": items, "skipped": skip}); return p, items, skip
    def run_(self, *a): return P.main([str(x) for x in a])

class Rules(Base):
    def test_error_words(self):
        r = lambda t: type("R", (), {"stderr": t, "stdout": ""})(); tok = P.cfg()["feishu"]["base_token"]
        self.assertIn("连不上飞书", P.said(r(json.dumps({"error": {"type": "network", "message": "API call failed: " + tok}})))); self.assertEqual(P.said(r(json.dumps({"error": {"code": 91403, "message": "Forbidden " + tok}}))), "91403 Forbidden …"); self.assertEqual(P.said(r("boom " + tok)), "boom …")
    def test_time_dst(self):
        self.assertEqual(P.la_to_bj(dt.date(2026, 12, 25), "08:00").strftime("%d %H:%M"), "26 00:00")
        self.assertEqual(P.la_to_bj(dt.date(2027, 7, 1), "08:00").strftime("%H:%M"), "23:00")
        self.assertEqual((P.la_offset(dt.date(2027, 3, 13)), P.la_offset(dt.date(2027, 3, 14)), P.la_offset(dt.date(2027, 11, 6)), P.la_offset(dt.date(2027, 11, 7))), (-8, -7, -7, -8))
        for h in range(0, 24 * 400, 7):
            t = NOW + dt.timedelta(hours=h); self.assertEqual(P.bj_to_la(t).timestamp(), t.timestamp())
    def test_plan_and_skips(self):
        self.rows[0]["异常原因"] = "x"; self.rows[1]["视频类型"] = ["纯AI"]; self.rows[2]["英语脚本"] = "Up to 50% off this week only, so grab yours now."; self.save()
        _, items, skip = self.plan(); self.assertEqual(items, []); self.assertEqual(len(skip), 3); self.assertIn("50% off", str(skip))
    def test_manual_edit_ignored(self):
        self.rows[0]["当前步骤"] = ["人工剪辑"]; self.save(); _, items, skip = self.plan(); self.assertNotIn("20261222101", str(items) + str(skip))
    def test_same_file_twice(self):
        self.rows[1]["成片文件"] = self.rows[0]["成片文件"].replace("20261222101-F", "20261222102-F"); self.save()
        _, items, _ = self.plan(); self.assertEqual([x["number"] for x in items], ["20261222103"])
    def test_cap_per_day_and_seats(self):
        base = self.rows[0]; self.rows = []
        for i in range(20):
            r = dict(base, record_id=f"r{i}", 脚本编号=f"202612230{i:02}"); r["成片文件"] = f"【202612230{i:02}-F】\nSMB: /x\nSHA256: {hashlib.sha256(str(i).encode()).hexdigest()}"; self.rows.append(r)
        self.save(); _, items, _ = self.plan(file_check=False, limit=99); n = {}
        for x in items: n[(x["seat"], x["la"][:10])] = n.get((x["seat"], x["la"][:10]), 0) + 1
        self.assertEqual(len(items), 20); self.assertLessEqual(max(n.values()), 3); self.assertEqual({x["seat"] for x in items}, {"1", "2", "5"}); self.assertEqual(P.check_items(items, self.c), [])
    def test_edited_plan_checked(self):
        _, items, _ = self.plan(); items[0]["seat"] = "4"; items[1]["seat"] = "3"; self.assertEqual(len(P.check_items(items, self.c)) >= 2, True)
    def test_legacy_window(self):
        c = {"legacy_automation": {"until": "2026-12-31", "blocked_bj": ["15:50", "20:30"], "note": "n"}}; f = lambda s: P.legacy_block(c, P.bj_of(s))
        self.assertTrue(f("2026-12-30 16:10")); self.assertIsNone(f("2026-12-30 21:00")); self.assertIsNone(f("2027-01-01 16:10"))

class Profile(Base):
    def test_table_with_other_names(self):
        """表里的列名、选项名不一样：读进来换成固定叫法，写回去换成表里的叫法。"""
        self.c["fields"] = {"主记录": "Main", "成片文件": "Final"}; self.c["options"] = {"当前步骤": {"待排期": "Ready", "已排期": "Queued"}}
        for r in self.rows: r["Main"] = r.pop("主记录"); r["Final"] = r.pop("成片文件"); r["当前步骤"] = ["Ready"]
        self.fields([P.FT.definition(P, self.c, k, P.col(k)) for k in P.FT.SPEC])
        self.save(); p, items, _ = self.plan(); self.assertEqual(len(items), 3)
        self.assertEqual(self.run_("submit", p, "--confirm", P.code_of(items)), 0); self.assertEqual(self.db()["recM1"]["当前步骤"], ["Queued"]); self.assertNotIn("主记录", str(self.db()))
    def test_rules(self):
        k = lambda n, l="": P.product_kind({"产品": n, "商品链接": l}, self.c)[0]
        self.assertEqual([k("示例台灯"), k("示例台灯 Mini"), k("保温杯垫"), k("示例台灯", "旧共用链接"), k("别的")], ["lamp", "lamp-mini", "mug", None, None])
    def test_no_profile(self):
        old = os.environ.pop("CREW_PROFILE"); here = P.HERE
        try: P.HERE = self.d / "a" / "b"; self.assertRaises(P.Stop, P.profile_dir)
        finally: os.environ["CREW_PROFILE"] = old; P.HERE = here

class Submit(Base):
    def go(self, p, items, *a): return self.run_("submit", p, "--confirm", P.code_of(items), *a)
    def test_happy_then_rerun(self):
        p, items, _ = self.plan(); self.assertEqual(self.go(p, items), 0); d = self.db(); acc = [r for r in d.values() if r["record_id"].startswith("recNEW")]
        self.assertEqual((len(acc), len(self.tf.tasks)), (3, 3)); self.assertEqual(d["recM1"]["当前步骤"], ["已排期"]); self.assertFalse(d["recM1"]["异常原因"])
        self.assertEqual(self.go(p, items), 0); self.assertEqual(len(self.tf.tasks), 3); self.assertEqual(len(self.db()), 6)
        self.assertEqual(self.plan()[1], [])
    def test_wrong_code(self):
        p, items, _ = self.plan(); self.assertEqual(self.run_("submit", p, "--confirm", "000000"), 2); self.assertEqual(self.tf.calls, [])
    def test_changed_after_confirm(self):
        p, items, _ = self.plan(); code = P.code_of(items); j = P.load_json(p); j["items"][0]["caption"] = "Something else entirely here. " + self.c["products"]["lamp"]["tags"]; P.save_json(p, j)
        self.assertEqual(self.run_("submit", p, "--confirm", code), 2)
    def test_unclear_never_resent(self):
        p, items, _ = self.plan(); self.tf.boom = "create_publish_task"; self.assertEqual(self.go(p, items), 1); self.assertIn(P.LOCK, self.db()["recM1"]["异常原因"])
        self.tf.boom = None; self.go(p, items, "--only", "20261222101"); self.assertEqual(self.tf.tasks, {})
        self.assertNotIn("20261222101", str(self.plan()[1]))   # 别的电脑也不会再排它
        self.assertEqual(self.run_("unlock", "20261222101"), 2); self.assertEqual(self.run_("unlock", "20261222101", "--takeflow-checked"), 0)
        p, items, _ = self.plan(); self.assertEqual(self.go(p, items), 0); self.assertEqual(len(self.tf.tasks), 3)
    def test_crash_before_feishu_row(self):
        p, items, _ = self.plan(); self.tf.boom = "get_task_detail"; self.assertEqual(self.go(p, items, "--only", "20261222101"), 1); self.assertEqual(len(self.tf.tasks), 1)
        self.tf.boom = None; self.assertEqual(self.go(p, items, "--only", "20261222101"), 0); self.assertEqual((len(self.tf.tasks), len(self.db())), (1, 4))
    def test_upload_fail_releases_lock(self):
        p, items, _ = self.plan(); self.tf.boom = "upload_material_file"; self.assertEqual(self.go(p, items, "--only", "20261222101"), 1); self.assertFalse(self.db()["recM1"]["异常原因"])
        self.tf.boom = None; self.assertEqual(self.go(p, items), 0)
    def test_someone_else_took_it(self):
        p, items, _ = self.plan(); d = list(self.db().values()); d.append({"record_id": "recX", "关联脚本": [{"id": "recM1"}], "发布情况": ["已定时"], "发布账号": ["示例账号二"], "发布日期": "2026-12-01 00:00"})
        d.append({"record_id": "recY", "关联脚本": [], "发布情况": ["已定时"], "发布账号": [items[1]["feishu_account"]], "发布日期": items[1]["bj"]}); self.rows = d; self.save()
        self.assertEqual(self.go(p, items), 1); self.assertEqual(len(self.tf.tasks), 1)
    def test_hold_file(self):
        sha = P.final_of(self.rows[0], "20261222101")[1]; P.load_holds = lambda: {"numbers": {"20261222102": "x"}, "sha256": [sha[:16]]}
        self.assertEqual([x["number"] for x in self.plan()[1]], ["20261222103"])
    def test_file_changed(self):
        p, items, _ = self.plan(); (self.d / "share" / "20261222101.mp4").write_bytes(b"other"); self.go(p, items, "--only", "20261222101"); self.assertEqual(self.tf.tasks, {})

class Verify(Base):
    def scheduled(self):
        p, items, _ = self.plan(); self.run_("submit", p, "--confirm", P.code_of(items)); t = P.now_bj() - dt.timedelta(hours=3); d = self.db()
        for r in d.values():
            if r["record_id"].startswith("recNEW"): r["发布核验说明"] = P.re.sub(r"planRunTime=\d+", f"planRunTime={int(t.timestamp() * 1000)}", r["发布核验说明"]); r["发布日期"] = t.strftime("%Y-%m-%d %H:%M")
        self.rows = list(d.values()); self.save(); return t, items
    def test_verify_write(self):
        t, items = self.scheduled(); x = items[0]
        self.tf.videos = [{"video_id": "777", "desc": x["caption"], "posted_at": (t + dt.timedelta(minutes=4)).strftime("%Y-%m-%d %H:%M:%S")}, {"video_id": "778", "desc": x["caption"], "posted_at": "2026-01-01 00:00:00"}]
        self.assertEqual(self.run_("verify"), 0); self.assertNotIn("已发布", str(self.db())); self.assertEqual(self.run_("verify", "--write"), 0)
        d = self.db(); self.assertEqual([r["当前步骤"] for r in d.values() if r["record_id"] == x["record_id"]], [["已发布"]]); self.assertEqual(str(d).count("/video/777"), 1)
        self.assertEqual(sum(r.get("发布情况") == ["已发布"] for r in d.values()), 1)
    def test_links(self):
        t, items = self.scheduled(); v = lambda m: (int((t + dt.timedelta(minutes=m)).timestamp()) << 32) + 5; h = [x["handle"] for x in items]
        urls = [f"https://www.tiktok.com/@{h[0]}/video/{v(2)}", f"https://www.tiktok.com/@{h[1]}/video/{v(300)}", f"https://www.tiktok.com/@{h[2]}/video/{v(2)}?x=1", f"https://www.tiktok.com/@{h[2]}/video/{v(3)}"]
        self.assertEqual(self.run_("links", *urls), 0); self.assertNotIn("已发布", str(self.db())); self.assertEqual(self.run_("links", " ".join(urls), "--write"), 0)
        self.assertEqual([r["发布账号"] for r in self.db().values() if r.get("发布情况") == ["已发布"]], [[items[0]["feishu_account"]]])
        rid = next(k for k, r in self.db().items() if r.get("发布账号") == [items[1]["feishu_account"]]); self.assertEqual(self.run_("mark", rid, urls[1]), 2); self.assertEqual(self.run_("mark", rid, urls[1], "--time-checked"), 0)
    def test_other_flow_and_web_accounts(self):
        """别的流程排的：TakeFlow 行照样核对；网页定时的认视频号，不看时刻；没有 TakeFlow 也能补链接。"""
        from contextlib import redirect_stdout
        import io
        t = P.now_bj() - dt.timedelta(hours=5); bj = f"{t:%Y-%m-%d %H:%M}"; seat = self.c["seats"][sorted(self.c["seats"])[0]]; self.c["other_accounts"] = [{"feishu_account": "@web", "handle": "webhandle"}]
        for r in self.rows[:2]: r["当前步骤"] = ["已排期"]
        a, b = self.rows[0]["record_id"], self.rows[1]["record_id"]; vid = str((int((t - dt.timedelta(days=4)).timestamp()) << 32) + 9)
        self.rows += [{"record_id": "rw", "关联脚本": [{"id": a}], "发布账号": ["@web"], "发布日期": bj, "发布情况": ["已定时"], "当前步骤": ["已排期"], "视频标题": "x", "发布核验说明": f"[web-studio-planned:{vid}] TikTok Studio 网页定时"},
                      {"record_id": "rt", "关联脚本": [{"id": b}], "发布账号": [seat["feishu_account"]], "发布日期": bj, "发布情况": ["已定时"], "当前步骤": ["已排期"], "视频标题": "y", "发布核验说明": "[takeflow-planned:11/22] TakeFlow 主任务 11"}]; self.save()
        real = P.TakeFlow
        def none(): raise P.Stop("没找到 TakeFlow 本地连接器")
        P.TakeFlow = none
        try:
            with redirect_stdout(io.StringIO()) as o: self.assertEqual(self.run_("verify"), 0)
        finally: P.TakeFlow = real
        self.assertIn("改成看主页核对", o.getvalue()); self.assertIn(f"@webhandle/video/{vid}", o.getvalue()); self.assertIn(f"tiktok.com/@{seat['handle']} ", o.getvalue())
        v2 = (int((t + dt.timedelta(minutes=2)).timestamp()) << 32) + 5; self.assertEqual(self.run_("links", f"https://www.tiktok.com/@webhandle/video/{vid}", f"https://www.tiktok.com/@{seat['handle']}/video/{v2}", "--write"), 0)
        d = self.db(); self.assertEqual([d[x]["当前步骤"] for x in ("rw", "rt", a, b)], [["已发布"]] * 4); self.assertIn(vid, d["rw"]["发布连接"])
    def test_web_by_hand(self):
        self.c["other_accounts"] = [{"feishu_account": "@web", "handle": "webhandle"}]; no = self.rows[0]["脚本编号"]; vid = "7723179815888620813"; a = ("web", no, f"https://www.tiktok.com/@webhandle/video/{vid}", "--la", "2030-01-15 08:00", "--caption", "Hi #x"); before = self.db()
        self.assertEqual(self.run_(*a), 0); self.assertEqual(self.db(), before); self.assertEqual(self.run_(*a, "--write"), 0); d = self.db(); r = next(x for k, x in d.items() if k not in before)
        self.assertEqual((r["发布账号"], r["发布日期"], r["发布情况"]), (["@web"], "2030-01-16 00:00", ["已定时"])); self.assertEqual(d[self.rows[0]["record_id"]]["当前步骤"], ["已排期"]); self.assertEqual(P.known_id(r), vid); self.assertEqual(self.run_(*a, "--write"), 2); self.assertEqual(len(self.db()), len(d))
    def test_links_say_why(self):
        from contextlib import redirect_stdout
        import io
        t, items = self.scheduled(); h = items[0]["handle"]; old = (1746200000 << 32) + 5; before = str(self.db())
        for url, why in ((f"@nobody/video/{old}", "不是配置里的账号"), (f"@{h}/video/123", "没复制完整"), (f"@{h}/video/{old}", "2025-05-02")):
            with redirect_stdout(io.StringIO()) as out: self.assertEqual(P.cli(lambda: P.cmd_links(type("A", (), {"links": ["https://www.tiktok.com/" + url], "days": 14, "write": False}))), 1)
            self.assertIn(why, out.getvalue())
        rid = next(r for r in self.db() if r.startswith("recNEW")); self.assertEqual(self.run_("mark", rid, f"https://www.tiktok.com/@{self.db()[rid] and next(x['handle'] for x in items if [x['feishu_account']] == self.db()[rid]['发布账号'])}/video/123"), 2)
        self.assertEqual(str(self.db()), before)
    def test_mark_wrong_account(self):
        self.scheduled(); rid = next(r for r in self.db() if r.startswith("recNEW")); self.assertEqual(self.run_("mark", rid, "https://www.tiktok.com/@nobody/video/1"), 2)
    def test_requeue(self):
        self.scheduled(); rid = next(r for r in self.db() if r.startswith("recNEW")); self.assertEqual(self.run_("requeue", rid, "--profile-checked"), 2)
        for x in self.tf.tasks.values(): x["status"] = 4
        self.assertEqual(self.run_("requeue", rid), 2); self.assertEqual(self.run_("requeue", rid, "--profile-checked"), 0)
        self.assertEqual(self.db()["recM1"]["当前步骤"], ["待排期"]); p, items, _ = self.plan(); self.assertEqual(len(items), 1)
        self.assertEqual(self.run_("submit", p, "--confirm", P.code_of(items)), 0); self.assertEqual(len(self.tf.tasks), 4); self.assertIn("20261222101-F2", self.tf.folders)
class Table(Base):
    """先检查再动手：满足就不动；空白表建列；叫法不同对上；拿不准的停下来问。"""
    def setUp(self):
        super().setUp(); pf = self.d / "profile"; pf.mkdir(); src = (P.profile_dir() / "config.json").read_text(encoding="utf-8")
        for a, b in (("填多维表格网址里 /base/ 后面那一串", "bas1"), ("填网址里 table= 后面那一串", "tbl1"), ("示例", "")): src = src.replace(a, b)
        (pf / "config.json").write_text(src, encoding="utf-8"); self.pf = pf; self.old = (P.profile_dir, P.cfg); P.profile_dir = lambda: pf
        P.cfg = lambda: P.read_cfg.__wrapped__(pf / "config.json", 0); self.addCleanup(self.back); os.environ.pop("FAKE_CREATE_MAX", None); self.full()
    def back(self): P.profile_dir, P.cfg = self.old; os.environ.pop("FAKE_CREATE_MAX", None)
    def full(self): self.fields([P.FT.definition(P, P.cfg(), k, k) for k in P.FT.SPEC])
    def go(self, *a):
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = self.run_("table", *a)
        return rc, o.getvalue()
    def edit(self, name, /, **kw): self.fields([{**x, **kw} if x["name"] == name else x for x in self.fields()])
    def state(self): return self.fields(), (self.pf / "config.json").read_text(encoding="utf-8")
    def test_satisfied_changes_nothing(self):
        b = self.state()
        for a in ([], ["--write"]): rc, o = self.go(*a); self.assertEqual(rc, 0, o); self.assertIn("什么都不用改", o); self.assertEqual(self.state(), b)
    def test_blank(self):
        self.fields([{"name": "文本", "type": "text"}, {"name": "单选", "type": "select", "multiple": False, "options": []}, {"name": "附件", "type": "attachment"}]); b = self.state()
        rc, o = self.go(); self.assertEqual(rc, 1); self.assertIn("空白表", o); self.assertEqual(self.state(), b)
        rc, o = self.go("--write"); self.assertEqual(rc, 0, o); f = {x["name"]: x for x in self.fields()}; self.assertEqual(len(f), 3 + len(P.FT.SPEC)); self.assertEqual(f["关联脚本"]["link_table"], "tbl1")
        self.assertIn("待排期", [x["name"] for x in f["当前步骤"]["options"]]); self.assertTrue(f["广告绑定情况"]["multiple"]); self.assertEqual(self.go()[0], 0)
    def test_other_names(self):
        self.edit("当前步骤", name="状态", options=[{"name": x} for x in ("待剪辑", "人工剪辑", "待发布", "定时", "已发布", "别的")]); self.edit("英语脚本", name="英文脚本"); b = self.state()
        rc, o = self.go(); self.assertEqual(rc, 1); self.assertIn("你的「状态」当作「当前步骤」", o); self.assertEqual(self.state(), b)
        rc, o = self.go("--write"); self.assertEqual(rc, 0, o); c = P.cfg(); self.assertEqual(c["fields"], {"当前步骤": "状态", "英语脚本": "英文脚本"})
        self.assertEqual(c["options"]["当前步骤"], {"待排期": "待发布", "已排期": "定时"}); self.assertEqual(self.fields(), b[0])   # 原表一个字没动
        a, z = json.loads(b[1]), json.loads(self.state()[1]); self.assertEqual({k: v for k, v in a.items() if k not in ("fields", "options")}, {k: v for k, v in z.items() if k not in ("fields", "options")})
    def test_ask_when_two_look_alike(self):
        self.edit("当前步骤", name="状态"); self.fields(self.fields() + [{**next(x for x in self.fields() if x["name"] == "状态"), "name": "进度"}]); b = self.state()
        rc, o = self.go("--write"); self.assertEqual(rc, 2, o); self.assertIn("要问用户", o); self.assertEqual(self.state(), b)
        self.assertEqual(self.go("--map", "当前步骤=进度", "--write")[0], 0); self.assertEqual(P.cfg()["fields"], {"当前步骤": "进度"})
    def test_similar_name_is_asked_not_guessed(self):
        self.edit("参考视频", name="参考视频（选填）"); b = self.state(); rc, o = self.go("--write"); self.assertEqual(rc, 2, o); self.assertIn("「参考视频」对应哪一列", o); self.assertEqual(self.state(), b)
        rc, o = self.go("--map", "参考视频=参考视频", "--write"); self.assertEqual(rc, 0, o); self.assertIn("参考视频", [x["name"] for x in self.fields()])
    def test_wrong_type_never_converted(self):
        self.edit("脚本编号", type="auto_number"); b = self.state(); rc, o = self.go("--write"); self.assertEqual(rc, 2, o); self.assertIn("类型不对", o); self.assertEqual(self.state(), b)
        rc, o = self.go("--map", "脚本编号=脚本编号（文本）", "--write"); self.assertEqual(rc, 0, o); self.assertEqual(self.fields()[:len(b[0])], b[0]); self.assertEqual(P.cfg()["fields"]["脚本编号"], "脚本编号（文本）")
    def test_link_to_other_table(self):
        self.edit("关联脚本", link_table="tblOther"); self.assertIn("类型不对", self.go()[1])
    def test_missing_option_reported_not_written(self):
        self.edit("发布账号", options=[{"name": "账号一"}]); b = self.state(); rc, o = self.go("--write"); self.assertEqual(rc, 1, o); self.assertIn("手动加上：账号二", o); self.assertEqual(self.state()[0], b[0])
        self.assertIn("缺选项", self.err(lambda: P.FT.require(P, ["发布账号"]))); P.FT.require(P, ["备注"])
    def err(self, f):
        with self.assertRaises(P.Stop) as e: f()
        return str(e.exception)
    def test_partial_create_resumes(self):
        self.fields([{"name": "文本", "type": "text"}]); os.environ["FAKE_CREATE_MAX"] = "4"; rc, o = self.go("--write"); self.assertEqual(rc, 2); self.assertIn("base:field:create", o); self.assertEqual(len(self.fields()), 5)
        del os.environ["FAKE_CREATE_MAX"]; rc, o = self.go("--write"); self.assertEqual(rc, 0, o); n = [x["name"] for x in self.fields()]; self.assertEqual(len(n), len(set(n)))
    def test_example_config_refused(self):
        P.cfg = self.old[1]; b = self.fields(); rc, o = self.go("--write"); self.assertEqual(rc, 2); self.assertIn("还不知道用哪张表", o); self.assertEqual(self.fields(), b)

class Gate(Base):
    def test_bind_wrong_answer_asks_again(self):
        from unittest import mock
        def go(*answers):
            P.save_json(P.LOCAL, {})
            with mock.patch.object(P.sys.stdin, "isatty", lambda: True, create=True), mock.patch.object(P, "identity", lambda: ("h1", "张三")), \
                 mock.patch("builtins.input", side_effect=answers), mock.patch("builtins.print"):
                try: P.cmd_bind(None)
                except P.Stop: pass
            return P.local().get("user_binding")
        self.assertEqual(go("张三", "", "y"), "h1")   # 照着念了自己的名字，提示后重输
        self.assertEqual(go(" BIND "), "h1")
        self.assertIsNone(go("n")); self.assertIsNone(go(*["张三"] * 5)); self.assertIsNone(go(EOFError()))

    def test_first_time_one_by_one(self):
        """新电脑：第一次只能交 1 条，公开以后才放开。"""
        P.shutil.rmtree(P.HOME / "evidence"); p, items, _ = self.plan(); code = P.code_of(items)
        self.assertEqual(self.run_("submit", p, "--confirm", code), 2); self.assertEqual(self.tf.calls, [])
        a, b = items[0]["number"], items[1]["number"]; self.assertEqual(self.run_("submit", p, "--confirm", code, "--only", a), 0)
        self.assertEqual(self.run_("submit", p, "--confirm", code, "--only", a), 0)   # 重跑同一条没关系
        self.assertEqual(self.run_("submit", p, "--confirm", code, "--only", b), 2); self.assertEqual(len(self.tf.tasks), 1)
        P.put(P.load_json(P.ev_file(a))["feishu_row"], {"发布连接": "https://www.tiktok.com/@x/video/1"})
        self.assertEqual(self.run_("submit", p, "--confirm", code, "--only", b), 0); self.assertEqual(len(self.tf.tasks), 2)
    def test_submit_stops_before_takeflow(self):
        p, items, _ = self.plan(); self.fields([x for x in self.fields() if x["name"] != "发布时间说明"])
        self.assertEqual(self.run_("submit", p, "--confirm", P.code_of(items)), 2); self.assertEqual(self.tf.tasks, {}); self.assertEqual(self.tf.calls, [])
if __name__ == "__main__": unittest.main(argv=[sys.argv[0]])
