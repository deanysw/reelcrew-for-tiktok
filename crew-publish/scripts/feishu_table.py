"""记录表（飞书、Notion 或本机）的检查和配置。先只读检查；满足就什么都不动，不满足才列出要新增的列和要对应的叫法。

只新增列、只写本机的 config.json。绝不改名、删除、改类型，也不动已有列的选项和数据。
"""
import json, re, shutil

# 本工具的列名 → (类型, 常见的别的叫法)
SPEC = {
    "脚本编号": ("text", ["编号", "视频编号", "脚本ID", "视频ID"]),
    "主记录": ("checkbox", ["脚本主记录", "是否主记录"]),
    "当前步骤": ("select", ["状态", "进度", "阶段", "当前状态", "当前进度", "步骤"]),
    "脚本产品": ("select", []),
    "产品": ("select", ["产品名称", "商品", "商品名称"]),
    "商品链接": ("select", []),
    "视频类型": ("select", ["类型", "素材类型"]),
    "标题": ("text", ["脚本标题", "视频名称"]),
    "内容主题": ("text", ["主题", "选题"]),
    "英语脚本": ("text", ["英文脚本", "英文台词", "英文口播", "脚本", "台词", "口播稿"]),
    "参考视频": ("text", ["参考链接", "对标视频", "对标链接"]),
    "成片文件": ("text", ["成片", "成片路径", "成片链接"]),
    "异常原因": ("text", ["暂停原因", "问题", "卡点"]),
    "备注": ("text", ["说明"]),
    "关联脚本": ("link", ["关联主记录"]),
    "发布账号": ("select", ["账号", "TikTok账号", "发布渠道"]),
    "发布情况": ("select", ["发布状态"]),
    "发布日期": ("datetime", ["发布时间", "计划发布时间", "定时时间"]),
    "发布时间说明": ("text", []),
    "发布连接": ("text", ["发布链接", "视频链接", "TikTok链接"]),
    "视频标题": ("text", ["发布标题", "发布文案"]),
    "素材链接": ("text", []),
    "发布核验说明": ("text", []),
    "广告绑定情况": ("multi", []),
    "广告素材添加状态": ("multi", []),
}
READ_ONLY = {"商品链接", "参考视频", "内容主题"}   # 只读不写，什么类型都能用
TYPE_ZH = {"text": "文本", "checkbox": "复选框", "select": "单选", "multi": "多选", "link": "关联本表", "datetime": "日期"}
OPTION_ALIAS = {
    "当前步骤": {"待剪辑": ["未剪辑", "待制作"], "人工剪辑": [], "待排期": ["待发布", "等待发布", "待定时"], "已排期": ["已定时", "定时"], "已发布": ["已公开", "发布完成"]},
    "发布情况": {"已定时": ["已排期", "定时"], "已发布": ["已公开"], "不发布": ["作废", "取消", "不发"]},
    "视频类型": {"纯实拍": ["实拍"], "AI+实拍": ["实拍+AI", "混剪"], "纯AI": ["AI"]},
}


def plain(s): return re.sub(r"[\s（）()【】\[\]_\-—/｜|:：]", "", str(s or "")).lower()
def options_needed(c):
    """每个单选、多选列要用到的选项。"""
    names = [p["name"] for p in c["products"].values()]; plans = ((c.get("ads") or {}).get("plans") or {}).values()
    links = [x for r in c.get("product_rules") or [] for k in ("link", "link_not") for x in r.get(k) or [] if x]
    out = {k: list(v) for k, v in OPTION_ALIAS.items()}
    out.update({"脚本产品": names, "产品": names, "发布账号": [s["feishu_account"] for s in c["seats"].values()], "商品链接": links,
                "广告绑定情况": [p["bound"] for p in plans], "广告素材添加状态": [p["added"] for p in plans]})
    return {k: list(dict.fromkeys(v)) for k, v in out.items()}


def read_fields(P):
    b = P.backend()
    if b: return b.fields()
    f = []
    for _ in range(20):
        d = P.lark_json("+field-list", "--offset", str(len(f)), "--limit", "100")
        batch = d.get("fields") or d.get("items") or []
        f += batch
        if not batch or (not d.get("has_more") and len(f) >= int(d.get("total") or 0)): break
    else: raise P.Stop("字段列表超出检查上限")
    out = {}
    for x in f:
        n = x.get("name") or x.get("field_name")
        if not n or not isinstance(x.get("type"), str): raise P.Stop("飞书返回的列信息看不懂，没有往下做")
        out[n] = x
    if not out: raise P.Stop("没有读到任何列，检查表格编号和权限")
    return out


def type_ok(name, x, table_id):
    kind = SPEC[name][0]; t = x["type"]
    if name in READ_ONLY: return True
    if kind == "link":
        to = str(x.get("link_table") or x.get("link_table_id") or "")
        return t == "link" and not (to.startswith("tbl") and table_id.startswith("tbl") and to != table_id)
    if kind == "multi": return t == "select" and x.get("multiple") is not False
    return t == kind


def inspect(P, c, fields, maps=None, option_maps=None, skip=()):
    """只比较，不写。返回 ok、create（要新建的列）、map（新对上的列）、wrong（类型不对）、options、option_map、ask。"""
    maps = dict(maps or {}); have = dict(c["fields"]); tid = P.table_id(); need = options_needed(c)
    r = {"create": {}, "map": {}, "wrong": [], "missing_options": {}, "option_map": {}, "ask": {}, "final": {}}
    bad = [k for k in maps if k not in SPEC]
    if bad: raise P.Stop(f"没有这一列：{'、'.join(bad)}。可用的见 docs/table.md")
    taken = {maps.get(k) or have.get(k, k) for k in SPEC if (maps.get(k) or have.get(k, k)) in fields}
    for k in SPEC:
        real = maps.get(k) or have.get(k, k)
        if real not in fields and k not in maps:
            near = [n for n in fields if n not in taken and plain(n) in [plain(a) for a in [k, real] + SPEC[k][1]]]
            if k == "标题": near = near or [n for n in fields if n not in taken and fields[n].get("title")]   # Notion 每张表必有的标题列
            good = [n for n in near if type_ok(k, fields[n], tid)]
            if len(good) == 1 and len(near) == 1: real = good[0]; taken.add(real)
            else:   # 名字只是有点像的不自动对，列出来问
                near = near or [n for n in fields if n not in taken and type_ok(k, fields[n], tid) and any(plain(w) in plain(n) for w in [k] + SPEC[k][1])]
                if near: r["ask"][k] = near; continue
        r["final"][k] = real
        if real != have.get(k, k): r["map"][k] = real
        if real not in fields: r["create"][k] = real
        elif not type_ok(k, fields[real], tid): r["wrong"].append((k, real, fields[real]["type"]))
    seen = {}
    for k, v in r["final"].items():
        if v in seen: raise P.Stop(f"「{k}」和「{seen[v]}」不能对应同一列「{v}」")
        seen[v] = k
    for k, want in need.items():
        real = r["final"].get(k)
        if real not in fields or fields[real]["type"] != "select" or k in READ_ONLY or k in skip: continue
        x = fields[real]
        if not isinstance(x.get("options"), list):
            d = P.lark_json("+field-get", "--field-id", real); x = d.get("field") or d
        if not isinstance(x.get("options"), list): raise P.Stop(f"读不到「{real}」的选项，没有往下做")
        opts = [o.get("name") for o in x["options"]]; used = set()
        for o in want:
            given = (option_maps or {}).get(k, {}).get(o); now = given or c["options"].get(k, {}).get(o, o)
            if now not in opts and not given:
                near = [n for n in opts if n not in want and n not in used and plain(n) in [plain(a) for a in [o] + OPTION_ALIAS.get(k, {}).get(o, [])]]
                if len(near) == 1: now = near[0]
            if now in opts:
                used.add(now)
                if now != c["options"].get(k, {}).get(o, o): r["option_map"].setdefault(k, {})[o] = now
            else: r["missing_options"].setdefault(k, []).append(now)
    r["blank"] = len(r["create"]) == len(SPEC)
    r["ok"] = not any(r[k] for k in ("create", "map", "wrong", "missing_options", "option_map", "ask"))
    return r


def definition(P, c, k, name):
    kind = SPEC[k][0]; d = {"name": name, "type": "select" if kind == "multi" else kind}
    if d["type"] == "select":
        m = c["options"].get(k, {}); d.update(multiple=kind == "multi", options=[{"name": m.get(o, o)} for o in (options_needed(c)[k] or ["不适用"]) + ([P.BY_HAND_WAIT] if k == "发布情况" else [])])   # 老表没有「待手动发布」也能用，所以不算缺
    if kind == "link": d["link_table"] = P.table_id()
    if kind == "datetime": d["style"] = {"format": "yyyy-MM-dd HH:mm"}
    return d


def show(P, r, fields):
    if P.table_kind() == "local": print("✓ 用本机记录表，列都是现成的，不用配置。"); return
    if r["ok"]: print(f"✓ 表格满足要求：{len(SPEC)} 列的类型和选项都对得上，什么都不用改。"); return
    if r["blank"]: print("这张表里还没有本工具要的列，按空白表处理。")
    if r["create"]: print(f"要新建 {len(r['create'])} 列：" + "、".join(f"{v}（{TYPE_ZH[SPEC[k][0]]}）" for k, v in r["create"].items()))
    for k, v in r["map"].items():
        if v in fields: print(f"叫法对应：你的「{v}」当作「{k}」")
    for k, m in r["option_map"].items(): print(f"选项对应（{r['final'][k]}）：" + "、".join(f"你的「{v}」当作「{o}」" for o, v in m.items()))
    for k, n in r["ask"].items(): print(f"要问用户：「{k}」对应哪一列？像的有：{'、'.join(n)}。定了加 --map {k}=列名；都不是就写 --map {k}={k}，新建一列")
    for k, v, t in r["wrong"]: print(f"类型不对：「{v}」现在是 {t}，要用{TYPE_ZH[SPEC[k][0]]}。不改你的列；加 --map {k}=另一个列名，没有这个列会新建")
    for k, o in r["missing_options"].items(): print(f"缺选项：请在表里「{r['final'][k]}」里手动加上：{'、'.join(o)}。意思一样只是叫法不同，加 --map-option {k}:本工具的叫法=你的叫法")


def save_config(P, r):
    f = P.profile_dir() / "config.json"; c = json.loads(f.read_text(encoding="utf-8"))
    new = {"fields": {**(c.get("fields") or {}), **r["map"]}, "options": {**(c.get("options") or {})}}
    new["fields"] = {k: v for k, v in new["fields"].items() if k != v}
    for k, m in r["option_map"].items(): new["options"][k] = {**new["options"].get(k, {}), **m}
    write_config(P, new)


def write_config(P, new):
    """只替换 config.json 里给出的几段，其余原样保留，先留一份备份。"""
    f = P.profile_dir() / "config.json"; s = f.read_text(encoding="utf-8"); c = json.loads(s)
    for key, val in new.items():
        text = json.dumps(val, ensure_ascii=False); m = re.search(rf'^\s*"{key}"\s*:\s*', s, re.M)
        if m: s = s[:m.end()] + text + s[json.JSONDecoder().raw_decode(s, m.end())[1]:]
        else: i = s.index("{") + 1; s = f'{s[:i]}\n  "{key}": {text},{s[i:]}'
    if json.loads(s) != {**c, **new}: raise P.Stop("config.json 的写法认不出，没有改。请手动填：" + json.dumps(new, ensure_ascii=False))
    shutil.copyfile(f, f.with_name("config.json.bak")); f.write_text(s, encoding="utf-8")


def ready(P, c):
    """表格编号没填就没法看。账号和产品还是示例时可以先看，但不能建列，不然示例会写进表里。返回这时先不看选项的列。"""
    if P.table_kind() == "feishu" and any(str(x).startswith("填") or not x for x in (c["feishu"]["base_token"], c["feishu"]["table_id"])):
        raise P.Stop("还不知道用哪张表。把飞书多维表格的网址发给 AI，让它把 /base/ 后面和 table= 后面的两串填进 config.json")
    v = [s["feishu_account"] for s in c["seats"].values()] + [p["name"] for p in c["products"].values()]
    return ("脚本产品", "产品", "发布账号", "商品链接", "广告绑定情况", "广告素材添加状态") if any(str(x).startswith("示例") or not x for x in v) else ()


def pairs(P, items, sep_key=False):
    out = {}
    for x in items or []:
        k, eq, v = x.partition("="); a, colon, b = k.partition(":")
        if not eq or not v.strip() or (sep_key and (not colon or a not in OPTION_ALIAS and a not in SPEC)): raise P.Stop(f"看不懂「{x}」")
        if sep_key: out.setdefault(a.strip(), {})[b.strip()] = v.strip()
        else: out[k.strip()] = v.strip()
    return out


def run(P, write=False, maps=None, option_maps=None):
    c = P.cfg(); skip = ready(P, c); maps, option_maps = pairs(P, maps), pairs(P, option_maps, True)
    fields = read_fields(P); r = inspect(P, c, fields, maps, option_maps, skip); show(P, r, fields)
    if skip and P.table_kind() != "local": print("账号和产品还是示例，先只看列，没看这几列的选项。填好后再检查一次")
    if r["ok"]: return 0
    if not write:
        print("\n以上只是检查，什么都没改。" + ("用户同意后加 --write，会新建列、把对应关系写进 config.json。" if r["create"] or r["map"] or r["option_map"] else "")); return 1
    if r["ask"] or r["wrong"]: raise P.Stop("还有拿不准的列，先按上面的提示定下来，再加 --write。这次什么都没改")
    if skip: raise P.Stop("config.json 里的账号或产品还没填，还是示例。先填好再建列，不然示例会写进表里")
    if r["create"]:
        defs = [definition(P, c, k, v) for k, v in r["create"].items()]; b = P.backend()
        try: b.create(defs) if b else P.lark_json("+field-create", "--json", json.dumps(defs, ensure_ascii=False))
        except P.Stop: pass   # 可能只建成一部分，以重新读到的为准
        now = read_fields(P); left = [v for v in r["create"].values() if v not in now]
        if left and b: raise P.Stop(f"还有 {len(left)} 列没建成：{'、'.join(left)}。到连接的 Configuration 里确认「更新内容」是开着的，再重跑，只会补没建成的列")
        if left:
            raise P.Stop(f"还有 {len(left)} 列没建成：{'、'.join(left)}。多半是没有建列的权限：确认你对这张表是「可管理」或「可编辑」，再在自己终端运行\n"
                         f"  lark-cli --profile {P.lark_profile()} auth login --scope \"base:field:create\"\n然后重跑这条命令，只会补没建成的列")
        print(f"✓ 新建了 {len(r['create'])} 列")
    if r["map"] or r["option_map"]: save_config(P, r); print("✓ 对应关系已写进 config.json（原来的留了一份 config.json.bak）")
    c = P.cfg(); fields = read_fields(P); r = inspect(P, c, fields); print("\n再检查一遍："); show(P, r, fields)
    return 0 if r["ok"] else 1


def require(P, columns):
    """写记录表之前调用：要写的列有一项不满足，就在写之前停下。"""
    r = inspect(P, P.cfg(), read_fields(P)); bad = []
    for k in columns:
        if k in r["create"] or k in r["ask"] or k in r["map"]: bad.append(f"缺「{P.col(k)}」列")
        bad += [f"「{v}」列的类型不对" for a, v, _ in r["wrong"] if a == k]
        if k in r["missing_options"] or k in r["option_map"]:
            bad.append(f"「{P.col(k)}」列缺选项 " + "、".join(r["missing_options"].get(k, []) + list(r["option_map"].get(k, {}))))
    if bad: raise P.Stop(f"{P.T()}还不满足，什么都没写：" + "；".join(bad) + "。先运行 publish.py table 检查")
