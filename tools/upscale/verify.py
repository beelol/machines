#!/usr/bin/env python3
"""Programmatic checks for pipeline output (run with /opt/homebrew/bin/python3.11).

For every output PNG in OUT (mirrors source paths) checks:
  dims      output is exactly scale x the source
  magenta   no new near-magenta (R>=200, G<=60, B>=200) opaque pixels, and no opaque pixels more
            magenta-tinted (min(R,B)-G) than the source's most magenta opaque pixel + 24
  alpha     colour-keyed sources give strictly binary alpha (0/255); coverage within 3 %
  tiling    tileable textures: mean seam difference (last vs first column/row) <= 1.25 x source + 3

    verify.py OUT [--scale 4] [--json report.json]
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402
import pipeline  # noqa: E402


def near_magenta(rgb):
    return (rgb[..., 0] >= 200) & (rgb[..., 1] <= 60) & (rgb[..., 2] >= 200)


def magenta_score(rgb):
    v = rgb.astype(np.int32)
    return np.minimum(v[..., 0], v[..., 2]) - v[..., 1]


def wrap_diff(rgb, axis):
    """Mean absolute difference across the wrap-around seam (last column/row vs first)."""
    a = rgb.astype(np.int32)
    return float(np.abs(a[:, -1] - a[:, 0]).mean() if axis == 1 else np.abs(a[-1] - a[0]).mean())


def check(out_root: Path, rows: dict, root: Path, scale: int):
    results = []
    for png in sorted(out_root.rglob("*.png")):
        rel_png = png.relative_to(out_root).as_posix()
        rel = os.path.splitext(rel_png)[0] + ".bmp"
        row = rows.get(rel)
        if row is None:
            continue
        plan = pipeline.source_plan(row, root)
        src_rgb, src_a = pipeline.load_rgba(plan, root)
        im = Image.open(png)
        out = np.asarray(im.convert("RGBA"))
        rgb, a = out[..., :3], out[..., 3]
        r = {"path": rel, "mode": plan["mode"], "fail": []}
        h, w = src_a.shape
        r["dims"] = f"{w}x{h} -> {im.width}x{im.height}"
        if (im.width, im.height) != (w * scale, h * scale):
            r["fail"].append("dims")
            results.append(r)
            continue
        src_opaque_mag = int((near_magenta(src_rgb) & (src_a == 255)).sum())
        out_mag = int((near_magenta(rgb) & (a == 255)).sum())
        r["magenta_opaque_px"] = out_mag
        r["magenta_src_opaque_px"] = src_opaque_mag
        if out_mag > src_opaque_mag * scale * scale * 1.5 + 0.0005 * a.size:
            r["fail"].append("magenta")
        # Tint test: opaque output pixels "more magenta" (min(R,B)-G) than any opaque source pixel.
        # Catches blended pink fringes that the strict test misses (an unbled lanczos run of
        # brrla_t.bmp gives 462 such pixels; the pipeline gives 0).
        if (src_a == 255).any():
            limit = int(magenta_score(src_rgb)[src_a == 255].max()) + 24
            tint = int(((magenta_score(rgb) > limit) & (a == 255)).sum())
            r["magenta_tint_px"] = tint
            if tint > 0.0005 * a.size:
                r["fail"].append("magenta-tint")
        keyed = plan["mode"] == "key" and (src_a == 0).any()
        if keyed:
            vals = np.unique(a)
            r["alpha_values"] = int(len(vals))
            if not set(vals.tolist()) <= {0, 255}:
                r["fail"].append("alpha-binary")
        cov_src = float((src_a > 127).mean())
        cov_out = float((a > 127).mean())
        r["coverage"] = [round(cov_src, 4), round(cov_out, 4)]
        if abs(cov_src - cov_out) > 0.03:
            r["fail"].append("alpha-coverage")
        for axis, key in ((1, "tileable_h"), (0, "tileable_v")):
            if row.get(key) == "1":
                # the seam in the output must not be worse than the seam in the source
                rs, ro = wrap_diff(src_rgb, axis), wrap_diff(rgb, axis)
                r[f"wrap_{key[-1]}"] = [round(rs, 2), round(ro, 2)]
                if ro > rs * 1.25 + 3.0:
                    r["fail"].append(f"tiling-{key[-1]}")
        results.append(r)
    return results


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out", nargs="+")
    ap.add_argument("--scale", type=int, default=4)
    ap.add_argument("--root", default=str(assets.GAME_DATA))
    ap.add_argument("--inventory", default=str(assets.RUN_DIR / "inventory.csv"))
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rows = {r["path"]: r for r in csv.DictReader(open(a.inventory))}
    all_res = {}
    bad = 0
    for o in a.out:
        res = check(Path(o), rows, Path(a.root), a.scale)
        all_res[o] = res
        fails = [r for r in res if r["fail"]]
        bad += len(fails)
        keyed = sum(1 for r in res if "alpha_values" in r)
        tiled = sum(1 for r in res if "wrap_h" in r or "wrap_v" in r)
        print(f"{o}: {len(res)} outputs checked, {len(fails)} failing "
              f"(keyed {keyed}, tileable {tiled})")
        for r in fails:
            print(f"   FAIL {r['path']}: {r['fail']}  {json.dumps({k: v for k, v in r.items() if k not in ('path', 'fail')})}")
    if a.json:
        Path(a.json).write_text(json.dumps(all_res, indent=1))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
