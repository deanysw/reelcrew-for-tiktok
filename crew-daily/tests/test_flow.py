"""python3 tests/test_flow.py —— 成片以前的几步。用假的飞书，不连网、不碰真实数据。"""
import contextlib, hashlib, importlib.util, io, json, os, shutil, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tp", ROOT.parent / "crew-publish" / "tests" / "test_publish.py"); tp = importlib.util.module_from_spec(spec); spec.loader.exec_module(tp)
sys.path.insert(0, str(ROOT / "scripts"))
import daily as D, flow as F
P = tp.P
EN = "Every running group has one person who forgets the lamp cable. You are about to start, and here it comes again. So I keep this little light on my desk, plug it in, and it just works. No more digging through the drawer every single morning."
JOB = {"product": "lamp", "英语脚本": EN, "中文对照": "每个跑团都有一个总忘带线的人。", "画面提示": "00:00–00:05｜手拿台灯", "内容主题": "L-01｜上班族｜桌面", "切入点": "总忘带线的人", "用户痛点": "每天翻抽屉", "转化逻辑": "痛点 → 演示 → 省事", "备注": "依据 简报"}

class T(tp.Base):
    def setUp(self):
        super().setUp(); self.c["fields"] = {"配音文件": "英语配音F", "画面提示": "逐帧脚本"}; self.c["options"] = {"当前步骤": {"待排期": "待定时"}}
        self.c["flow"] = {"voice_seconds": [15, 60], "theme_pattern": {"lamp": r"^L-\d\d｜[^｜]+｜."}, "theme_help": "要写成 代码｜人群｜主题", "script_block": {"*": [[r"\bcoupon\b", "价格会变"]]}, "products": ["lamp"]}
        steps = [{"name": x} for x in ("脚本复制", "待配音", "待剪辑", "人工剪辑", "待定时", "已排期", "已发布")]
        fs = [P.FT.definition(P, self.c, k, P.col(k)) for k in P.FT.SPEC]; next(x for x in fs if x["name"] == "当前步骤")["options"] = steps; have = {x["name"] for x in fs}
        fs += [{"name": P.col(k), "type": t, **({"options": [{"name": "可剪"}, {"name": "缺镜头"}]} if k == "素材状态" else {})} for k, t in F.KINDS.items() if P.col(k) not in have]
        self.fields(fs); Path(os.environ["FAKE_DB"] + ".files").mkdir(); F.seconds = lambda f: self.sec; self.sec = 24.0; os.environ.pop("FAKE_BROKEN", None)
        for r in self.rows: r["当前步骤"] = ["已发布"]
        self.save(); self.mp3 = self.d / "v.mp3"; self.mp3.write_bytes(b"voice-1")
    def go(self, *a):
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = F.main([str(x) for x in a])
        return rc, o.getvalue()
    def job(self, **kw): f = self.d / "s.json"; f.write_text(json.dumps({**JOB, **kw}, ensure_ascii=False), encoding="utf-8"); return f
    def row(self, no): return next(r for r in self.db().values() if r.get("脚本编号") == no)
    def new(self):
        rc, o = self.go("script", self.job(), "--write"); self.assertEqual(rc, 0, o); return next(r["脚本编号"] for r in self.db().values() if r["record_id"].startswith("recNEW"))
    def edit(self, no, **kw): self.rows = list(self.db().values()); next(r for r in self.rows if r.get("脚本编号") == no).update(kw); self.save()
    def test_whole_way(self):
        before = self.db(); rc, o = self.go("script", self.job()); self.assertEqual((rc, self.db()), (0, before), o)   # 预览不写
        no = self.new(); r = self.row(no); self.assertEqual((r["当前步骤"], r["脚本产品"], r["主记录"], r["逐帧脚本"]), (["待配音"], ["示例台灯"], True, JOB["画面提示"]))
        log = json.loads(r["脚本审核记录"]); self.assertEqual((log[0]["record_id"], log[0]["script_sha256"], log[0]["parent_sha"]), (r["record_id"], hashlib.sha256(EN.encode()).hexdigest(), None)); self.assertFalse(r.get("异常原因"))
        rc, o = self.go("voice", no, "--audio", self.mp3, "--by", "Kokoro af_heart", "--write"); self.assertEqual(rc, 2); self.assertIn("还没确认镜头", o)
        rc, o = self.go("shots", no, "--ok", "--write"); self.assertEqual(rc, 0, o); self.assertTrue(self.row(no)["镜头检查"].startswith("素材齐全｜")); self.assertTrue(self.row(no)["镜头检查"].endswith(log[0]["script_sha256"]))
        rc, o = self.go("voice", no, "--audio", self.mp3, "--by", "Kokoro af_heart", "--write"); self.assertEqual(rc, 0, o)
        r = self.row(no); self.assertEqual((r["当前步骤"], r["素材状态"], len(r["英语配音F"]), r["英语配音F"][0]["name"]), (["待剪辑"], ["可剪"], 1, f"{no}_Kokoro-af-heart.mp3")); self.assertIn("24.00 秒", r["配音说明"])
        rc, o = self.go("pull", no, "--out", self.d / "out"); self.assertEqual(rc, 0, o); self.assertEqual((self.d / "out" / no / f"{no}_Kokoro-af-heart.mp3").read_bytes(), b"voice-1"); self.assertEqual((self.d / "out" / no / "台词.txt").read_text("utf-8"), EN)
        (self.d / "cut.mp4").write_bytes(b"cut"); (self.d / "s.txt").write_text(EN)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out): rc = D.main(["register", str(self.d / "cut.mp4"), "--product", "lamp", "--number", no, "--script", str(self.d / "s.txt"), "--video-type", "实拍", "--write"])
        self.assertEqual(rc, 0, out.getvalue()); self.assertEqual(self.row(no)["当前步骤"], ["待定时"]); self.assertEqual({k: v for k, v in self.db().items() if k in before}, before)   # 别的行一个字没动
    def test_register_needs_row(self):
        (self.d / "cut.mp4").write_bytes(b"cut"); (self.d / "s.txt").write_text("Something new to say here.")
        with contextlib.redirect_stderr(io.StringIO()) as e: rc = D.main(["register", str(self.d / "cut.mp4"), "--product", "lamp", "--script", str(self.d / "s.txt"), "--video-type", "实拍", "--write"])
        self.assertEqual(rc, 2); self.assertIn("flow.py script", e.getvalue())
    def test_bad_scripts(self):
        n = len(self.db())
        for kw, w in (({"英语脚本": "Too short."}, "秒"), ({"内容主题": "随便写"}, "内容主题"), ({"切入点": ""}, "切入点"), ({"英语脚本": EN + " Use my coupon."}, "coupon"), ({"英语脚本": EN + " 中文"}, "中文"), ({"product": "mug"}, "不写新稿"), ({"product": "x"}, "product")):
            rc, o = self.go("script", self.job(**kw), "--write"); self.assertEqual(rc, 2, o); self.assertIn(w, o)
        self.assertEqual(len(self.db()), n); self.new(); rc, o = self.go("script", self.job(), "--write"); self.assertEqual(rc, 2); self.assertIn("台词一样", o)
    def test_missing_then_shots_only(self):
        no = self.new(); rc, o = self.go("shots", no, "--missing", "插墙; 挂包", "--write"); self.assertEqual(rc, 0, o); r = self.row(no)
        self.assertEqual((r["当前步骤"], r["素材状态"], r["异常原因"], r["镜头检查"]), (["脚本复制"], ["缺镜头"], "缺镜头：插墙；挂包", "缺镜头：插墙；挂包"))
        self.assertEqual(self.go("take", no, "--write")[0], 2); rc, o = self.go("script", self.job(画面提示="00:00–00:05｜换个镜头"), "--number", no, "--write"); self.assertEqual(rc, 0, o); r = self.row(no)
        self.assertEqual((r["当前步骤"], r["异常原因"], r["镜头检查"], r["逐帧脚本"]), (["待配音"], None, None, "00:00–00:05｜换个镜头")); self.assertEqual([x["reason"] for x in json.loads(r["脚本审核记录"])], ["new", "shots-rewrite"])
    def test_rewrite_needs_reason_and_new_voice(self):
        no = self.new(); self.go("shots", no, "--ok", "--write"); self.go("voice", no, "--audio", self.mp3, "--by", "A", "--write"); en2 = EN.replace("little light", "small light")
        rc, o = self.go("script", self.job(英语脚本=en2), "--number", no, "--write"); self.assertEqual(rc, 2); self.assertIn("--rewrite", o)
        rc, o = self.go("script", self.job(英语脚本=en2), "--number", no, "--rewrite", "换说法", "--write"); self.assertEqual(rc, 0, o); r = self.row(no); self.assertEqual(r["当前步骤"], ["待配音"])
        log = json.loads(r["脚本审核记录"]); self.assertEqual(log[1]["parent_sha"], log[0]["script_sha256"]); self.assertEqual((P.HOME / "versions" / r["record_id"] / f"{log[0]['script_sha256']}.txt").read_text("utf-8"), EN)
        self.go("shots", no, "--ok", "--write"); self.assertEqual(self.go("voice", no, "--keep")[0], 2); self.assertIn("--replace", self.go("show", no)[1]); self.mp3.write_bytes(b"voice-2"); rc, o = self.go("voice", no, "--audio", self.mp3, "--by", "A", "--write"); self.assertEqual(rc, 2); self.assertIn("已经有配音", o)
        rc, o = self.go("voice", no, "--audio", self.mp3, "--by", "A", "--replace", "--write"); self.assertEqual(rc, 0, o); r = self.row(no); self.assertEqual(len(r["英语配音F"]), 1); self.assertEqual(r["当前步骤"], ["待剪辑"]); self.assertIn(f"--product lamp --number {no}", self.go("show", no)[1])
        self.assertEqual([f.read_bytes() for f in (P.HOME / "versions" / r["record_id"]).glob("配音-*")], [b"voice-1"])
    def test_voice_refuses(self):
        no = self.new(); self.go("shots", no, "--ok", "--write"); self.sec = 8
        self.assertIn("8.0 秒", self.go("voice", no, "--audio", self.mp3, "--by", "A", "--write")[1]); self.sec = 24; os.environ["FAKE_BROKEN"] = "1"
        rc, o = self.go("voice", no, "--audio", self.mp3, "--by", "A", "--write"); self.assertEqual(rc, 2); self.assertIn("对不上", o); self.assertEqual(self.row(no)["当前步骤"], ["待配音"])
    def test_keep_old_voice(self):
        no = self.new(); self.edit(no, 英语配音F=[{"file_token": "t", "name": "old.mp3"}]); self.go("shots", no, "--ok", "--write"); rc, o = self.go("voice", no, "--keep", "--write"); self.assertEqual(rc, 0, o); self.assertEqual(self.row(no)["当前步骤"], ["待剪辑"])
    def test_leaves_others_alone(self):
        no = self.new()
        for kw, w in (({"当前步骤": ["人工剪辑"]}, "人工剪辑"), ({"当前步骤": ["已发布"]}, "已发布"), ({"当前步骤": ["待配音"], "异常原因": "已作废：黑五"}, "已作废")):
            self.edit(no, **kw); before = self.db()
            for cmd in (("shots", no, "--ok"), ("take", no), ("script", self.job(), "--number", no)): rc, o = self.go(*cmd, "--write"); self.assertEqual(rc, 2, o); self.assertIn(w, o)
            self.assertEqual(self.db(), before)
    def test_mark_while_old_flow_runs(self):
        self.c["legacy_automation"] = {"until": P.now_bj().date().isoformat(), "blocked_bj": ["99:98", "99:99"], "note": "n"}; self.c["flow"]["number_from"] = 601; no = self.new(); self.assertTrue(no.endswith("601")); self.assertEqual(self.row(no)["异常原因"], "试跑：测试 在做")
        self.go("shots", no, "--missing", "插墙", "--write"); self.assertEqual(self.row(no)["异常原因"], "试跑：测试 在做｜缺镜头：插墙"); self.go("shots", no, "--ok", "--write"); self.assertEqual(self.row(no)["异常原因"], "试跑：测试 在做")
        rc, o = self.go("voice", no, "--audio", self.mp3, "--by", "A", "--write"); self.assertEqual(rc, 0, o); self.assertEqual(self.row(no)["异常原因"], "试跑：测试 在做")
        with contextlib.redirect_stderr(io.StringIO()) as e: self.assertEqual(D.main(["release", no]), 2)
        self.assertIn("还没剪好", e.getvalue()); (self.d / "cut.mp4").write_bytes(b"cut"); (self.d / "s.txt").write_text(EN)
        with contextlib.redirect_stdout(io.StringIO()): self.assertEqual(D.main(["register", str(self.d / "cut.mp4"), "--product", "lamp", "--number", no, "--script", str(self.d / "s.txt"), "--video-type", "实拍", "--write"]), 0); self.assertEqual(D.main(["release", no]), 0)
        self.assertIsNone(self.row(no)["异常原因"])
    def test_old_stock_with_banned_words(self):
        no = self.new(); self.edit(no, 当前步骤=["脚本复制"], 英语脚本=EN + " Use my coupon."); rc, o = self.go("take", no, "--write"); self.assertEqual(rc, 2); self.assertIn("coupon", o)
        self.edit(no, 英语脚本=EN); rc, o = self.go("take", no, "--write"); self.assertEqual(rc, 0, o); self.assertEqual(self.row(no)["当前步骤"], ["待配音"])
    def test_list_leaves_out_stuck(self):
        no = self.new(); self.edit(no, 当前步骤=["脚本复制"], 英语脚本=EN + " Use my coupon."); o = self.go("list")[1]; self.assertIn("能往下做 0 条", o); self.assertIn("1 条要先改稿", o); self.assertIn("coupon", self.go("show", no)[1])
        self.edit(no, 当前步骤=["待剪辑"], 英语脚本=None); self.assertIn("台词是空的", self.go("show", no)[1]); self.edit(no, 英语脚本=EN, **{P.col("成片文件"): "x.mp4"}); self.assertIn("已经有成片", self.go("show", no)[1])
    def test_redo_voice(self):
        no = self.new(); self.go("shots", no, "--ok", "--write"); self.edit(no, 英语配音F=[{"file_token": "t", "name": "old.mp3"}], 逐帧脚本="小改台词，要重新配音"); self.assertIn("--replace", self.go("show", no)[1]); self.assertEqual(self.go("voice", no, "--keep", "--write")[0], 2)
    def test_no_receipt(self):
        real = P.put
        def lost(rid, p): real(rid, p); raise P.Stop("没有回执。")
        def never(rid, p): raise P.Stop("没有回执。")
        no = self.new(); s, F.time.sleep = F.time.sleep, lambda n: None
        try:
            P.put = never; rc, o = self.go("shots", no, "--ok", "--write"); self.assertEqual(rc, 2); self.assertIn("没有写进去", o)
            P.put = lost; rc, o = self.go("shots", no, "--ok", "--write"); self.assertEqual(rc, 0, o); self.assertIn("写进去了", o)
        finally: P.put, F.time.sleep = real, s
    def test_check_and_list(self):
        self.assertEqual(self.go("check")[0], 0); no = self.new(); rc, o = self.go("list"); self.assertEqual(rc, 0, o); self.assertIn(f"flow.py shots {no}", o); self.assertEqual(self.go("show", no)[0], 0)
        f = [x for x in self.fields() if x["name"] != "转化逻辑"]; self.fields(f); rc, o = self.go("check"); self.assertEqual(rc, 1); self.assertIn("转化逻辑", o); self.edit(no, 英语脚本=EN + " Ok."); before = self.db(); self.assertEqual(self.go("shots", no, "--ok", "--write")[0], 2); self.assertEqual(self.db(), before)
    def test_someone_changed_it(self):
        no = self.new(); real = F.require
        def sneak(): self.edit(no, 当前步骤=["待剪辑"])
        F.require = sneak
        try: rc, o = self.go("shots", no, "--ok", "--write")
        finally: F.require = real
        self.assertEqual(rc, 2); self.assertIn("被别人改过", o)

if __name__ == "__main__": unittest.main()
