#!/usr/bin/env python3
"""Minimal CUDA -> MPS/CPU edit for the cloned diffusion-SR repos (idempotent).

    python3 tools/upscale/runners/patch_device.py FILE...

In each file: "cuda"/'cuda' device strings and .cuda() become os.environ.get("SR_DEVICE", "mps"),
torch.cuda.synchronize() becomes a no-op, and `import os` is added if missing. Nothing else changes.
The resulting diffs are kept in tools/upscale/runners/patches/<repo>.patch (ext-setup.sh applies them).
"""

import re
import sys
from pathlib import Path

DEV = 'os.environ.get("SR_DEVICE", "mps")'
RULES = [
    (re.compile(r"torch\.cuda\.synchronize\(\)"), "None  # torch.cuda.synchronize()"),
    (re.compile(r"\.cuda\(\)"), f".to({DEV})"),
    (re.compile(r"""(?<![\w.])f?(["'])cuda\1"""), DEV),
    (re.compile(re.escape(DEV) + r""" if torch\.cuda\.is_available\(\) else (["'])cpu\1"""), DEV),
]

for f in sys.argv[1:]:
    p = Path(f)
    s = p.read_text()
    t = s
    for rx, rep in RULES:
        t = rx.sub(rep, t)
    if t != s and not re.search(r"^import os\b", t, re.M):
        t = "import os\n" + t
    if t != s:
        p.write_text(t)
        print(f"patched {f}")
