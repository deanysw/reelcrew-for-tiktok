"""python3 tests/test_daily.py —— 用假的飞书，不连网、不碰真实数据。"""
import datetime as dt, hashlib, json, os, sys, unittest, importlib.util, io, contextlib
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tp", ROOT.parent / "crew-publish" / "tests" / "test_publish.py"); tp = importlib.util.module_from_spec(spec); spec.loader.exec_module(tp)
sys.path.insert(0, str(ROOT / "scripts"))
import daily as D
P = tp.P
SCRIPT = ["Your coffee goes cold halfway through the call.", "This little plate keeps it warm on your desk."]

class T(tp.Base):
    def setUp(self):
        super().setUp(); self.share = self.d / "share"; self.lib = self.d / "lib"; self.v = self.clip("a.mp4", b"clip-a")
    def clip(self, name, data, kind="final", size="1080x1920", ai=False, lines=SCRIPT):
        f = self.lib / "成片" / name; f.parent.mkdir(parents=True, exist_ok=True); f.write_bytes(data); s = hashlib.sha256(data).hexdigest(); o = self.lib / ".clipmind" / "outputs" / s[:12]
        P.save_json(o / "manifest.json", {"sha256": s, "kind": kind, "size": size, "plan_id": "p1"})
        P.save_json(o / "timeline.json", {"lines": [{"text": x} for x in lines], "segments": [{"kind": "shot", "shot": "S1", "t_in": 0}]})
        P.save_json(self.lib / ".clipmind" / "index.json", {"shots": {"S1": {"tags": {"ai_generated": ai}}}}); return f
    def go(self, *a):
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = D.main([str(x) for x in a])
        return rc, o.getvalue()
    def new(self): return [r for k, r in self.db().items() if k.startswith("recNEW")]
    def test_preview_writes_nothing(self):
        rc, o = self.go("register", self.v, "--product", "mug"); self.assertEqual(rc, 0, o); self.assertEqual(self.new(), []); self.assertFalse((self.share / "成片").exists())
    def test_register_then_publish_plan(self):
        """登记出来的行，crew-publish 能直接排：两个 Skill 的字段对得上。"""
        rc, o = self.go("register", self.v, "--product", "mug", "--write"); self.assertEqual(rc, 0, o); r = self.new()[0]
        self.assertEqual((r["当前步骤"], r["脚本产品"], r["视频类型"]), (["待排期"], ["示例保温杯垫"], ["纯实拍"])); self.assertTrue(r["主记录"])
        _, items, skip = self.plan(product="mug"); self.assertEqual([x["number"] for x in items], [r["脚本编号"]], skip); self.assertIn(items[0]["seat"], ("3",))
        self.assertEqual(self.run_("submit", self.d / "plan.json", "--confirm", P.code_of(items)), 0); self.assertEqual(len(self.tf.tasks), 1)
    def test_rerun_no_duplicate(self):
        self.go("register", self.v, "--product", "mug", "--write"); rc, o = self.go("register", self.v, "--product", "mug", "--write"); self.assertEqual(rc, 0); self.assertIn("已经登记过", o); self.assertEqual(len(self.new()), 1)
    def test_trial_hold_and_release(self):
        n = P.now_bj(); self.c["legacy_automation"] = {"until": n.date().isoformat(), "blocked_bj": ["99:98", "99:99"], "note": "n"}
        self.go("register", self.v, "--product", "mug", "--write"); no = self.new()[0]["脚本编号"]; self.assertEqual(self.plan(product="mug")[1], [])
        rc, o = self.go("release", no); self.assertEqual(rc, 0, o); self.assertEqual(len(self.plan(product="mug")[1]), 1)
    def test_refuses(self):
        for kw, w in (({"kind": "trial"}, "试片"), ({"size": "1920x1080"}, "竖屏"), ({"lines": ["中文台词"]}, "中文"), ({"lines": ["This is test sentence number 1 for the caption.", "Second one."]}, "同一份台词")):
            f = self.clip("b.mp4", w.encode(), **kw); rc, o = self.go("register", f, "--product", "mug", "--write"); self.assertEqual(rc, 2, o); self.assertIn(w, o); self.assertEqual(self.new(), [])
    def test_ai_open(self):
        f = self.clip("c.mp4", b"ai", ai=True); self.go("register", f, "--product", "lamp", "--write"); self.assertEqual(self.new()[0]["视频类型"], ["AI+实拍"]); self.assertNotIn(self.new()[0]["脚本编号"], [x["number"] for x in self.plan()[1]])
    def test_reference(self):
        """爆款编号写进「参考视频」；同一条参考的两条不排在同一账号同一天。"""
        P.save_json(P.HOME / "references" / "R0123abcd" / "card.json", {"id": "R0123abcd", "link": "https://www.tiktok.com/@a/video/7600000000000000001"})
        w = self.clip("w.mp4", b"clip-w", lines=["Cold coffee again.", "Not on this desk."]); self.assertEqual(self.go("register", self.v, "--product", "mug", "--reference", "R9", "--write")[0], 2); self.assertEqual(self.new(), [])
        for f in (self.v, w): rc, o = self.go("register", f, "--product", "mug", "--reference", "R0123abcd", "--write"); self.assertEqual(rc, 0, o)
        self.assertEqual({r["参考视频"] for r in self.new()}, {"R0123abcd https://www.tiktok.com/@a/video/7600000000000000001"})
        items = self.plan(product="mug")[1]; self.assertEqual(len(items), 2); self.assertEqual(len({x["la"][:10] if "la" in x else x["la_date"] for x in items}), 2)
    def test_reference_other_column_type(self):
        P.save_json(P.HOME / "references" / "R0123abcd" / "card.json", {"id": "R0123abcd"}); self.fields([{**x, "type": "link"} if x["name"] == "参考视频" else x for x in self.fields()])
        rc, o = self.go("register", self.v, "--product", "mug", "--reference", "R0123abcd", "--write"); self.assertEqual(rc, 0, o); r = self.new()[0]; self.assertNotIn("参考视频", r); self.assertIn("参考：R0123abcd", r["备注"])
    def test_no_archive(self):
        f = self.d / "hand.mp4"; f.write_bytes(b"hand"); s = self.d / "s.txt"; s.write_text("# 标题\nHello there friend.\n", encoding="utf-8")
        self.assertEqual(self.go("register", f, "--product", "lamp")[0], 2); self.assertEqual(self.go("register", f, "--product", "lamp", "--script", s)[0], 2)
        rc, o = self.go("register", f, "--product", "lamp", "--script", s, "--video-type", "实拍", "--write"); self.assertEqual(rc, 0, o); self.assertEqual(self.new()[0]["英语脚本"], "Hello there friend.")
    def test_existing_row(self):
        self.rows.append({"record_id": "recH", "脚本编号": "20261222500", "主记录": True, "当前步骤": ["待剪辑"], "脚本产品": ["示例保温杯垫"], "英语脚本": " ".join(SCRIPT), "备注": "原备注"}); self.save()
        self.assertEqual(self.go("register", self.v, "--product", "lamp", "--number", "20261222500", "--write")[0], 2)
        rc, o = self.go("register", self.v, "--product", "mug", "--number", "20261222500", "--write"); self.assertEqual(rc, 0, o); r = self.db()["recH"]
        self.assertEqual(self.new(), []); self.assertEqual(r["当前步骤"], ["待排期"]); self.assertTrue(r["备注"].startswith("原备注"))
        self.assertEqual(self.go("register", self.clip("d.mp4", b"dd"), "--product", "mug", "--number", "20261222500", "--write")[0], 2)
    def test_existing_row_script_differs(self):
        self.rows.append({"record_id": "recH", "脚本编号": "20261222500", "主记录": True, "当前步骤": ["待剪辑"], "脚本产品": ["示例保温杯垫"], "英语脚本": "Other words."}); self.save()
        rc, o = self.go("register", self.v, "--product", "mug", "--number", "20261222500", "--write"); self.assertEqual(rc, 2); self.assertEqual(self.db()["recH"]["当前步骤"], ["待剪辑"])
    def ad(self, rid, handle, tag, hours, **kw):
        v = (int((P.now_bj() - dt.timedelta(hours=hours)).timestamp()) << 32) + 7
        self.rows.append({"record_id": rid, "发布情况": ["已发布"], "产品": ["示例保温杯垫"], "视频标题": "Hi " + tag, "发布连接": f"https://www.tiktok.com/@{handle}/video/{v}", **kw}); return str(v)
    def test_ads(self):
        a = self.ad("r1", "example_desk_1", "#ExampleBrand #MugWarmer #Gift", 5, 广告绑定情况=["杯垫计划"]); self.ad("r2", "example_desk_1", "#ExampleBrand #MugWarmer", 500); self.ad("r3", "someone", "#MugWarmer", 5)
        b = self.ad("r4", "example_home_1", "#ExampleBrand #LampMini", 6); self.ad("r5", "example_desk_1", "#ExampleBrand #MugWarmer", 7, 广告绑定情况=["杯垫计划"], 广告素材添加状态=["已添加-杯垫计划"]); self.save()
        rc, o = self.go("ads"); self.assertEqual(rc, 0, o); self.assertEqual(sorted(P.re.findall(r"^\d{15,}$", o, P.re.M)), sorted([a, b])); self.assertIn("示例计划-台灯", o); self.assertIn("当前开着的计划", o)
        self.go("ads-done", a, b); self.assertNotIn("广告素材添加状态", self.db()["r1"]); rc, o = self.go("ads-done", a, b, "--write"); self.assertEqual(rc, 0, o)
        d = self.db(); self.assertEqual((d["r1"]["广告绑定情况"], d["r1"]["广告素材添加状态"]), (["杯垫计划"], ["已添加-杯垫计划"])); self.assertEqual(d["r4"]["广告素材添加状态"], ["已添加-台灯计划"]); self.assertEqual(d["r1"]["发布情况"], ["已发布"])
        self.assertIn("没有要加", self.go("ads")[1])
    def test_ads_already_in_other_plan(self):
        v = self.ad("r1", "example_home_1", "#ExampleBrand #DeskLamp", 5, 广告绑定情况=["别的计划"]); self.save()
        o = self.go("ads")[1]; self.assertIn("已在别的计划", o); self.assertEqual(P.re.findall(r"^\d{15,}$", o, P.re.M), [])
        self.go("ads-done", v, "--write"); self.assertEqual(self.db()["r1"]["广告绑定情况"], ["别的计划"])
    def test_today(self):
        rc, o = self.go("today"); self.assertEqual(rc, 0, o); self.assertIn("示例台灯/示例台灯 Mini 3 条", o)
    def test_today_shows_tiktok_handle(self):
        t = P.now_bj() + P.dt.timedelta(hours=5)   # 表里的叫法和 TikTok 账号名不同，要显示后者，免得发错账号
        self.rows.append({"record_id": "recH", "关联脚本": [], "发布情况": [P.BY_HAND_WAIT], "发布账号": ["示例账号二"], "发布日期": t.strftime("%Y-%m-%d %H:%M"), "发布核验说明": P.BY_HAND, "视频标题": "x"}); self.save()
        rc, o = self.go("today"); self.assertEqual(rc, 0, o); self.assertIn("@example_home_2", o); self.assertNotIn("@示例账号二", o)
del tp.Base
if __name__ == "__main__": unittest.main(argv=[sys.argv[0]])
