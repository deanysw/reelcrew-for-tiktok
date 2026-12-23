#!/usr/bin/env bash
# End-to-end check with generated test videos. No API key, no network.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT
# FFmpeg that `clipmind.py setup` downloaded (no package manager) lives here, not on PATH
export PATH="${XDG_DATA_HOME:-$HOME/.local/share}/clipmind/bin:$PATH"
export XDG_CONFIG_HOME="$T/conf"
C="python3 $here/skills/clipmind/scripts/clipmind.py"
j() { python3 -c "import json,sys;d=json.load(sys.stdin);print(eval(sys.argv[1]))" "$1"; }
mkdir -p "$T/lib/day1" "$T/work"
ffmpeg -v error -f lavfi -i "testsrc2=s=1280x720:d=3" -f lavfi -i "smptebars=s=1280x720:d=3" \
  -filter_complex "[0][1]concat=n=2:v=1" -r 30 "$T/lib/day1/a.mp4"
cp "$T/lib/day1/a.mp4" "$T/lib/day1/a-copy.mp4"          # duplicate content, different name

$C init "$T/lib" >/dev/null
sed -i.bak 's/## 示例产品/## 测试产品/' "$T/lib/.clipmind/products.md"
[ "$($C doctor | j 'd["ok"]')" = "True" ]
[ "$($C scan | j 'd["new_videos"]')" = "2" ]
out=$($C split --all-new)
[ "$(echo "$out" | j 'sum(1 for r in d["results"] if "skipped" in r)')" = "1" ]   # copy skipped by SHA
ids=$($C pending | j '" ".join(i["id"] for i in d["items"])')
# every shot is exported as a file and waits in _待打标; the shots folder is never scanned as footage
[ "$(ls "$T/lib/镜头库/_待打标" | wc -l)" -ge 2 ]
[ "$($C scan | j 'd["new_videos"]')" = "0" ]
[ "$(echo $ids | wc -w)" -ge 2 ]
python3 - "$T" $ids <<'PY'
import json,sys
T,ids=sys.argv[1],sys.argv[2:]
words=["彩色条纹 开箱 桌面","手拿产品 户外 行走"]
tags=[{"id":i,"shot_title":f"测试{n}","description":words[n%2],"product":"测试产品","scene":"桌面" if n%2==0 else "户外",
       "action":"展示","shot_type":"全景","selling_points":["测试"],"script_usage":["demo"],"hook_score":5,
       "risk_status":"可直接使用"} for n,i in enumerate(ids)]
json.dump(tags,open(f"{T}/work/tags.json","w"),ensure_ascii=False)
bad=[dict(tags[0],risk_status="随便")]
json.dump(bad,open(f"{T}/work/bad.json","w"),ensure_ascii=False)
json.dump([{"text":"Unbox it.","need":"开箱 桌面"},{"text":"Take it outside.","need":"户外 行走"},{"text":"Fly a drone.","need":"无人机 航拍"}],
          open(f"{T}/work/script.json","w"),ensure_ascii=False)
PY
if $C tag --file "$T/work/bad.json" >/dev/null; then echo "bad tags should be rejected"; exit 1; fi
[ "$($C tag --file "$T/work/tags.json" | j 'd["written"]')" -ge 2 ]
# tagged shots are filed by product / usage; _待打标 is emptied
ls "$T/lib/镜头库/测试产品/演示/" | grep -q "测试0"
[ ! -d "$T/lib/镜头库/_待打标" ] || [ -z "$(ls "$T/lib/镜头库/_待打标")" ]
# a different rule re-files everything
python3 - "$T/lib/.clipmind/config.json" <<'PY2'
import json,sys;p=sys.argv[1];c=json.load(open(p));c["organize_by"]="{scene}";json.dump(c,open(p,"w"),ensure_ascii=False)
PY2
[ "$($C organize | j 'd["moved"]')" -ge 2 ]
ls "$T/lib/镜头库/户外/" | grep -q ".mp4"
# auto: a new video dropped in is split and filed in one go
ffmpeg -v error -f lavfi -i "testsrc=s=640x360:d=2" -r 30 "$T/lib/day1/b.mp4"
[ "$($C auto | j 'd["new_split"]')" = "1" ]
[ "$($C auto | j 'd["new_split"]')" = "0" ]
ls "$T/lib/镜头库/_待打标/" | grep -q ".mp4"
[ "$($C find 户外 | j 'd["found"]')" -ge 1 ]
m=$($C match "$T/work/script.json" --out "$T/work/match.json")
[ "$(echo "$m" | j 'd["covered"]')" = "2" ]
[ "$(echo "$m" | j 'd["missing"]')" = "1" ]
first=$(echo $ids | cut -d' ' -f1)
$C use "$first" --video v1 >/dev/null; $C use "$first" --video v2 >/dev/null; $C use "$first" --video v3 >/dev/null
[ "$($C show "$first" | j 'd["used"]')" = "3" ]
if [[ "$($C find --limit 50 | j '",".join(i["id"] for i in d["items"])')" == *"$first"* ]]; then echo "used-up shot still offered"; exit 1; fi
$C pack --from-match "$T/work/match.json" --out "$T/work/pick.zip" >/dev/null
python3 -c "import zipfile,sys;n=zipfile.ZipFile(sys.argv[1]).namelist();assert 'manifest.csv' in n and any(x.startswith('clips/') for x in n),n" "$T/work/pick.zip"
# moved file is relinked, not re-split
mkdir -p "$T/lib/archive"; mv "$T/lib/day1/a.mp4" "$T/lib/archive/a.mp4"; rm "$T/lib/day1/a-copy.mp4"
[ "$($C scan | j 'd["moved_relinked"]')" = "1" ]
[ "$($C show "$first" | j 'd["source"]')" = "archive/a.mp4" ]
# a phone one-take is cut into shots no longer than split_max_shot_seconds, with a 6-frame sheet
ffmpeg -v error -f lavfi -i "testsrc2=s=640x360:d=30" -r 30 "$T/lib/day1/long.mp4"
[ "$($C split day1/long.mp4 | j 'd["results"][0]["shots"]')" -ge 3 ]
sheet=$($C pending --limit 50 | j '[i["sheet"] for i in d["items"] if i["seconds"] > 4][0]')
[ "$(ffprobe -v error -select_streams v:0 -show_entries stream=height -of csv=p=0 "$sheet")" = "720" ]
# a query that only grazes the tags is reported as not found
[ "$($C find "户外 无人机 航拍 夜景 雪山" | j 'd["found"]')" = "0" ]
# what has been shot / what is missing
printf "户外 行走\n无人机 航拍\n" > "$T/work/needs.txt"
cov=$($C coverage --needs "$T/work/needs.txt")
[ "$(echo "$cov" | j 'd["missing"]')" = "['无人机 航拍']" ]
[ "$(echo "$cov" | j '[r["status"] for r in d["needs"]][0]')" = "已有" ]
# camera model is read from the file and can be filtered on
ffmpeg -v error -f lavfi -i "testsrc2=s=640x360:d=2" -metadata com.apple.quicktime.model="iPhone 15 Pro" -movflags use_metadata_tags "$T/lib/day1/cam.mov"
$C split day1/cam.mov >/dev/null
grep -q "iPhone 15 Pro" "$T/lib/.clipmind/index.json"
# MCP over stdio
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' \
  '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"find_shots","arguments":{"query":"户外"}}}' \
  | $C mcp > "$T/mcp.out"
python3 - "$T/mcp.out" <<'PY'
import json,sys
r=[json.loads(l) for l in open(sys.argv[1])]
assert [x["id"] for x in r]==[1,2,3], r
assert len(r[1]["result"]["tools"])>=10
assert json.loads(r[2]["result"]["content"][0]["text"])["found"]>=1
PY
# legacy .reelcrew library still opens
mkdir -p "$T/old"; mv "$T/lib/.clipmind" "$T/old/.reelcrew"; mv "$T/lib/archive" "$T/old/"
[ "$($C --library "$T/old" doctor | j 'd["shots_tagged"]')" -ge 2 ]
# ffprobe output quirks: some static builds print "24.93," ; errors come in three plain parts
python3 - "$here/skills/clipmind/scripts" <<'PY'
import sys; sys.path.insert(0, sys.argv[1]); import clipmind as cm
assert cm.parse_seconds("24.933333,\n") == 24.933333 and cm.parse_seconds("N/A") is None
r = cm.stop_report(cm.Stop("x", fix="运行 clipmind.py setup", ask="?"))
assert r["fix"] == "运行 clipmind.py setup" and r["ask_user"] == "?" and r["explain"] == "x"
cm.PROG = "act.py"; assert cm.hint("运行 clipmind.py setup") == "运行 act.py setup"
PY
# the newest CHANGELOG section is the version the code reports (it becomes the GitHub Release)
v=$(grep -m1 -oE '^## [0-9]+\.[0-9]+\.[0-9]+' "$here/CHANGELOG.md" | cut -c4-)
grep -q "^VERSION = \"$v\"" "$here/skills/clipmind/scripts/clipmind.py"
grep -q "^version = \"$v\"" "$here/pyproject.toml"
echo "smoke test passed"
