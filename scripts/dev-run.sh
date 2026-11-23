#!/usr/bin/env bash
#
# dev-run.sh - run the game in dev mode, with the AI viewer following the match.
#
# Dev mode (MACH_DEV=1) shows one line per AI at the top of the game screen (tier, state,
# goal) and writes the AI telemetry log the viewer reads. A normal run shows none of it.
#
# Usage:
#   scripts/dev-run.sh                 play, with the viewer following live
#   scripts/dev-run.sh --record        the same, and record the match for exact replay
#   scripts/dev-run.sh --replay FILE   replay a recorded match (.rec), viewer following
#
# In game: ] doubles the simulation speed (up to 16x), [ halves it, \ returns to normal.
# The speed is shown on the overlay's first line. MACH_SIM_SPEED=4 starts every match at 4x.
#
# A recording is the engine's own input/time recording (cb_record_to / cb_playback_from).
# It replays exactly, but only with the same build and data that made it. The telemetry
# log saved next to it (.jsonl) can always be opened in the viewer on its own.
#
# Env knobs:
#   VIEW_PORT=<port>   viewer port (default 8765)
#   NO_OPEN=1          do not open the viewer in the browser
#   MACH_BIN=<path>    binary to run (default buildMacOS/machines)
#   WIN="-w W H"       window size (default -w 1280 720)

set -u

SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
REPO="$( dirname "$SCRIPT_DIR" )"
ASSET_DIR="$REPO/machines-game-data"
BIN="${MACH_BIN:-$REPO/buildMacOS/machines}"
LOG_DIR="$REPO/.run/ai-logs"
REC_DIR="$REPO/.run/replays"
PORT="${VIEW_PORT:-8765}"
WIN="${WIN:--w 1280 720}"

[ -x "$BIN" ]       || { echo "Binary not found/executable: $BIN (run 'make build-release')" >&2; exit 1; }
[ -d "$ASSET_DIR" ] || { echo "Asset dir not found: $ASSET_DIR (run 'make assets')" >&2; exit 1; }

mode=play
rec_file=""
case "${1:-}" in
	"")        ;;
	--record)  mode=record ;;
	--replay)  mode=replay; rec_file="${2:-}"
	           [ -f "$rec_file" ] || { echo "Recording not found: $rec_file" >&2; exit 2; }
	           rec_file="$( cd "$( dirname "$rec_file" )" && pwd )/$( basename "$rec_file" )" ;;
	*)         echo "Usage: $0 [--record | --replay FILE]" >&2; exit 2 ;;
esac

mkdir -p "$LOG_DIR" "$REC_DIR"
stamp="$( date +%Y%m%d-%H%M%S )"
case "$mode" in
	play)   ai_log="$LOG_DIR/$stamp.jsonl" ;;
	record) ai_log="$REC_DIR/$stamp.jsonl"; rec_file="$REC_DIR/$stamp.rec" ;;
	replay) ai_log="$LOG_DIR/replay-$( basename "${rec_file%.rec}" )-$stamp.jsonl" ;;
esac

# The viewer serves whichever log is newest in the directory it is given.
python3 "$REPO/tools/ai-viewer/serve.py" --dir "$( dirname "$ai_log" )" --port "$PORT" > "$LOG_DIR/viewer-server.log" 2>&1 &
server=$!
trap 'kill "$server" 2>/dev/null' EXIT INT TERM
echo "AI viewer: http://127.0.0.1:$PORT/   (log: $ai_log)"
[ -n "${NO_OPEN:-}" ] || open "http://127.0.0.1:$PORT/"

cd "$ASSET_DIR" || exit 1
export MACH_ROOT="$ASSET_DIR" MACH_DEV=1 MACH_AI_LOG="$ai_log" cb_recorder_display=off
case "$mode" in
	record) echo "Recording to $rec_file"; export cb_record_to="$rec_file" ;;
	replay) echo "Replaying $rec_file";   export cb_playback_from="$rec_file" ;;
esac
# shellcheck disable=SC2086
"$BIN" $WIN
code=$?
[ "$mode" = record ] && echo "Recorded: $rec_file  (replay with: make replay REC=$rec_file)"
exit $code
