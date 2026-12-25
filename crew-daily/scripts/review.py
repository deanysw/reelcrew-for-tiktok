#!/usr/bin/env python3
"""审片：剪好登记以后、排期以前，由负责人看一遍。资料夹的 config.json 里 review.required 是 true 才用得到，没过审的排不了期。
标记写在主记录的「异常原因」：「待审片」、「审片要改：意见」。通过后清空（和旧自动流程并行时换成「试跑」标记，防止被它抢先发出去），
并在「备注」记一行「【审片通过｜编号-F｜校验码｜日期】谁」。换了成片，校验码变了，要重新审。

  review.py list [--limit 10]                       只读：待审的、要改的、过审等排期的
  review.py show <编号>                              只读：成片在哪、台词、上次的意见
  review.py pass <编号…> [--write]                   负责人说通过才用
  review.py fix <编号> --note "具体改什么" [--write]    负责人说要改，记下原话
  review.py swap <编号> <新成片.mp4> [--script 新台词.txt --rewrite 原因] [--write]   改好了换片，回到待审
  review.py upload <编号…> [--write]                把现在这一版成片传进表里，让负责人在飞书直接点开看（review.video 是 true 才有；登记和换片会自动传）
  review.py mark <编号…> [--write]                   给已经登记、还没标记的片子补上「待审片」
"""
import argparse, re, shutil, subprocess, sys, tempfile, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import daily as D
P, Stop, flat, num, words = D.P, D.Stop, D.flat, D.num, D.words
WAIT, FIX = P.REVIEW_WAIT, P.REVIEW_FIX

def need():
    if not P.review_on(): raise Stop("资料夹里没有打开审片（config.json 的 review.required），剪好就能排期")
def why(r): return flat(r.get("异常原因")).strip()
def status(r):
    t = why(r)
    if t.startswith(WAIT): return "待审"
    if t.startswith(FIX): return "要改"
    if t and not t.startswith(D.TRIAL): return "其他"
    return "通过" if P.reviewed(r) else "没标"
def find(rows, no):
    hit = D.find_masters(rows, no)
    if len(hit) != 1: raise Stop(f"编号 {no} 的主记录有 {len(hit)} 行，应该正好 1 行")
    r = hit[0]
    if flat(r.get("当前步骤")) != "待排期": raise Stop(f"{no} 现在是「{P.shown('当前步骤', flat(r.get('当前步骤')))}」，只有「{P.shown('当前步骤', '待排期')}」的片子能审")
    if status(r) == "其他": raise Stop(f"{no} 的「异常原因」写着别的事：{why(r)[:80]}。先处理那个，没有动它")
    if not P.final_of(r, no): raise Stop(f"{no} 的「{P.col('成片文件')}」里没有成片路径和校验码，不知道审的是哪一版")
    return r
def save(r, p, no):
    b = P.get(r["record_id"], "当前步骤", "异常原因", "成片文件")
    if any(flat(b.get(k)) != flat(r.get(k)) for k in ("当前步骤", "异常原因", "成片文件")): raise Stop(f"{no} 刚刚被别人改过，没有写。重新看一遍再决定")
    P.put_check(r["record_id"], p)
def name():
    n = P.local().get("name")
    if not n and P.table_kind() != "local": raise Stop("先运行 crew-publish 的 publish.py config --name 你的名字（记在表里，知道是谁审的）")
    return n or "本人"
def write(a, todo, done):
    if not a.write: print("\n以上是预览，还没有写。用户说可以，再加 --write。"); return 0
    P.FT.require(P, ["异常原因", "备注"])
    for r, no, p in todo: save(r, p, no); print(f"✓ {no} {done}")
    return 0
def where(r, no): f = P.final_of(r, no); return P.local_path(f[0], P.cfg()) if f else "没有成片路径"

def warn(r):
    """台词碰到现在的规矩。只提醒，改不改由负责人定。"""
    if not P.cfg().get("flow"): return ""
    import flow as F
    k = P.product_kind(r, P.cfg())[0]; return "；".join(F.banned(flat(r.get("英语脚本")), k)) if k else ""
def video_on(): return P.table_kind() == "feishu" and bool((P.cfg().get("review") or {}).get("video"))
VIDEO = "审片视频"
def videos(rid): x = P.get(rid, VIDEO).get(VIDEO); return [y for y in x if isinstance(y, dict)] if isinstance(x, list) else []
def tok(x): return x.get("file_token") or x.get("token") or ""
def sha_in_table(rid, x):
    with tempfile.TemporaryDirectory() as t:
        r = P.lark("+record-download-attachment", "--record-id", rid, "--file-token", tok(x), "--output", "./v.mp4", "--overwrite", cwd=t, timeout=900); f = Path(t) / "v.mp4"
        if r.returncode or not f.is_file(): raise Stop("表里的成片下载不下来：" + P.said(r))
        return D.sha_of(f)
def sync_video(rid, no):
    """让表里能点开看的那个，正好是现在这一版成片。新的传好、下载回来核对过，才拿掉旧的（旧版在素材盘上还有）。"""
    path, sha = P.final_of(P.get(rid, "成片文件"), no); src = P.local_path(path, P.cfg())
    if not src.is_file() or D.sha_of(src) != sha: raise Stop(f"素材盘上找不到这一版成片，或内容对不上：{src}")
    have = videos(rid); good = next((x for x in have if sha_in_table(rid, x) == sha), None)
    if not good:
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / src.name; shutil.copyfile(src, f)
            r = P.lark("+record-upload-attachment", "--record-id", rid, "--field-id", P.col(VIDEO), "--file", "./" + f.name, cwd=t, timeout=900)
            if r.returncode: raise Stop("成片没有传进表里：" + P.said(r))
        was = {tok(x) for x in have}
        for i in range(4):
            new = [x for x in videos(rid) if tok(x) not in was]
            if new: break
            time.sleep(1.5 * (i + 1))
        if len(new) != 1 or sha_in_table(rid, new[0]) != sha: raise Stop(f"传完再看，{no} 表里的成片对不上。到「{P.col(VIDEO)}」看一眼")
        good = new[0]
    for x in videos(rid):
        if tok(x) != tok(good):
            q = P.lark("+record-remove-attachment", "--record-id", rid, "--field-id", P.col(VIDEO), "--file-token", tok(x), "--yes")
            if q.returncode: raise Stop(f"新版传好了，旧版没拿掉，请在「{P.col(VIDEO)}」里手动删掉旧的那个：" + P.said(q))
def after_change(rid, no):
    """登记、换片以后调用。没传成不影响已经写好的登记，只是还不能点开看，也过不了审。"""
    if not video_on(): return
    try: sync_video(rid, no); print(f"成片也传进「{P.col(VIDEO)}」了，在飞书里点开就能看")
    except (Stop, OSError, subprocess.SubprocessError) as e: print(f"注意：片子已经登记好，但{e}\n补传：review.py upload {no} --write")
def cmd_upload(a):
    need()
    if not video_on(): raise Stop("没有打开「成片传进表里」（config.json 的 review.video，只支持飞书）")
    rows = D.rows_all(); todo = [(find(rows, no), no) for no in dict.fromkeys(a.numbers)]
    for r, no in todo: print(f"要传：{no}  {where(r, no)}")
    if not a.write: print("\n以上是预览，还没有传。用户说可以，再加 --write。"); return 0
    for r, no in todo: sync_video(r["record_id"], no); print(f"✓ {no} 传好了，下载回来核对过")
def cmd_list(a):
    need(); rows = [r for r in D.rows_all() if P.is_master(r) and flat(r.get("当前步骤")) == "待排期"]; g = {}
    for r in sorted(rows, key=lambda r: num(r.get("脚本编号"))): g.setdefault(status(r), []).append(r)
    for s, t in (("待审", "等负责人看"), ("要改", "照意见改，改好用 swap 换片"), ("没标", "登记过、还没审，也排不了期；用 mark 补标，或直接审"), ("通过", "过审了，等排期")):
        x = g.get(s, []); print(f"\n{s}：{len(x)} 条" + (f"（{t}）" if x else ""))
        for r in x[:a.limit]:
            no = num(r.get("脚本编号")); print(f"  {no}  {flat(r.get('产品')) or flat(r.get('脚本产品'))}  {(flat(r.get('内容主题')) or flat(r.get('标题')))[:36]}" + (f"\n      意见：{why(r)[len(FIX):].strip('：: ')}" if s == "要改" else "") + (f"\n      {where(r, no)}" if s in ("待审", "没标") else "") + (f"\n      提醒：{warn(r)}" if s in ("待审", "没标") and warn(r) else ""))
        if len(x) > a.limit: print(f"  …还有 {len(x) - a.limit} 条，加 --limit 看更多")
    if g.get("其他"): print(f"\n另有 {len(g['其他'])} 条「异常原因」写着别的事，不在审片里")
def cmd_show(a):
    need(); r = find(D.rows_all(), a.number); s = status(r); f = P.final_of(r, a.number)
    print(f"{a.number}  {flat(r.get('产品')) or flat(r.get('脚本产品'))}  {s}\n成片：{where(r, a.number)}\n校验码：{f[1][:16]}" + (f"\n飞书里点开看：「{P.col(VIDEO)}」" if video_on() and videos(r["record_id"]) else ""))
    if s == "要改": print(why(r))
    print("台词：" + flat(r.get("英语脚本")))
    if warn(r): print("提醒负责人：" + warn(r))
def cmd_pass(a):
    need(); rows = D.rows_all(); todo = []; who = name() if a.write else P.local().get("name") or "（你的名字）"
    for no in dict.fromkeys(a.numbers):
        r = find(rows, no)
        if status(r) == "通过": print(f"{no} 这一版已经审过了，不用再写"); continue
        if status(r) == "要改": raise Stop(f"{no} 标着要改，还没换新片。真的不用改了，先用 mark {no} 退回待审，再通过")
        if video_on():
            v = videos(r["record_id"])
            if not v: raise Stop(f"{no} 的成片还没传进表里，飞书里点不开。先 review.py upload {no} --write，请负责人看过再通过")
            if len(v) > 1 or sha_in_table(r["record_id"], v[0]) != P.final_of(r, no)[1]: raise Stop(f"{no} 飞书里点开的不是最新那一版，负责人看的可能是旧片。先 review.py upload {no} --write，请他再看一遍")
        line = f"{P.review_line(no, P.final_of(r, no)[1])}{P.now_bj():%Y-%m-%d}】{who}"
        todo.append((r, no, {"异常原因": f"{D.TRIAL}：{who}，等本人排期" if D.trial_on() else None, "备注": (flat(r.get("备注")) + "\n" + line).strip()}))
        print(f"{'通过' if a.write else '准备通过'}：{no}  {where(r, no)}" + (f"\n      提醒负责人：{warn(r)}" if warn(r) else ""))
    if not todo: return 0
    return write(a, todo, "通过了，可以排期" + ("。排之前先运行 daily.py release 编号" if D.trial_on() else ""))
def cmd_fix(a):
    need(); r = find(D.rows_all(), a.number); note = " ".join(a.note.split())
    if not note: raise Stop("写清楚改什么，例如 --note \"第 2 个镜头换成插墙\"")
    print(f"要改：{a.number}\n意见：{note}")
    return write(a, [(r, a.number, {"异常原因": f"{FIX}：{note}"})], "记下了要改，改好之前排不了期")
def cmd_mark(a):
    need(); rows = D.rows_all(); todo = []
    for no in dict.fromkeys(a.numbers):
        r = find(rows, no)
        if status(r) == "待审": print(f"{no} 已经是待审片"); continue
        if status(r) == "通过": raise Stop(f"{no} 这一版已经审过了。要重新改，用 fix 写意见")
        todo.append((r, no, {"异常原因": WAIT})); print(f"标成待审片：{no}")
    return write(a, todo, "待审片") if todo else 0
def cmd_swap(a):
    need(); rows = D.rows_all(); no = a.number; r = find(rows, no); c = P.cfg(); v = Path(a.video).expanduser(); old = P.final_of(r, no)
    if status(r) == "通过" and not a.force: raise Stop(f"{no} 这一版已经过审了。真要换，加 --force，换完要重新审")
    if not v.is_file() or v.suffix.lower() != ".mp4": raise Stop(f"找不到成片，或不是 .mp4：{v}")
    sha = D.sha_of(v)
    if any(sha in (flat(x.get("成片文件")) + flat(x.get("素材链接"))).lower() for x in rows): raise Stop("这个文件已经登记过，和旧版一模一样，或者用在别的编号上。拿改好的那一版来")
    a.video_type = a.video_type or {"纯实拍": "实拍", "AI+实拍": "AI开头"}.get(flat(r.get("视频类型")))   # 没说就沿用原来的
    script, man, kind = D.clip_of(a, v, sha); have = flat(r.get("英语脚本")).strip()
    if not script and a.same_script: script = have
    if not script: raise Stop("不知道这条成片念了什么。台词没改，加 --same-script；改过，加 --script 新台词.txt --rewrite 原因")
    changed = words(script) != words(have); k = P.product_kind(r, c)[0]
    if changed and not a.rewrite: raise Stop("新成片念的和表里的台词不一样。确实改了台词，加 --rewrite 原因，表里的台词会一起换")
    if changed and any(P.is_master(x) and x is not r and words(flat(x.get("英语脚本"))) == words(script) for x in rows): raise Stop("这份台词已经在别的编号用过，不能重复发")
    if changed and c.get("flow"):
        import flow as F
        b = F.banned(script, k)
        if b: raise Stop("；".join(b))
    n = len(re.findall(r"^SMB: ", flat(r.get("成片文件")), re.M)) + 1; rel = f"{D.dcfg()['finals_dir']}/{no[:6]}/{no}-F-v{n}.mp4"
    arch = flat(r.get("成片文件")).replace(f"【{no}-F】", f"【{no}-F 旧版｜已被 v{n} 替换】").replace(f"【{no}】", f"【{no} 旧版｜已被 v{n} 替换】").strip()
    p = {"异常原因": WAIT, "成片文件": f"{arch}\n【{no}-F】\nSMB: {c['share_prefix']}/{rel}\nSHA256: {sha}",
         "备注": (flat(r.get("备注")) + f"\n【ReelCrew 换片｜{no}-F v{n}｜{P.now_bj():%Y-%m-%d}】{P.local().get('name') or '本人'}。" + (f"改的是：{why(r)[len(FIX):].strip('：: ')}。" if status(r) == "要改" else "") + (f"台词也改了（{a.rewrite}），表里的配音文件还是旧版。" if changed else "")).strip()}
    if changed: p["英语脚本"] = script
    if kind: p["视频类型"] = [kind]
    print(f"换片：{no} 第 {n} 版\n旧版：{old[0]}（文件留着，不删）\n新版：{v}  →  {rel}\n台词：" + ("改成 " + script if changed else "没变") + ("\n上次的意见：" + why(r) if status(r) == "要改" else ""))
    for x in P.caption_problems(P.make_caption(script, k, c), k, c) if changed and k else []: print(f"注意，排期时会被拦下：{x}")
    if not a.write: print("\n以上是预览，还没有写。用户说可以，再加 --write。"); return 0
    name(); P.FT.require(P, list(p)); root = D.share_root()
    if not root.is_dir(): raise Stop(f"素材盘没连上（{root}）")
    D.copy_checked(v, root.joinpath(*rel.split("/")), sha); save(r, p, no); print(f"\n✓ {no} 换好了，回到待审片"); after_change(r["record_id"], no)

def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except AttributeError: pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); s = p.add_subparsers(dest="cmd", required=True)
    def add(n, fn, w=True):
        q = s.add_parser(n); q.set_defaults(fn=fn)
        if w: q.add_argument("--write", action="store_true")
        return q
    add("list", cmd_list, False).add_argument("--limit", type=int, default=10); add("show", cmd_show, False).add_argument("number")
    add("pass", cmd_pass).add_argument("numbers", nargs="+"); add("upload", cmd_upload).add_argument("numbers", nargs="+"); add("mark", cmd_mark).add_argument("numbers", nargs="+")
    q = add("fix", cmd_fix); q.add_argument("number"); q.add_argument("--note", required=True)
    q = add("swap", cmd_swap); q.add_argument("number"); q.add_argument("video"); q.add_argument("--rewrite"); q.add_argument("--force", action="store_true"); q.add_argument("--library"); q.add_argument("--video-type", choices=["实拍", "AI开头"])
    g = q.add_mutually_exclusive_group(); g.add_argument("--script"); g.add_argument("--same-script", action="store_true")
    a = p.parse_args(argv)
    try: return a.fn(a) or 0
    except (Stop, OSError, ValueError, subprocess.SubprocessError) as e: print(f"停：{e}", file=sys.stderr); return 2
if __name__ == "__main__": sys.exit(P.cli(main))
