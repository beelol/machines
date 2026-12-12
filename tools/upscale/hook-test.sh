#!/usr/bin/env bash
#
# hook-test.sh - prove the MACH_HD_TEXTURES hook in hidden skirmish runs.
#
#   tools/upscale/hook-test.sh <HD root> [label]
#
# Runs the release build hidden (MACH_HEADLESS, utility QoS, niced; see
# knowledge/headless-testing.md) on a fixed-step clock, twice:
#   off   MACH_HD_TEXTURES=off (unset would use machines-game-data/hd when present)
#   on    MACH_HD_TEXTURES=<a test root> MACH_HD_TEXTURES_LOG=1
# The test root is <HD root> hard-linked, plus two deliberately bad files that must fall back:
# a 96x64 PNG (not a power of two) and a truncated PNG. Then it prints the [HDTEX] counts,
# checks every models/texture4 output was used, and compares the frames of the two runs.
# Output: .run/upscale/hooktest/<label>/{off,on}/{game.log,shots/}
#
# Env: BIN (default buildMacOS/machines), GAME_SECS (default 40), SHOTS (default 10).

set -u
REPO="$( cd "$( dirname "${BASH_SOURCE[0]}" )/../.." && pwd )"
ASSET_DIR="$REPO/machines-game-data"
BIN="${BIN:-$REPO/buildMacOS/machines}"
HD_SRC="${1:?usage: hook-test.sh <HD root> [label]}"
LABEL="${2:-$( date +%Y%m%d-%H%M%S )}"
OUT="$REPO/.run/upscale/hooktest/$LABEL"
SECS="${GAME_SECS:-40}"
SHOTS="${SHOTS:-10}"

[ -x "$BIN" ] || { echo "no binary at $BIN (make build-release)" >&2; exit 1; }
if pgrep -fl 'machines -w 1280' >/dev/null; then
	echo "a game is running (machines -w 1280); not starting test runs next to it" >&2
	exit 1
fi
mkdir -p "$OUT"
PY="$REPO/tools/upscale/python.sh"

# Test root: hard links to the real outputs + two broken overrides
TEST_HD="$OUT/hd"
"$PY" - "$HD_SRC" "$TEST_HD" <<'EOF'
import os, sys, shutil
from pathlib import Path
from PIL import Image
src, dst = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
if dst.exists():
    shutil.rmtree(dst)
for p in src.rglob("*.png"):
    q = dst / p.relative_to(src)
    q.parent.mkdir(parents=True, exist_ok=True)
    os.link(p, q)
bad = {"models/texture4/rockt1.png": "npot", "models/texture4/rockt3.png": "truncated"}
for rel, kind in bad.items():
    q = dst / rel
    if q.exists():
        q.unlink()
    q.parent.mkdir(parents=True, exist_ok=True)
    if kind == "npot":
        Image.new("RGB", (96, 64), (255, 0, 0)).save(q)
    else:
        Image.new("RGB", (64, 64), (0, 255, 0)).save(q)
        q.write_bytes(q.read_bytes()[:40])
print(f"test HD root {dst}: {sum(1 for _ in dst.rglob('*.png'))} PNGs (2 deliberately bad: {', '.join(bad)})")
EOF

run() {
	local mode="$1" dir="$OUT/$1"
	mkdir -p "$dir/shots" "$dir/state"
	cp "$ASSET_DIR/config.xml" "$dir/state/config.xml"
	local extra=( MACH_HD_TEXTURES=off )
	[ "$mode" = on ] && extra=( MACH_HD_TEXTURES="$TEST_HD" MACH_HD_TEXTURES_LOG=1 )
	echo "== $mode: ${SECS}s game time"
	(
		cd "$ASSET_DIR" || exit 1
		env -u MACH_HD_TEXTURES -u MACH_HD_TEXTURES_LOG "${extra[@]}" \
			MACH_ROOT="$ASSET_DIR" MACH_STATE_DIR="$dir/state" \
			MACH_HEADLESS=1 MACH_AUTO_SKIRMISH=1 MACH_AUTO_START=1 \
			MACH_SIM_STEP=0.0667 MACH_RATE=1 MACH_RUN_TIME=$(( SECS * 8 + 60 )) \
			MACH_AI_LOG="$dir/ai.jsonl" MACH_RUN_SIM_TIME="$SECS" \
			MACH_SHOT_EVERY="$SHOTS" MACH_SHOT_DIR="$dir/shots" \
			ALSOFT_DRIVERS=null SDL_AUDIODRIVER=dummy \
			taskpolicy -c utility nice -n 10 "$BIN" -w 640 480
	) > "$dir/game.log" 2>&1
	echo "   exit $?; $( ls "$dir/shots" | wc -l | tr -d ' ' ) frames"
}

run off
run on

"$PY" - "$OUT" "$HD_SRC" "$ASSET_DIR" <<'EOF'
import hashlib, re, sys
from pathlib import Path
out, hd_src, assets = Path(sys.argv[1]), Path(sys.argv[2]).resolve(), sys.argv[3]
logs = {m: (out / m / "game.log").read_text(errors="replace") for m in ("off", "on")}
print("\n[HDTEX] lines with the variable unset:", sum(1 for l in logs["off"].splitlines() if "[HDTEX]" in l))
on = logs["on"].splitlines()
ov = [l for l in on if l.startswith("[HDTEX] override ")]
orig = [l for l in on if l.startswith("[HDTEX] original ")]
fb = [l for l in on if l.startswith("[HDTEX] fallback ")]
print(f"with the variable set: {len(ov)} overrides, {len(orig)} originals (no HD file), {len(fb)} fallbacks")
for l in fb:
    print("  ", l.replace(assets, "<assets>"))
used = {re.sub(r"^.*?/machines-game-data/", "", l.split()[2]).lower()[:-4] for l in ov}
want = {p.relative_to(out / "hd").as_posix()[:-4] for p in (out / "hd" / "models/texture4").rglob("*.png")}
bad = {"models/texture4/rockt1", "models/texture4/rockt3"}
missing = sorted(want - used - bad)
print(f"models/texture4 overrides used at boot: {len(used & want)}/{len(want - bad)} good files; not used: {missing[:10]}")
planets = sorted({l.split("/models/planet/")[1].split("/")[0] for l in ov if "/models/planet/" in l})
print(f"planet textures overridden: {sum(1 for l in ov if '/models/planet/' in l)} (planets {planets})")
sizes, mips = {}, {}
for l in ov:
    sizes[l.split()[3]] = sizes.get(l.split()[3], 0) + 1
    mips[l.split()[4]] = mips.get(l.split()[4], 0) + 1
print("override sizes:", dict(sorted(sizes.items(), key=lambda kv: -kv[1])[:8]))
nomip = sorted({l.split()[2].rsplit("/", 1)[-1] for l in ov if l.split()[4] == "no-mipmaps"})
print("mipmaps:", mips, "| no-mipmaps leaves (non-bilinear _t):", nomip[:12])
print("summary lines:", [l for l in on if l.startswith("[HDTEX] enabled") or l.startswith("[HDTEX] warning")])
for m in ("off", "on"):
    started = "meta" in (out / m / "ai.jsonl").read_text() if (out / m / "ai.jsonl").exists() else False
    crash = "[CRASH]" in logs[m]
    print(f"{m}: match started {started}, crash {crash}")
fr = {m: sorted((out / m / "shots").glob("*")) for m in ("off", "on")}
same = sum(1 for a, b in zip(fr["off"], fr["on"]) if a.read_bytes() == b.read_bytes())
print(f"frames: off {len(fr['off'])}, on {len(fr['on'])}, byte-identical pairs {same}")
EOF
