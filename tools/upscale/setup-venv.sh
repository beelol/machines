#!/bin/sh
# Create tools/upscale/.venv (Python >= 3.10 with torch + spandrel) for `make hd`.
# Downloads the Python packages (~1 GB). Uses uv when installed, else python3 -m venv.
set -eu
HERE="$( cd "$( dirname "$0" )" && pwd )"
VENV="$HERE/.venv"
PKGS="torch torchvision spandrel numpy pillow"
if [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -c 'import torch, spandrel, numpy, PIL' 2>/dev/null; then
	echo "$VENV is ready"; exit 0
fi
if command -v uv >/dev/null 2>&1; then
	uv venv --python 3.12 "$VENV"
	uv pip install --python "$VENV/bin/python" $PKGS
else
	PY=""
	for c in python3.13 python3.12 python3.11 python3.10 python3; do
		if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then PY="$c"; break; fi
	done
	[ -n "$PY" ] || { echo "Need Python >= 3.10 (or uv): brew install python@3.12" >&2; exit 1; }
	"$PY" -m venv "$VENV"
	"$VENV/bin/pip" install --upgrade pip
	"$VENV/bin/pip" install $PKGS
fi
"$VENV/bin/python" -c 'import torch; print("torch", torch.__version__, "mps" if torch.backends.mps.is_available() else "cpu")'
