#!/usr/bin/env bash
# 0.3.2: which library a command uses when run directly (no ReelCrew), re-split keeps used shots,
# a moved library does not scan its own finished videos. Synthetic videos, no network. Prints PASS lines.
set -uo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
T="$(mktemp -d)"; [ -n "${KEEP:-}" ] || trap 'rm -rf "$T"' EXIT
export PATH="${XDG_DATA_HOME:-$HOME/.local/share}/clipmind/bin:$PATH"
export XDG_CONFIG_HOME="$T/conf"; unset CLIPMIND_LIBRARY REELCREW_LIBRARY
C(){ python3 "$here/skills/clipmind/scripts/clipmind.py" "$@"; }
trap 'echo "library regression FAILED"; exit 1' TERM
fail(){ echo "FAIL $*"; kill -TERM $$; exit 1; }
expect(){ python3 -c "import json,sys;d=json.load(sys.stdin);assert ($2),json.dumps(d,ensure_ascii=False)[:1200]" || fail "$1"; }
snap(){ ( cd "$1" && find . -path ./镜头库 -prune -o -type f -name '*.json' -print0 | sort -z | xargs -0 sha256sum ) | sha256sum | cut -c1-16; }
Q="$T/库 测试"; A="$Q/甲"; B="$Q/乙"; mkdir -p "$A" "$B"
mk(){ ffmpeg -v error -f lavfi -i "$2=s=640x360:d=3" -f lavfi -i "$3=s=640x360:d=3" -filter_complex "[0][1]concat=n=2:v=1" -r 30 "$1"; }
mk "$A/a.mp4" testsrc2 smptebars; mk "$B/b.mp4" rgbtestsrc testsrc
C init "$B" >/dev/null; C init "$A" >/dev/null     # A is the most recent
printf '## Lumi\n' > "$A/.clipmind/products.md"; printf '## Tick\n' > "$B/.clipmind/products.md"

cd "$B"; C doctor | expect "L1 cwd wins over last init" "d['library'].endswith('/乙') and d['project']['picked_by']=='当前文件夹'"
mkdir -p "$B/sub/deeper"; cd "$B/sub/deeper"; C doctor | expect "L1 subfolder" "d['library'].endswith('/乙')"
echo "PASS L1 inside 乙 (and its subfolders) clipmind.py uses 乙, not the last init (甲)"

sA=$(snap "$A"); sB=$(snap "$B"); cd "$B"
C --library "$A" split --all-new | expect "L2 conflict" "d['ok'] is False and d['library_conflict']['current'].endswith('/乙') and d['library_conflict']['chosen'].endswith('/甲')"
CLIPMIND_LIBRARY="$A" C scan | expect "L2 env conflict" "d['ok'] is False and 'library_conflict' in d"
[ "$(snap "$A")" = "$sA" ] && [ "$(snap "$B")" = "$sB" ] || fail "L2 something was written"
C --library "$A" --confirm-library split --all-new | expect "L2 confirmed" "d['results'][0]['shots']>=1"
[ "$(snap "$B")" = "$sB" ] && [ "$(snap "$A")" != "$sA" ] || fail "L2 confirmed write went to the wrong library"
echo "PASS L2 pointing at 甲 from inside 乙 stops with both paths and writes nothing; --confirm-library writes only 甲"

cd "$Q"; C doctor | expect "L3 pick" "'library' in d and '好几个' in d['library']"
C find x | expect "L3 command stops" "d['ok'] is False and len([c for c in d['pick_library'] if c['reachable']])==2"
mv "$A" "$Q/甲-拔掉"; C find x | expect "L3 unplugged" "d['ok'] is False and '连不上' in d['stop']"
[ ! -e "$A" ] || fail "L3 created an empty library"; mv "$Q/甲-拔掉" "$A"
echo "PASS L3 outside any library: asks which one; the recent one unplugged: asks to reconnect, creates nothing"

cd "$A"; id=$(C pending | python3 -c "import json,sys;print(json.load(sys.stdin)['items'][0]['id'])")
before=$(C show "$id" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['start'],d['end'])")
C use "$id" --video 成片A.mp4 >/dev/null
C split --force --threshold 0.9 a.mp4 >/dev/null
C show "${id%-*}-01" >/dev/null
after=$(C show "$id" | python3 -c "import json,sys;d=json.load(sys.stdin);print(d['start'],d['end'])")
[ "$before" = "$after" ] || fail "L4 used shot moved: $before -> $after"
echo "PASS L4 re-split with another threshold keeps the in/out of a shot already used in a video"

mkdir -p "$A/成片"; ffmpeg -v error -f lavfi -i "color=c=red:s=640x360:d=2" -r 30 "$A/成片/片子.mp4"
C scan | expect "L5 control: unknown video is new" "d['new_videos']==1"
python3 - "$A" <<'PY'
import json,sys
p=sys.argv[1]+"/.clipmind/ledger.json"; d=json.load(open(p)); d.setdefault("renders",[]).append("/old/disk/甲/成片/片子.mp4"); json.dump(d,open(p,"w"))
PY
C scan | expect "L5 moved library" "d['new_videos']==0"
echo "PASS L5 a library moved from another disk does not offer its own finished video as new footage"
echo "library regression passed"
