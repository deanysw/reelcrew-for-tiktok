"""python3 tests/test_ref.py —— 不连网，不碰真实数据。"""
import contextlib, io, json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT / "scripts"))
import ref as R
LINK = "https://www.tiktok.com/@someone/video/7600000000000000001"
TEXT = "I was today years old when I found this little lamp.\nIt folds flat and fits in my bag.\nLink is right here."
GOOD = {"verdict": "用", "why": "问题一样", "product": "lamp", "buy_reason": "小空间", "opening": "先看到问题", "structure": ["问题", "演示"], "proof": "折叠动作", "borrow": ["开头"], "avoid": ["原句"], "unknown": ["画面未知"]}

class T(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.d, True); (self.d / "profile").mkdir()
        (self.d / "profile/config.json").write_text(json.dumps({"products": {"lamp": {"name": "示例台灯"}}}), encoding="utf-8")
        old = dict(os.environ); self.addCleanup(lambda: (os.environ.clear(), os.environ.update(old))); os.environ.update(CREW_HOME=str(self.d / "home"), CREW_PROFILE=str(self.d / "profile"))
        self.net = []; f = R.fetch; self.addCleanup(setattr, R, "fetch", f); R.fetch = self.fake
    def fake(self, url, limit=0):
        self.net.append(url)
        if "vm.tiktok.com" in url: return LINK + "?_r=1", b""
        if "oembed" in url and "7600000000000000001" in url: return url, json.dumps({"title": "tiny lamp", "author_name": "Someone"}).encode()
        raise OSError("offline")
    def go(self, *a):
        o = io.StringIO()
        with contextlib.redirect_stdout(o), contextlib.redirect_stderr(o): rc = R.main([str(x) for x in a])
        return rc, o.getvalue()
    def ids(self): return [c["id"] for c in R.cards()]
    def put(self, name, x): f = self.d / name; f.write_text(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False), encoding="utf-8"); return f
    def test_link_forms_are_one(self):
        for u in (LINK + "?is_from_webapp=1&sender=2", "看这个 https://vm.tiktok.com/ZMabc/ 很火", "https://www.kalodata.com/video/detail?id=7600000000000000001&region=US"):
            rc, o = self.go("add", "--link", u); self.assertEqual(rc, 0, o)
        self.assertEqual(len(self.ids()), 1); c = R.cards()[0]; self.assertEqual((c["title"], R.state(c)), ("tiny lamp", "只有链接")); self.assertIn("还不知道：画面、台词", o)
    def test_other_platforms_and_offline(self):
        for u in ("https://www.youtube.com/watch?v=aaa", "https://www.youtube.com/watch?v=bbb", "https://www.instagram.com/reel/Cxyz/?igsh=1", "https://www.tiktok.com/@x/video/7600000000000000099"):
            rc, o = self.go("add", "--link", u); self.assertEqual(rc, 0, o)
        self.assertEqual(len(self.ids()), 4); self.assertIn("没查到标题", o); self.assertEqual(self.go("add", "--link", "没有链接")[0], 2)
    def test_link_only_cannot_be_analysed(self):
        self.go("add", "--link", LINK); rc, o = self.go("save", self.ids()[0], "--json", self.put("a.json", GOOD)); self.assertEqual(rc, 2); self.assertIn("只有链接", o)
    def test_text_to_script(self):
        rc, o = self.go("add", "--text", TEXT); self.assertEqual(rc, 0, o); i = self.ids()[0]
        for bad, w in (({**GOOD, "proof": ""}, "proof"), ({**GOOD, "product": "x"}, "可选：lamp"), ({**GOOD, "unknown": []}, "画面没看到"), ({**GOOD, "verdict": "好"}, "只能填")):
            rc, o = self.go("save", i, "--json", self.put("a.json", bad)); self.assertEqual(rc, 2); self.assertIn(w, o)
        rc, o = self.go("save", i, "--json", self.put("a.json", GOOD)); self.assertEqual(rc, 0, o); o = self.go("show", i)[1]; self.assertIn(f"# 参考: {i}", o); self.assertIn("问题 → 演示", o)
        rc, o = self.go("used", i, "--script", self.put("s.txt", "# 角度: a\nHonestly it folds flat and fits in my bag so well.\n")); self.assertEqual(rc, 1); self.assertIn("it folds flat and fits in my bag", o); self.assertNotIn("scripts", R.cards()[0])
        rc, o = self.go("used", i, "--script", self.put("s.txt", "# 角度: a\nMy desk is tiny, so this one closes up small.\n")); self.assertEqual(rc, 0, o); self.assertEqual(R.state(R.cards()[0]), "写过稿")
    def test_merge_and_conflict(self):
        self.go("add", "--link", LINK); i = self.ids()[0]; rc, o = self.go("add", "--to", i, "--text", TEXT); self.assertEqual(rc, 0, o); self.assertEqual(self.ids(), [i])
        rc, o = self.go("add", "--text", TEXT.upper()); self.assertIn("之前收过", o); self.assertEqual(self.ids(), [i])
        self.go("add", "--text", "A totally different set of words here"); j = next(x for x in self.ids() if x != i); self.assertEqual(self.go("add", "--to", j, "--link", LINK)[0], 2); self.assertEqual(self.go("add", "--to", "../x", "--text", TEXT)[0], 2)
    def test_subtitles_and_chinese(self):
        f = self.put("a.srt", "1\n00:00:00,000 --> 00:00:01,000\n<i>Hello there friend</i>\n\n2\n00:00:01,000 --> 00:00:02,000\nIt folds flat\n"); self.go("add", "--script", f); self.assertEqual(R.cards()[0]["script"], "Hello there friend\nIt folds flat")
        g = self.d / "gb.txt"; g.write_bytes("这盏小台灯可以折起来放进包里".encode("gb18030")); rc, o = self.go("add", "--script", g); self.assertEqual(rc, 0, o); self.assertEqual(R.copied("这盏小台灯可以折起来放进包里", "你看它可以折起来放进包里啊"), ["可 以 折 起 来 放 进 包 里".replace(" ", "")])
    def test_table(self):
        f = self.put("b.csv", f"﻿视频,成交金额,链接\na,$100,{LINK}\nb,$90,https://www.tiktok.com/@y/video/7600000000000000002\nc,$1,\nd,$100,{LINK}?x=1\n"); rc, o = self.go("add", "--table", f); self.assertEqual(rc, 0, o)
        self.assertIn("新收 2 条，之前收过 1 条", o); self.assertIn("第 4 行", o); self.assertEqual(self.net, []); self.assertIn("成交金额 $100", self.go("list")[1]); self.assertEqual(self.go("add", "--table", "x.xlsx")[0], 2)
    def test_not_used(self):
        self.go("add", "--text", TEXT); i = self.ids()[0]; rc, o = self.go("save", i, "--json", self.put("a.json", {"verdict": "不用", "why": "只靠这个人"})); self.assertEqual(rc, 0, o); self.assertNotIn(i, self.go("list")[1]); self.assertIn(i, self.go("list", "--all")[1])
    @unittest.skipUnless(shutil.which("ffmpeg"), "没有 FFmpeg")
    def test_video_image_transcribe(self):
        v = self.d / "v.mp4"; subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=180x320:d=4:r=10", "-f", "lavfi", "-i", "sine=d=4", "-pix_fmt", "yuv420p", "-shortest", str(v)], check=True)
        rc, o = self.go("add", "--video", v); self.assertEqual(rc, 0, o); i = self.ids()[0]; d = R.store() / i; self.assertTrue((d / "开头.jpg").is_file() and (d / "全片.jpg").is_file()); self.assertEqual(R.cards()[0]["look"]["seconds"], 4.0)
        self.assertEqual(self.go("add", "--to", i, "--image", d / "开头.jpg")[0], 0)
        b = self.d / "bin"; b.mkdir(); w = b / "whisper"; w.write_text("#!/bin/sh\n'''exec' \"%s\" \"$0\" \"$@\"\n' '''\nimport sys,json\na=sys.argv\nopen(a[a.index('--output_dir')+1]+'/a.json','w').write(json.dumps({'text':'x','segments':[{'start':0,'text':' My tiny desk lamp'},{'start':1.5,'text':' folds up'}]}))\n" % sys.executable); w.chmod(0o755)
        which = R.shutil.which; R.shutil.which = lambda n: None if "whisper" in n else which(n); self.addCleanup(setattr, R.shutil, "which", which)
        rc, o = self.go("transcribe", i); self.assertEqual(rc, 2); self.assertIn("用户同意就运行", o)
        R.shutil.which = which; os.environ["PATH"] = f"{b}{os.pathsep}{os.environ['PATH']}"
        if which("mlx_whisper"): return
        rc, o = self.go("transcribe", i); self.assertEqual(rc, 0, o); self.assertEqual(R.cards()[0]["script"], "My tiny desk lamp\nfolds up")
        bad = self.d / "bad.mp4"; bad.write_bytes(b"x"); self.assertEqual(self.go("add", "--video", bad)[0], 2); self.assertEqual(len(self.ids()), 1); self.assertEqual(len(list(R.store().iterdir())), 1)
if __name__ == "__main__": unittest.main(argv=[sys.argv[0]])
