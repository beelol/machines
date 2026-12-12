#!/bin/sh
# Run a Python that has numpy + Pillow (and torch for the ESRGAN backends) for tools/upscale.
#
# Order: $UPSCALE_PY, then the dedicated venv tools/upscale/.venv (Python 3.12, torch + spandrel;
# see knowledge/texture-upscaling.md), then older fallbacks: ~/.venvs/upscale, Homebrew python3.11.
#   tools/upscale/python.sh tools/upscale/pipeline.py ...
#   tools/upscale/python.sh --which        print the interpreter it would use

check='import numpy, PIL'

try() {
	# $1 = interpreter, $2 = optional PYTHONPATH
	[ -x "$1" ] || return 1
	PYTHONPATH="$2" "$1" -c "$check" >/dev/null 2>&1 || return 1
	PY="$1"; PYP="$2"
	return 0
}

PY=""; PYP=""
if [ -n "${UPSCALE_PY:-}" ]; then
	try "$UPSCALE_PY" "${UPSCALE_PYTHONPATH:-}" || { echo "UPSCALE_PY=$UPSCALE_PY cannot import numpy and PIL" >&2; exit 1; }
else
	try "$(cd "$(dirname "$0")" && pwd)/.venv/bin/python" "" ||
	try "$HOME/.venvs/upscale/bin/python" "" ||
	try /opt/homebrew/bin/python3.11 "" ||
	{ echo "No Python with numpy + Pillow found. Set UPSCALE_PY (see knowledge/texture-upscaling.md)." >&2; exit 1; }
fi

if [ "${1:-}" = "--which" ]; then
	echo "$PY${PYP:+  (PYTHONPATH=$PYP)}"
	exit 0
fi
if [ -n "$PYP" ]; then
	PYTHONPATH="$PYP${PYTHONPATH:+:$PYTHONPATH}" exec "$PY" "$@"
fi
exec "$PY" "$@"
