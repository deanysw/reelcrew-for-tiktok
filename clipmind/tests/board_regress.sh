#!/usr/bin/env bash
# The local board: read-only, this computer only, and it says what to do when there is nothing to show.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
export PATH="${XDG_DATA_HOME:-$HOME/.local/share}/clipmind/bin:$PATH" XDG_CONFIG_HOME="$T/conf"
python3 - "$here/skills/clipmind/scripts" "$T" <<'PY'
import hashlib, json, os, signal, subprocess, sys, threading, urllib.error, urllib.request
from pathlib import Path
S, T = Path(sys.argv[1]), Path(sys.argv[2]); sys.path.insert(0, str(S))
import clipmind_board as B
C = [sys.executable, "-B", str(S / "clipmind.py")]

def cli(*a, ok=True):
    r = subprocess.run([*C, *map(str, a)], capture_output=True, text=True, timeout=60)
    assert (r.returncode == 0) == ok, r.stdout + r.stderr
    return json.loads(r.stdout)
def get(url, **h):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=30) as r: return r.status, r.read(), r.headers
    except urllib.error.HTTPError as e: return e.code, b"", e.headers
def snapshot(d): return {str(p.relative_to(d)): (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(d.rglob("*")) if p.is_file()}
def up(*a, **k):
    c = B.Catalog(*a, **k); h, u = B.make_server(c); threading.Thread(target=h.serve_forever, daemon=True).start(); return c, h, u

lib = T / "lib"; lib.mkdir()
subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=360x640:d=3", "-f", "lavfi", "-i", "smptebars=s=360x640:d=6", "-filter_complex", "[0][1]concat=n=2:v=1", "-r", "15", str(lib / "a.mp4")], check=True)
cli("init", lib); empty = json.loads(B.Catalog(lib).body); assert empty["note"].startswith("还没有镜头"), empty
cli("--library", lib, "split", "--all-new")
ids = [i["id"] for i in cli("--library", lib, "pending")["items"]]; assert len(ids) >= 2, ids
tag = {"shot_title": "<img src=x onerror=alert(1)>", "description": "桌面 折叠", "product": "示例产品", "scene": "书桌", "action": "折叠", "shot_type": "特写", "selling_points": ["便携"], "script_usage": ["demo"], "hook_score": 7, "risk_status": "可直接使用"}
(T / "t.json").write_text(json.dumps([{**tag, "id": ids[0]}], ensure_ascii=False)); cli("--library", lib, "tag", "--file", T / "t.json", "--partial")
for v in ("one", "one", "two"): cli("--library", lib, "use", ids[0], "--video", v)

r = subprocess.run([sys.executable, "-I", "-B", str(S / "clipmind.py"), "--library", str(lib), "board", "--no-open"], capture_output=True, text=True, timeout=60)
assert r.returncode == 0, r.stdout + r.stderr  # some AI apps always run python in isolated mode
os.kill(json.loads(r.stdout)["pid"], signal.SIGTERM)

before = snapshot(lib); c, h, u = up(lib); code, raw, head = get(u); assert code == 200 and b"ClipMind" in raw and "default-src 'self'" in head["Content-Security-Policy"]
rows = json.loads(get(u + "index")[1])["rows"]; r = next(x for x in rows if x["id"] == ids[0]); i = rows.index(r)
assert (r["used"], r["product"], r["usage"], r["frames"]) == (2, "示例产品", ["demo"], 3), r
assert Path(r["file"]) == (lib / "a.mp4").resolve() and r["end"] > r["start"]; assert {x["risk"] for x in rows} == {"可直接使用", "待打标"}; assert 6 in {x["frames"] for x in rows}, rows
assert get(f"{u}{i}-0.jpg")[1][:2] == b"\xff\xd8" and get(f"{u}{i}.jpg")[1][:2] == b"\xff\xd8" and b"ftyp" in get(f"{u}{i}.mp4")[1][:16]
for bad in ("99.jpg", "0-5.jpg", "0-0.mp4", "../a.mp4", "%2e%2e/a.mp4", "a.mp4", ".clipmind/index.json", "-1.jpg"): assert get(u + bad)[0] == 404, bad
base = u.rsplit("/", 2)[0]
assert get(base + "/")[0] == 403 and get(base + "/guess/index")[0] == 403 and get(u + "index", Host="evil.example")[0] == 403 and get(u, **{"Sec-Fetch-Site": "cross-site"})[0] == 403
h.shutdown(); assert snapshot(lib) == before, "the board changed the library"

# sources outside the library: hidden and unreadable unless the folder is allowed; links are not followed out
out = T / "old"; out.mkdir(); os.replace(lib / "a.mp4", out / "a.mp4"); f = lib / ".clipmind/index.json"; d = json.loads(f.read_text()); k = list(d["shots"])
for x in k: d["shots"][x]["source"] = "../old/a.mp4"
f.write_text(json.dumps(d)); c = B.Catalog(lib); assert "不在素材库文件夹里" in json.loads(c.body)["note"] and c.hidden == len(k)
c = B.Catalog(lib, ["old"]); assert len(c.shots) == len(k); assert b"ftyp" in c.media("0.mp4")[0][:16]
d["shots"][k[0]]["source"] = "link.mp4"; d["shots"][k[1]]["source"] = str(out / "a.mp4"); f.write_text(json.dumps(d)); os.symlink(out / "a.mp4", lib / "link.mp4"); c = B.Catalog(lib); assert len(c.shots) == 1
try: c.media("0.mp4"); raise SystemExit("followed a link out of the library")
except ValueError: pass

# nothing to show: the page still opens and says why
f.write_text("{x"); assert "记录读不了" in json.loads(B.Catalog(lib).body)["note"]; assert "打不开素材库文件夹" in json.loads(B.Catalog(T / "gone").body)["note"]
# a big library stays quick, a .reelcrew library opens
old = T / "legacy"; (old / ".reelcrew").mkdir(parents=True); (old / "v.mp4").write_bytes(b"x")
(old / ".reelcrew/index.json").write_text(json.dumps({"shots": {f"s{n}": {"source": "v.mp4", "start": 0, "end": 5, "sheet": f".reelcrew/sheets/{n}.jpg", "tags": tag} for n in range(20000)}})); c = B.Catalog(old); assert len(c.shots) == 20000 and json.loads(c.body)["rows"][0]["frames"] == 6

# the command returns at once and the page keeps running
f.write_text(json.dumps({"schema": 1, "shots": {}, "sources": {}})); o = cli("--library", lib, "board", "--no-open")
try: assert o["ok"] and not o["opened"] and get(o["url"])[0] == 200 and "还没有镜头" in o["say"], o
finally: os.kill(o["pid"], signal.SIGTERM)
assert cli("--library", T / "gone", "board", "--no-open", ok=False)["ok"] is False
PY
echo "board regression passed"
