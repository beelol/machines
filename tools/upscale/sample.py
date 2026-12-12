#!/usr/bin/env python3
"""Pick a deterministic, representative sample of 3D and terrain textures from the inventory.

Writes .run/upscale/sample/paths.txt (one relative path per line, '# bucket' comments).
GUI, cursors and fonts are not upscaled (models mangle text and icons; they are deferred), so their
buckets are left out unless --with-2d is given.

    sample.py [--with-2d]
"""

from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assets  # noqa: E402

BUCKETS = [
    # (label, count, predicate)
    ("unit texture, race set (logos.dat)", 5,
     lambda r: r["category"] == "model_texture" and r["race_set"] and r["role"] == "main"),
    ("unit texture, plain opaque", 5,
     lambda r: r["category"] == "model_texture" and not r["race_set"] and r["magenta_pixels"] == "0"
     and r["role"] == "main" and not r["sequence_group"]),
    ("model texture, colour-keyed _t", 4,
     lambda r: r["category"] == "model_texture" and r["role"] == "main" and r["path"].endswith("_t.bmp")
     and int(r["magenta_pixels"]) > 0),
    ("model effect, _bt with alpha map", 4,
     lambda r: r["category"] == "model_texture" and r["role"] == "main" and r["path"].endswith("_bt.bmp")
     and r["alpha_companion"]),
    ("terrain tile, tileable", 7,
     lambda r: r["category"] == "terrain" and r["runtime_used"] == "1" and r["role"] == "main"
     and r["tileable_h"] == "1" and r["tileable_v"] == "1" and int(r["width"]) >= 32),
    ("terrain, colour-keyed", 3,
     lambda r: r["category"] == "terrain" and r["runtime_used"] == "1" and r["role"] == "main"
     and int(r["magenta_pixels"]) > 0),
]

BUCKETS_2D = [  # deferred 2D surfaces, only with --with-2d
    ("gui icon/button", 6,
     lambda r: r["category"] == "gui" and 24 <= int(r["width"]) <= 80 and r["role"] == "main"),
    ("gui colour-keyed sprite", 3,
     lambda r: r["category"] == "gui" and int(r["magenta_pixels"]) > 0 and int(r["width"]) >= 16),
    ("cursor", 2, lambda r: r["category"] == "cursor"),
    ("font strip", 1, lambda r: r["category"] == "font"),
]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--with-2d", action="store_true", help="also sample GUI, cursor and font bitmaps")
    a = ap.parse_args(argv)
    inv = assets.RUN_DIR / "inventory.csv"
    rows = [r for r in csv.DictReader(inv.open()) if not r["error"]]
    picked, lines = set(), []
    for label, n, pred in BUCKETS + (BUCKETS_2D if a.with_2d else []):
        cand = [r for r in rows if pred(r) and r["path"] not in picked]
        # spread picks across the candidate list (deterministic), avoiding same-sha repeats
        seen_sha, chosen = set(), []
        step = max(1, len(cand) // (n * 3 or 1))
        for r in cand[::step] + cand:
            if len(chosen) >= n:
                break
            if r["sha1"] in seen_sha or r["path"] in picked:
                continue
            seen_sha.add(r["sha1"])
            chosen.append(r)
            picked.add(r["path"])
        lines.append(f"# {label}")
        lines += [r["path"] for r in chosen]
    out = assets.RUN_DIR / "sample" / "paths.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")
    print(f"wrote {out}: {len(picked)} paths")


if __name__ == "__main__":
    main()
