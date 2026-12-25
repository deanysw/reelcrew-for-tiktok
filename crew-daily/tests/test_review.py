"""python3 tests/test_review.py —— 审片。用假的飞书，不连网、不碰真实数据。"""
import contextlib, datetime as dt, importlib.util, io, sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("tp", ROOT.parent / "crew-publish" / "tests" / "test_publish.py"); tp = importlib.util.module_from_spec(spec); spec.loader.exec_module(tp)
sys.path.insert(0, str(ROOT / "scripts"))
import daily as D, review as R
P = tp.P

class T(tp.Base):
    def setUp(self):
        super().setUp(); self.c["review"] = {"required": True}
        self.v1 = self.d / "v1.mp4"; self.v1.write_bytes(b"cut-1"); self.v2 = self.d / "v2.mp4"; self.v2.write_bytes(b"cut-2"); self.txt = self.d / "s.txt"; self.txt.write_text("This lamp folds flat. It charges with one cable. It fits in any bag.")
        rc, o = self.run_on(D, "register", self.v1, "--product", "lamp", "--script", self.txt, "--video-type", "实拍", "--write"); self.assertEqual(rc, 0, o); self.no = next(r["脚本编号"] for r in self.db().values() if r["record_id"].startswith("recNEW"))
    def run_on(self, m, *a):
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = m.main([str(x) for x in a])
        return rc, o.getvalue()
    def go(self, *a): return self.run_on(R, *a)
    def row(self): return next(r for r in self.db().values() if r.get("脚本编号") == self.no)
    def edit(self, **kw): self.rows = list(self.db().values()); next(r for r in self.rows if r.get("脚本编号") == self.no).update(kw); self.save()
    def plan(self):
        items, skip = P.build_plan(P.load_rows(), P.cfg(), only={self.no}); return items, " ".join(x["why"] for x in skip)
    def test_wait_then_pass(self):
        self.assertEqual(self.row()["异常原因"], "待审片"); self.assertFalse(self.plan()[0]); self.assertIn(self.no, self.go("list")[1]); before = self.db()
        self.assertEqual(self.go("pass", self.no)[0], 0); self.assertEqual(self.db(), before)   # 预览不写
        rc, o = self.go("pass", self.no, "--write"); self.assertEqual(rc, 0, o); self.assertIsNone(self.row()["异常原因"]); self.assertIn("审片通过", self.row()["备注"]); self.assertEqual(len(self.plan()[0]), 1, self.plan()[1])
    def test_clearing_by_hand_is_not_a_pass(self):
        self.edit(异常原因=None); items, why = self.plan(); self.assertFalse(items); self.assertIn("还没过审片", why)
    def test_fix_swap_review_again(self):
        rc, o = self.go("fix", self.no, "--note", "第 2 个镜头换掉", "--write"); self.assertEqual(rc, 0, o); self.assertEqual(self.row()["异常原因"], "审片要改：第 2 个镜头换掉"); self.assertIn("第 2 个镜头换掉", self.go("list")[1]); self.assertEqual(self.go("pass", self.no, "--write")[0], 2)
        self.assertEqual(self.go("swap", self.no, self.v1, "--same-script", "--write")[0], 2)   # 还是旧文件
        rc, o = self.go("swap", self.no, self.v2, "--same-script", "--write"); self.assertEqual(rc, 0, o); r = self.row(); self.assertEqual(r["异常原因"], "待审片"); f = P.final_of(r, self.no); self.assertEqual(f[1], D.sha_of(self.v2)); self.assertTrue(f[0].endswith("-F-v2.mp4")); self.assertEqual(P.local_path(f[0], P.cfg()).read_bytes(), b"cut-2"); self.assertIn("旧版", r[P.col("成片文件")])
        self.assertFalse(self.plan()[0]); self.assertEqual(self.go("pass", self.no, "--write")[0], 0); self.assertEqual(self.plan()[0][0]["sha256"], D.sha_of(self.v2))
    def test_swap_after_pass(self):
        self.go("pass", self.no, "--write"); self.assertEqual(self.go("swap", self.no, self.v2, "--same-script", "--write")[0], 2); rc, o = self.go("swap", self.no, self.v2, "--same-script", "--force", "--write"); self.assertEqual(rc, 0, o); self.edit(异常原因=None); self.assertFalse(self.plan()[0])
    def test_swap_new_words(self):
        t = self.d / "n.txt"; t.write_text("This small lamp folds flat. It charges with one cable. It fits in any bag."); self.assertIn("--rewrite", self.go("swap", self.no, self.v2, "--script", t, "--write")[1])
        rc, o = self.go("swap", self.no, self.v2, "--script", t, "--rewrite", "换说法", "--write"); self.assertEqual(rc, 0, o); self.assertIn("small lamp", self.row()["英语脚本"]); self.assertIn("还是旧版", self.row()["备注"])
    def test_old_flow_running(self):
        self.c["legacy_automation"] = {"until": P.now_bj().date().isoformat(), "blocked_bj": ["99:98", "99:99"], "note": "n"}; self.assertEqual(self.go("pass", self.no, "--write")[0], 0); self.assertEqual(self.row()["异常原因"], "试跑：测试，等本人排期"); self.assertFalse(self.plan()[0])
        self.assertEqual(self.run_on(D, "release", self.no)[0], 0); self.assertEqual(len(self.plan()[0]), 1)
    def test_leaves_others_alone(self):
        self.edit(异常原因="已作废"); before = self.db()
        for cmd in (("pass", self.no), ("fix", self.no, "--note", "x"), ("mark", self.no), ("swap", self.no, self.v2, "--same-script")): self.assertEqual(self.go(*cmd, "--write")[0], 2)
        self.assertEqual(self.db(), before)
    def test_mark_old_ones(self):
        self.edit(异常原因=None); self.assertIn("没标：4 条", self.go("list")[1]); self.assertEqual(self.go("mark", self.no, "--write")[0], 0); self.assertEqual(self.row()["异常原因"], "待审片")
    def test_video_in_table(self):
        import os; Path(os.environ["FAKE_DB"] + ".files").mkdir(); self.c["review"]["video"] = True; self.c["fields"] = {"审片视频": "英语成片1"}; rc, o = self.go("pass", self.no); self.assertEqual(rc, 2); self.assertIn("还没传进表里", o)
        rc, o = self.go("upload", self.no, "--write"); self.assertEqual(rc, 0, o); self.assertEqual(len(self.row()["英语成片1"]), 1); self.go("fix", self.no, "--note", "x", "--write"); old = self.row()["英语成片1"]
        rc, o = self.go("swap", self.no, self.v2, "--same-script", "--write"); self.assertEqual(rc, 0, o); x = self.row()["英语成片1"]; self.assertEqual([y["name"] for y in x], [f"{self.no}-F-v2.mp4"])
        self.edit(英语成片1=old); rc, o = self.go("pass", self.no, "--write"); self.assertEqual(rc, 2); self.assertIn("不是最新", o)   # 看的是旧片，不算
        self.go("upload", self.no, "--write"); self.assertEqual(self.go("pass", self.no, "--write")[0], 0); os.environ["FAKE_BROKEN"] = "1"
        try: self.assertIn("补传", self.go("swap", self.no, self.clip3(), "--same-script", "--force", "--write")[1])
        finally: os.environ.pop("FAKE_BROKEN")
        self.assertEqual(self.go("pass", self.no, "--write")[0], 2)
    def clip3(self): f = self.d / "v3.mp4"; f.write_bytes(b"cut-3"); return f
    def test_reminds_banned_words(self):
        self.c["flow"] = {"script_block": {"lamp": [[r"\bfolds flat\b", "停用了"]]}}
        for cmd in (("list",), ("show", self.no), ("pass", self.no)): rc, o = self.go(*cmd); self.assertEqual(rc, 0, o); self.assertIn("停用了", o)
        self.go("fix", self.no, "--note", "x", "--write"); self.assertNotIn("通过：", self.go("pass", self.no)[1])
    def test_skip_by_number(self):
        self.c["review"]["skip"] = [int(self.no)]; self.assertFalse(self.plan()[0])   # 表里还标着待审片
        self.edit(异常原因=None); self.assertEqual(len(self.plan()[0]), 1, self.plan()[1]); self.assertIn("通过：1 条", self.go("list")[1])
        rc, o = self.go("swap", self.no, self.v2, "--same-script", "--force", "--write"); self.assertEqual(rc, 0, o); self.edit(异常原因=None); self.assertFalse(self.plan()[0])   # 换了片，免审作废
    def test_off_by_default(self):
        self.c.pop("review"); self.edit(异常原因=None); self.assertEqual(len(self.plan()[0]), 1); self.assertEqual(self.go("list")[0], 2)

if __name__ == "__main__": unittest.main()
