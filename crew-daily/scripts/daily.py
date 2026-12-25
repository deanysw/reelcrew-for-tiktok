#!/usr/bin/env python3
"""每日工作：看今天该做什么 → 把 ReelCrew 成片登记进记录表（飞书、Notion 或本机） → 发布后加进广告并回填。
排期、提交、核对在 crew-publish 里，这里共用它的登录和配置。两个 Skill 要装在同一个文件夹下。只用 Python 标准库。

  daily.py today                                                    只读：待登记、待排期、待核对、待加广告、接下来几天的空位
  daily.py register <成片.mp4> --product 产品代号 [--number 编号] [--library 素材库] [--script 台词.txt] [--video-type 实拍|AI开头] [--title 标题] [--reference 爆款编号] [--write]
                                                                    不加 --write 只预览
  daily.py release <编号>                                            解除「试跑」标记，让它能进排期（只有配了 legacy_automation 才用得到）
  daily.py ads [--days 14]                                           只读：已公开、还没加进广告的视频，按计划分组
  daily.py ads-done <视频ID>... [--write]                             在后台加好之后，回填记录表
"""
import argparse, datetime as dt, hashlib, json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
PUB = Path(os.environ.get("CREW_PUBLISH_SKILL") or HERE.parent / "crew-publish") / "scripts"
if not (PUB / "publish.py").is_file():
    sys.exit(f"停：没找到 crew-publish（应该在 {PUB.parent}）。两个 Skill 要装在同一个文件夹下")
sys.path.insert(0, str(PUB))
import publish as P
Stop, flat, num = P.Stop, P.flat, P.num

TRIAL = "试跑"
MORE = ["标题", "广告绑定情况", "广告素材添加状态"]
def names(): return {k: v["name"] for k, v in P.cfg()["products"].items()}
STEPS_OK = ("待剪辑", "人工剪辑")          # 给已有的行交成片时，只接这两步
def dcfg(): return P.cfg()
def rows_all(): return P.load_rows(P.FIELDS + MORE)
def sha_of(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()
def tags(v): return [flat(x) for x in v] if isinstance(v, list) else ([flat(v)] if flat(v) else [])
def words(t): return re.sub(r"[^0-9a-z]+", " ", t.lower().replace("’", "'").replace("'", "")).split()


# ---------- 登记成片 ----------
def reference_text(rid):
    """爆款编号 → 写进「参考视频」的文字。同一条参考永远写得一样，排期靠它错开。"""
    if not rid: return ""
    if not re.fullmatch(r"R[0-9a-f]{8}", rid): raise Stop(f"爆款编号不对：{rid}。用 crew-research 的 ref.py list 看")
    c = P.load_json(P.HOME / "references" / rid / "card.json")
    if not c: raise Stop(f"这台电脑上没有爆款 {rid}。在收爆款的那台电脑上登记，或把 references 文件夹拷过来")
    return " ".join(x for x in (rid, c.get("link")) if x)
def share_root(): return Path(P.local().get("share_root") or P.cfg()["share_prefix"])
def archive_of(video, sha, library):
    """ReelCrew 出片时自动留的档案（按文件内容找）。在指定素材库、成片所在的上级文件夹、共享素材库里找。"""
    libs = [Path(library).expanduser()] if library else [*Path(video).resolve().parents, share_root() / dcfg()["library"]]
    for lib in libs:
        d = lib / ".clipmind" / "outputs" / sha[:12]
        m = P.load_json(d / "manifest.json")
        if m and m.get("sha256") == sha: return lib, m, P.load_json(d / "timeline.json", {}) or {}
    return None, None, None
def opens_with_ai(lib, tl):
    """第一个镜头是不是 AI 生成的。看不出返回 None。"""
    seg = next((s for s in sorted(tl.get("segments") or [], key=lambda s: s.get("t_in", 0)) if s.get("kind") == "shot"), None)
    if not seg: return None
    shot = ((P.load_json(lib / ".clipmind" / "index.json") or {}).get("shots") or {}).get(seg.get("shot"))
    return bool((shot.get("tags") or {}).get("ai_generated")) if shot else None
def next_number(rows, day):
    """当天日期 + 三位尾号，接在总表当天最大号后面。"""
    d8 = day.strftime("%Y%m%d"); used = [int(n[-3:]) for n in (num(r.get("脚本编号")) for r in rows) if re.fullmatch(d8 + r"\d{3}", n)]
    n = max(used, default=100) + 1
    if n > 999: raise Stop("今天的编号用完了")
    return f"{d8}{n}"
def find_masters(rows, no): return [r for r in rows if P.is_master(r) and num(r.get("脚本编号")) == no]
def trial_on(c=None, now=None):
    l = (c or P.cfg()).get("legacy_automation") or {}
    return bool(l) and (now or P.now_bj()).date().isoformat() <= l["until"]

def clip_of(a, v, sha):
    """一条成片念了什么、开头是实拍还是 AI。返回 (台词, 出片档案, 视频类型)；没有档案又没给台词，台词是空的。"""
    lib, man, tl = archive_of(v, sha, a.library)
    if man:
        if man.get("kind") != "final": raise Stop("这是试片或带字卡的样片，不是正式版。先用 ReelCrew 出正式版，再登记")
        lines = [flat(x.get("text")).strip() for x in tl.get("lines") or []]; w, h = (int(x) for x in str(man["size"]).split("x"))
        if h <= w: raise Stop(f"成片是 {man['size']}，不是竖屏")
        script = " ".join(x for x in lines if x)
    else: script = ""
    if a.script:
        t = " ".join(l.strip() for l in Path(a.script).expanduser().read_text(encoding="utf-8").splitlines() if l.strip() and not l.strip().startswith("#"))
        if script and words(t) != words(script): raise Stop("台词文件和这条成片里念的不一样")
        script = script or t
    if not script: return "", man, None
    if re.search(r"[\u4e00-\u9fff]", script): raise Stop("台词里有中文。这套流程只发英文")
    kind = {"实拍": "纯实拍", "AI开头": "AI+实拍"}.get(a.video_type)
    if not kind:
        ai = opens_with_ai(lib, tl) if man else None
        if ai is None: raise Stop("看不出开头是实拍还是 AI 画面。加 --video-type 实拍 或 --video-type AI开头")
        kind = "AI+实拍" if ai else "纯实拍"
    return script, man, kind
def prepare(a, rows, now=None):
    """检查一条成片，返回要写什么。任何一项不对就停，什么都不写。"""
    now = now or P.now_bj(); c = P.cfg(); v = Path(a.video).expanduser()
    if a.product not in c["products"]: raise Stop(f"没有产品 {a.product}，可选：{'、'.join(c['products'])}")
    if not v.is_file(): raise Stop(f"找不到成片 {v}")
    if v.suffix.lower() != ".mp4": raise Stop("成片要是 .mp4")
    sha = sha_of(v)
    old = [r for r in rows if sha in (flat(r.get("成片文件")) + flat(r.get("素材链接"))).lower()]
    if old:
        m = next((r for r in old if P.is_master(r)), None)
        return {"already": num(m.get("脚本编号")) if m else "（账号行）", "step": flat((m or old[0]).get("当前步骤"))}
    script, man, kind = clip_of(a, v, sha)
    if not script: raise Stop("这条成片没有 ReelCrew 档案，不知道它念了什么。加 --script 台词.txt；用 ReelCrew 出的片子加 --library <素材库文件夹>")
    day = now.date(); row = None
    if a.number:
        hit = find_masters(rows, a.number)
        if len(hit) != 1: raise Stop(f"总表里编号 {a.number} 的主记录有 {len(hit)} 行，应该正好 1 行")
        row = hit[0]; step = flat(row.get("当前步骤"))
        if step not in STEPS_OK: raise Stop(f"{a.number} 现在是「{step}」，只有「{'」「'.join(P.shown('当前步骤', s) for s in STEPS_OK)}」的行能交成片")
        if flat(row.get("异常原因")).strip() and not (c.get("flow") and re.fullmatch(TRIAL + "：.* 在做", flat(row.get("异常原因")).strip())): raise Stop(f"{a.number} 的「异常原因」有内容：{flat(row.get('异常原因'))[:80]}。先处理掉")
        if P.final_of(row, a.number): raise Stop(f"{a.number} 已经登记过另一版成片，不能直接盖掉")
        if P.product_kind(row, c)[0] != a.product: raise Stop(f"{a.number} 在{P.T()}里的产品是「{flat(row.get('产品')) or flat(row.get('脚本产品'))}」，和 --product {a.product} 对不上")
        have = flat(row.get("英语脚本")).strip()
        if have and words(have) != words(script): raise Stop(f"{a.number} {P.T()}里的英语脚本和成片念的不一样。标题会按表里的写，先把两边改一致")
        no = a.number
    elif c.get("flow"): raise Stop("这张记录表要从稿子开始填。先用 flow.py script 建好这一行，配音也交了，再带上 --number 登记")
    else: no = next_number(rows, day)
    for r in rows:
        if P.is_master(r) and r is not row and words(flat(r.get("英语脚本"))) == words(script):
            raise Stop(f"同一份台词已经在编号 {num(r.get('脚本编号'))} 用过，不能重复发")
    probs = P.caption_problems(P.make_caption(script, a.product, c), a.product, c)
    return {"number": no, "row": row, "sha": sha, "video": v, "script": script, "type": kind, "product": a.product, "caption": P.make_caption(script, a.product, c), "caption_problems": probs,
            "rel": f"{dcfg()['finals_dir']}/{no[:6]}/{no}-F.mp4", "title": a.title or f"{names()[a.product]}｜ReelCrew｜{v.stem}", "plan": (man or {}).get("plan_id") or "", "trial": trial_on(c, now), "reference": reference_text(a.reference)}
def payload_of(x, now):
    c = P.cfg(); no = x["number"]; r = x["row"] or {}
    entry = f"【{no}-F】\nSMB: {c['share_prefix']}/{x['rel']}\nSHA256: {x['sha']}\n"
    note = f"【ReelCrew 成片｜{no}-F｜{now:%Y-%m-%d}】{(P.local().get('name') or '本人')} 登记。" + (f"计划 {x['plan']}。" if x["plan"] else "") + f"SHA256：{x['sha']}"
    p = {"当前步骤": ["待排期"], "视频类型": [x["type"]], "成片文件": (flat(r.get("成片文件")) + "\n" + entry).strip(), "备注": (flat(r.get("备注")) + "\n" + note).strip()}
    if not flat(r.get("英语脚本")).strip(): p["英语脚本"] = x["script"]
    if x["reference"] and not flat(r.get("参考视频")).strip(): p["参考视频"] = x["reference"]
    if x["trial"]: p["异常原因"] = f"{TRIAL}：{(P.local().get('name') or '本人')}，等本人排期"   # 旧的自动排期也读这张表时，有这个标记它就不会拿走
    if P.review_on(): p["异常原因"] = P.REVIEW_WAIT   # 过审时再按要不要避开旧流程，换成标记或清空
    if not x["row"]: p.update({"脚本编号": no, "主记录": True, "脚本产品": [names()[x["product"]]], "标题": x["title"]})
    return p
def copy_checked(src, dst, sha):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        if sha_of(dst) == sha: return
        raise Stop(f"素材盘上已有同名但内容不同的文件 {dst}，没有覆盖")
    t = dst.with_name(dst.name + ".part"); shutil.copyfile(src, t)
    if sha_of(t) != sha: t.unlink(); raise Stop("复制到素材盘后内容对不上，网络可能断过，再试一次")
    os.replace(t, dst)
def read_back(rid, want):
    for i in range(4):
        b = P.get(rid, *want)
        bad = [k for k, v in want.items() if (bool(b.get(k)) != v if isinstance(v, bool) else flat(v).strip() not in flat(b.get(k)))]
        if not bad: return
        time.sleep(1.5 * (i + 1))
    raise Stop(f"写完再读，这些字段对不上：{'、'.join(bad)}（行 {rid}）。到{P.T()}看一眼，不要重复登记")
def cmd_register(a):
    x = prepare(a, rows_all())
    if "already" in x: print(f"这条成片已经登记过：编号 {x['already']}，现在是「{x['step']}」。没有重复写。"); return 0
    print(f"编号：{x['number']}（{'总表已有的行' if x['row'] else '新建一行'}）\n产品：{names()[x['product']]}\n类型：{x['type']}（{'你指定的' if a.video_type else '按镜头标签判断'}，不对就告诉我）\n台词：{x['script']}\n发布文案会是：{x['caption']}\n成片存到：{Path(P.local().get('share_root') or P.cfg()['share_prefix']) / x['rel']}\n记录表步骤：{P.shown('当前步骤', '待排期')}")
    for p in x["caption_problems"]: print(f"注意，排期时会被拦下：{p}")
    if {"纯实拍": "real", "AI+实拍": "hybrid"}[x["type"]] not in P.cfg()["video_types_on_takeflow"]: print("注意：开头是 AI 画面，排期时会跳过。" + (P.cfg().get("other_channel_note") or ""))
    if x["reference"]: print(f"参考视频：{flat((x['row'] or {}).get('参考视频')).strip() or x['reference']}")
    if P.review_on(): print("登记后是「待审片」，负责人说通过才能排期")
    elif x["trial"]: print(f"试跑期：会带上「{TRIAL}」标记，旧的自动排期不会拿走。排期前先运行 release {x['number']}")
    if not a.write: print("\n以上是预览，还没有写。确认后加 --write。"); return 0
    if not P.local().get("name") and P.table_kind() != "local": raise Stop("先运行 crew-publish 的 publish.py config --name 你的名字（记在表里，方便别人知道是谁登记的）")
    p = payload_of(x, P.now_bj()); P.FT.require(P, list(p))
    if "参考视频" in p and P.FT.read_fields(P)[P.col("参考视频")]["type"] != "text":
        p["备注"] += f"\n参考：{p.pop('参考视频')}"; print("注意：表里的「参考视频」不是文本列，参考写进了备注，排期不会自动错开")
    root = share_root()
    if not root.is_dir(): raise Stop(f"素材盘没连上（{root}）")
    copy_checked(x["video"], root.joinpath(*x["rel"].split("/")), x["sha"])
    rid = (x["row"] or {}).get("record_id")
    if rid:
        now_step = flat(P.get(rid, "当前步骤").get("当前步骤"))
        if now_step not in STEPS_OK: raise Stop(f"刚刚有人把 {x['number']} 改成了「{now_step}」，没有写")
        P.put(rid, p)
    else: rid = P.put(None, p)
    read_back(rid, p)
    if not x["row"] and len(find_masters(P.load_rows(["脚本编号", "主记录"]), x["number"])) > 1:
        P.put_check(rid, {"异常原因": f"编号 {x['number']} 和别人同时占用，要改号"})
        raise Stop(f"编号 {x['number']} 刚好被别人同时占用。这一行已标在「异常原因」里，不会被排期。请在{P.T()}把编号、「成片文件」里的编号改成新号，或找负责人")
    P.first_state(number=x['number'])
    print(f"\n✓ 登记好了：{x['number']}，{P.T()}行 {rid}")
    if P.review_on(): import review; review.after_change(rid, x["number"])
    return 0
def cmd_release(a):
    hit = [r for r in find_masters(rows_all(), a.number) if flat(r.get("异常原因")).startswith(TRIAL)]
    if len(hit) != 1: raise Stop(f"没找到带「{TRIAL}」标记的 {a.number}")
    if flat(hit[0].get("当前步骤")) != "待排期": raise Stop(f"{a.number} 还没剪好登记，现在是「{P.shown('当前步骤', flat(hit[0].get('当前步骤')))}」。登记以后再 release")
    w = P.legacy_block(P.cfg(), P.now_bj())
    if w: raise Stop(w)
    P.put_check(hit[0]["record_id"], {"异常原因": None}); print(f"✓ {a.number} 可以排期了。接着用 crew-publish 排 --only {a.number} 并提交，要赶在旧的自动流程下次排期之前做完，不然它会把这条排走。")


# ---------- 加进广告 ----------
def ad_todo(rows, days, now=None):
    """已公开、TakeFlow 账号、广告字段还没填的账号行，按计划分组。返回 ({代号: [行]}, 要人看的行)：认不出产品，或飞书记着已在别的计划。"""
    now = now or P.now_bj(); c = P.cfg(); hs = {s["handle"].lower() for s in c["seats"].values()}; plans = (dcfg().get("ads") or {}).get("plans") or {}; out, odd = {}, []
    for r in rows:
        if P.is_master(r) or flat(r.get("发布情况")) != "已发布": continue
        m = P.TT.search(flat(r.get("发布连接")))
        if not m or m.group(1).lower() not in hs: continue
        t = P.id_time(m.group(2))
        if not t or t < now - dt.timedelta(days=days): continue
        x = {"rid": r["record_id"], "vid": m.group(2), "handle": m.group(1), "t": t, "bound": tags(r.get("广告绑定情况")), "added": tags(r.get("广告素材添加状态"))}
        tag = next((k for k, v in c["products"].items() if v.get("ad_tag") and v["ad_tag"].lower() in flat(r.get("视频标题")).lower()), None)
        k = tag or P.product_kind(r, c)[0]; k = (c["products"].get(k) or {}).get("ad_plan")
        if k not in plans: x["why"] = "认不出产品，或这个产品没配广告计划"; odd.append(x); continue
        if plans[k]["bound"] in x["bound"] and plans[k]["added"] in x["added"]: continue
        other = [y for y in x["bound"] + x["added"] if y not in (plans[k]["bound"], plans[k]["added"])]
        if other: x["why"] = "表里记着已在别的计划：" + "、".join(other); odd.append(x); continue
        x["plan"] = k; out.setdefault(k, []).append(x)
    for v in out.values(): v.sort(key=lambda x: x["t"])
    return out, odd
def cmd_ads(a):
    d = dcfg().get("ads")
    if not d: print("没有配置广告计划（config.json 的 ads），跳过。"); return 0
    todo, odd = ad_todo(rows_all(), a.days)
    if not todo and not odd: print("没有要加进广告的视频。"); return 0
    for k, v in todo.items():
        p = d["plans"][k]
        print(f"\n【{p.get('label') or k}】{len(v)} 条\n  商品 ID：{p['product_id']}\n  加到：这个商品当前开着的计划。上次记录是「{p['name']}」，先看它还开着没有，关了就按 ads.md 换\n  打开：{d['edit_url'].format(p['campaign_id'])}\n  视频 ID（整段复制，一行一个）：")
        for x in v: print(x["vid"])
    for x in odd: print(f"\n先别加：@{x['handle']} 视频 {x['vid']}，{x['why']}（{P.T()}行 {x['rid']}）")
    if todo: print(f"\n在后台点完 Confirm、确认加好以后，再运行 ads-done <视频ID…> --write 回填{P.T()}。"); return 0
def cmd_ads_done(a):
    ids = set(re.findall(r"\d{15,}", " ".join(a.ids))); todo, _ = ad_todo(rows_all(), a.days); plans = dcfg()["ads"]["plans"]
    hit = [x for v in todo.values() for x in v if x["vid"] in ids]; miss = ids - {x["vid"] for x in hit}
    for x in hit: print(f"  @{x['handle']}  {x['vid']}  → 填「{plans[x['plan']]['bound']}」")
    for v in sorted(miss): print(f"  ？ {v} 不在待加清单里（可能已经回填过，或还没写成「已发布」）")
    if not a.write: print(f"\n还没写回{P.T()}。确认后台已经加好，再加 --write。"); return 0
    if hit: P.FT.require(P, ["广告绑定情况", "广告素材添加状态"])
    bad = 0
    for x in hit:
        p = plans[x["plan"]]; want = {"广告绑定情况": sorted({*x["bound"], p["bound"]}), "广告素材添加状态": sorted({*x["added"], p["added"]})}
        P.put(x["rid"], want); b = P.get(x["rid"], *want)
        if all(set(want[k]) <= set(tags(b.get(k))) for k in want): print(f"  ✓ {x['vid']}")
        else: bad += 1; print(f"  ✗ {x['vid']} 写完再读对不上，到{P.T()}看行 {x['rid']}")
    print(f"回填 {len(hit) - bad} 条，没成功 {bad} 条。"); return 1 if bad else 0


# ---------- 今天做什么 ----------
def group_of(products, c):
    """能发同一批产品的账号算一组，用产品名称呼。"""
    return "/".join(c["products"][k]["name"] for k in products)
def free_slots(rows, c, now, days):
    occ, day, _, bad = P.occupancy(rows, c); out = {}; first = P.bj_to_la(now).date()
    for s, sc in c["seats"].items():
        if s in bad: continue
        g = group_of(sc["products"], c)
        for i in range(days):
            d = first + dt.timedelta(days=i); n = 0
            for hm in c["slots_la"]:
                t = P.la_to_bj(d, hm)
                if t >= now + dt.timedelta(minutes=c["lead_minutes"]) and (s, f"{t:%Y-%m-%d %H:%M}") not in occ: n += 1
            out[g] = out.get(g, 0) + max(0, min(n, c["per_seat_per_day"] - day.get((s, d.isoformat()), 0)))
    return out, bad
def cmd_today(a):
    c = P.cfg(); now = P.now_bj(); rows = rows_all(); due = P.due_rows(rows, c, now, 30); todo, odd = ad_todo(rows, 14)
    items, skip = P.build_plan(rows, c, file_check=False, limit=999); free, bad = free_slots(rows, c, now, 3)
    trial = [num(r.get("脚本编号")) for r in rows if P.is_master(r) and flat(r.get("异常原因")).startswith(TRIAL) and flat(r.get("当前步骤")) == "待排期"]
    groups = {k: g for g, ks in {group_of(sc["products"], c): sc["products"] for sc in c["seats"].values()}.items() for k in ks}
    ready = {g: sum(groups.get(x["product"]) == g for x in items) for g in dict.fromkeys(groups.values())}
    print(f"北京时间 {now:%m-%d %H:%M}\n\n1. 到点还没核对：{len(due)} 条" + ("  → 用 crew-publish 核对昨天的发布" if due else ""))
    if not P.cfg().get("ads"): print("2. 加广告：没配置，跳过")
    else: print(f"2. 已公开、还没加广告：{sum(map(len, todo.values()))} 条" + ("  → ads" if todo else "") + (f"（另有 {len(odd)} 条要人看，见 ads）" if odd else ""))
    if c.get("flow"): print("   成片以前的稿（待写、待配音、待剪辑）：运行 flow.py list 看")
    print(f"3. 剪好、可以排期：{'，'.join(f'{g} {n} 条' for g, n in ready.items())}" + ("  → 用 crew-publish 排今天的发布" if items else ""))
    if P.review_on():
        w = [r for r in rows if P.is_master(r) and flat(r.get("当前步骤")) == "待排期"]; print(f"   等负责人审片：{sum(flat(r.get('异常原因')).startswith(P.REVIEW_WAIT) for r in w)} 条；要改：{sum(flat(r.get('异常原因')).startswith(P.REVIEW_FIX) for r in w)} 条  → review.py list")
    print(f"4. 接下来 3 天的空位：{'，'.join(f'{g} {free.get(g, 0)} 个' for g in ready)}")
    need = {g: max(0, free.get(g, 0) - ready[g]) for g in ready}
    print("   想排满还要剪：" + "，".join(f"{g} {n} 条" for g, n in need.items() if n) if any(need.values()) else "   3 天内的成片够了")
    home = {x['feishu_account']: x['handle'] for x in P.cfg()['seats'].values()}
    mine = sorted((P.planned(r), flat(r.get("发布账号")), flat(r.get("视频标题"))) for r in rows if not P.is_master(r) and flat(r.get("发布情况")) in P.WAITING
                  and P.BY_HAND in flat(r.get("发布核验说明")) and P.planned(r) and P.planned(r) > now)
    if mine: print(f"   排好了、等你到点自己发：{len(mine)} 条。最近一条：北京 {mine[0][0]:%m-%d %H:%M}  @{home.get(mine[0][1], mine[0][1]).lstrip('@')}  {mine[0][2][:40]}")
    if trial: print(f"5. 试跑中、等你排期：{'、'.join(trial)}")
    why = {}
    for x in skip: why.setdefault(re.sub(r"[：:].*", "", x["why"]), []).append(x["number"])
    if why: print("\n剪好但排不了的（看原因）：")
    for w, n in sorted(why.items(), key=lambda kv: -len(kv[1])): print(f"  {len(n)} 条  {w}  （{'、'.join(n[:4])}{'…' if len(n) > 4 else ''}）")
    for s, w in bad.items(): print(f"  {s} 号坐席先不排：{w}")
    return 0

def main(argv=None):
    for s in (sys.stdout, sys.stderr):
        try: s.reconfigure(encoding="utf-8")
        except AttributeError: pass
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); s = p.add_subparsers(dest="cmd", required=True)
    s.add_parser("today").set_defaults(fn=cmd_today)
    q = s.add_parser("register"); q.set_defaults(fn=cmd_register); q.add_argument("video"); q.add_argument("--product", required=True, help="产品代号，见 config.json 的 products")
    for x in ("--number", "--library", "--script", "--title", "--reference"): q.add_argument(x)
    q.add_argument("--video-type", choices=["实拍", "AI开头"]); q.add_argument("--write", action="store_true")
    q = s.add_parser("release"); q.set_defaults(fn=cmd_release); q.add_argument("number")
    q = s.add_parser("ads"); q.set_defaults(fn=cmd_ads); q.add_argument("--days", type=int, default=14)
    q = s.add_parser("ads-done"); q.set_defaults(fn=cmd_ads_done); q.add_argument("ids", nargs="+"); q.add_argument("--days", type=int, default=14); q.add_argument("--write", action="store_true")
    a = p.parse_args(argv)
    try: return a.fn(a) or 0
    except (Stop, OSError, subprocess.SubprocessError) as e: print(f"停：{e}", file=sys.stderr); return 2
if __name__ == "__main__": sys.exit(P.cli(main))
