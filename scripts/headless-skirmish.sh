#!/usr/bin/env bash
#
# headless-skirmish.sh - run an unattended skirmish per AI difficulty, in the background.
#
# Each run starts a skirmish with the saved settings and the given AI difficulty, plays it
# for a while and quits. Nothing appears on screen and the game never takes focus
# (MACH_HEADLESS: hidden window, background app, 15 FPS cap, null audio). It also runs at
# low priority (utility QoS, niced), so it yields to whatever else the machine is doing.
# Full background QoS is not used: on a busy machine it can starve the game completely.
#
# Usage: scripts/headless-skirmish.sh [easy|medium|hard ...]     (default: all three)
#
# Env knobs:
#   GAME_SECS=<secs>   game time to play per run          (default: 600)
#   MACH_RATE=<x>      game-time multiplier               (default: 4, so 600s takes ~150s)
#   BUILD=release|debug                                   (default: release)
#   SHOTS=<secs>       also save a PNG frame every <secs> of game time
#
# Output: a per-run log in .run/logs/headless-<timestamp>/<tier>.log, the AI telemetry log
# <tier>.jsonl next to it (MACH_AI_LOG, see tools/ai-viewer/SCHEMA.md; summarise it with
# scripts/ai-summary.py), plus the last [AI] trace line of each AI player (see MACH_AI_TRACE
# in cntrl_ai.cpp) printed as a summary.

set -u

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
REPO="$( dirname "$SCRIPT_DIR" )"

ASSET_DIR="$REPO/machines-game-data"
case "${BUILD:-release}" in
	release) BIN="$REPO/buildMacOS/machines" ;;
	debug)   BIN="$REPO/buildMacOSDebug/machines" ;;
	*) echo "BUILD must be release or debug" >&2; exit 2 ;;
esac
BASE_CONFIG="$ASSET_DIR/config.xml"
LOG_DIR="$REPO/.run/logs/headless-$( date +%Y%m%d-%H%M%S )"

[ -x "$BIN" ]         || { echo "Binary not found/executable: $BIN (run 'make build-release')" >&2; exit 1; }
[ -d "$ASSET_DIR" ]   || { echo "Asset dir not found: $ASSET_DIR (run 'make assets')" >&2; exit 1; }
[ -f "$BASE_CONFIG" ] || { echo "Base config not found: $BASE_CONFIG" >&2; exit 1; }

tiers=( "$@" )
[ ${#tiers[@]} -gt 0 ] || tiers=( easy medium hard )

mkdir -p "$LOG_DIR"
echo "Logs: $LOG_DIR"
status=0

for tier in "${tiers[@]}"; do
	case "$tier" in
		easy)   value=0 ;;
		medium) value=1 ;;
		hard)   value=2 ;;
		*) echo "Unknown difficulty: $tier (easy|medium|hard)" >&2; exit 2 ;;
	esac

	# Own writable state per tier, seeded from the base config with the difficulty set, so
	# the run neither reads nor rewrites the config used for normal play.
	state_dir="$REPO/.run/headless-$tier"
	mkdir -p "$state_dir"
	perl -ne 'BEGIN { $v = shift @ARGV }
		next if /AI Difficulty\\Value/;
		s{</keys>}{\t<key name="Game Settings\\AI Difficulty\\Value">$v</key>\n</keys>};
		print' "$value" "$BASE_CONFIG" > "$state_dir/config.xml"

	log="$LOG_DIR/$tier.log"
	ai_log="$LOG_DIR/$tier.jsonl"
	secs="${GAME_SECS:-600}"
	rate="${MACH_RATE:-4}"
	echo "== $tier: playing ${secs}s of game time at ${rate}x"

	# Optional frames: SHOTS=<secs> saves a screenshot every <secs> of game time.
	shot_dir="$LOG_DIR/$tier-shots"
	if [ -n "${SHOTS:-}" ]; then
		mkdir -p "$shot_dir"
		export MACH_SHOT_EVERY="$SHOTS" MACH_SHOT_DIR="$shot_dir"
	fi

	(
		cd "$ASSET_DIR" || exit 1
		MACH_ROOT="$ASSET_DIR" MACH_STATE_DIR="$state_dir" \
		MACH_HEADLESS=1 MACH_AUTO_SKIRMISH=1 MACH_AUTO_START=1 MACH_AI_TRACE=1 \
		MACH_RATE="$rate" MACH_RUN_TIME="$secs" MACH_AI_LOG="$ai_log" \
		ALSOFT_DRIVERS=null SDL_AUDIODRIVER=dummy \
		exec taskpolicy -c utility nice -n 10 "$BIN" -w 640 480
	) > "$log" 2>&1 &
	pid=$!

	# Watchdog: a run should take about secs/rate of real time. If the game hangs it would
	# otherwise spin unseen forever, so kill it well past that and report it.
	limit=$(( secs / rate * 3 + 120 ))
	waited=0
	while kill -0 "$pid" 2>/dev/null && [ $waited -lt $limit ]; do
		sleep 2
		waited=$(( waited + 2 ))
	done
	hung=0
	if kill -0 "$pid" 2>/dev/null; then
		hung=1
		sample "$pid" 1 > "$LOG_DIR/$tier-hang.txt" 2>/dev/null
		kill -9 "$pid" 2>/dev/null
	fi
	wait "$pid" 2>/dev/null
	code=$?

	if [ $hung -eq 1 ]; then
		echo "   HUNG: killed after ${limit}s - stack sample in $LOG_DIR/$tier-hang.txt"
		status=1
	fi
	if [ -n "${SHOTS:-}" ]; then
		for bmp in "$shot_dir"/*.bmp; do
			[ -f "$bmp" ] || continue
			sips -s format png "$bmp" --out "${bmp%.bmp}.png" > /dev/null 2>&1 && rm -f "$bmp"
		done
		echo "   frames: $( ls "$shot_dir" 2>/dev/null | wc -l | tr -d ' ' ) in $shot_dir"
	fi

	if [ $hung -eq 0 ] && { [ $code -ne 0 ] || grep -q '\[CRASH\]' "$log"; }; then
		echo "   FAILED (exit $code) - see $log"
		status=1
	fi
	if ! grep -q '^\[AI\]' "$log"; then
		echo "   no [AI] trace: the skirmish never started - see $log"
		status=1
	fi
	echo "   AI log: $ai_log"
	# Last trace line per AI player.
	grep '^\[AI\]' "$log" | awk '{ last[$3] = $0 } END { for( r in last ) print "   " last[r] }' | sort
done

exit $status
