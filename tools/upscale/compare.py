#!/usr/bin/env python3
"""Build a static comparison page for a sample run (run with /opt/homebrew/bin/python3.11).

    compare.py SAMPLE_DIR [--scale 4]

SAMPLE_DIR must contain paths.txt and one sub-directory per backend run (e.g. lanczos-x4/).
Writes SAMPLE_DIR/orig/<rel>.png (source with engine alpha applied) and SAMPLE_DIR/index.html
(relative image paths, plain HTML/CSS, checkerboard behind every image so alpha is visible).
"""

from __future__ import annotations

import argparse
import csv
import html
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

NOTES = {
    "nearest": "Pixel copy. Proves the pipeline; no new detail.",
    "lanczos": "Classical resampling. Smooth, slightly soft; edges get mild ringing. Not AI.",
    "vtsr-lowlatency": "macOS VideoToolbox low-latency SR (works in 4:2:0 YUV, so colour is "
                       "subsampled). Only 1 texture: run outside the pipeline, no wrap padding.",
    "vtsr-full": "macOS VideoToolbox SR, model isrnet_4x (the OS auto-downloaded it, see the report). "
                 "Only 1 texture: run outside the pipeline, no wrap padding.",
}

CSS = """
:root{--bg:#f6f6f4;--fg:#1d1d1b;--muted:#6b6b66;--line:#d9d9d4;--bad:#b3261e;--ok:#1e7b34;
--c1:#ffffff;--c2:#cfcfcf}
@media (prefers-color-scheme:dark){:root{--bg:#161615;--fg:#ececea;--muted:#a0a09a;--line:#33332f;
--bad:#ff8a80;--ok:#7bd88f;--c1:#3a3a3a;--c2:#2a2a2a}}
body{background:var(--bg);color:var(--fg);font:14px/1.45 -apple-system,system-ui,sans-serif;margin:0;padding:16px}
h1{font-size:20px;margin:0 0 4px}p{margin:4px 0 12px;color:var(--muted);max-width:70em}
table{border-collapse:collapse}td,th{border-bottom:1px solid var(--line);padding:8px;vertical-align:top;text-align:left}
th{position:sticky;top:0;background:var(--bg);font-weight:600}
.chk{background-color:var(--c1);background-image:linear-gradient(45deg,var(--c2) 25%,transparent 25%),
linear-gradient(-45deg,var(--c2) 25%,transparent 25%),linear-gradient(45deg,transparent 75%,var(--c2) 75%),
linear-gradient(-45deg,transparent 75%,var(--c2) 75%);background-size:16px 16px;
background-position:0 0,0 8px,8px -8px,-8px 0;display:inline-block;line-height:0}
img{image-rendering:auto;max-width:384px;height:auto}img.px{image-rendering:pixelated}
.meta{font-size:12px;color:var(--muted);max-width:18em;word-break:break-all}.bad{color:var(--bad)}.ok{color:var(--ok)}
.wrap{overflow-x:auto}h2{font-size:15px;margin:20px 0 6px}
"""


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("sample_dir")
    ap.add_argument("--scale", type=int, default=4)
    ap.add_argument("--root", default=str(assets.GAME_DATA))
    ap.add_argument("--inventory", default=str(assets.RUN_DIR / "inventory.csv"))
    a = ap.parse_args(argv)
    sd = Path(a.sample_dir)
    root = Path(a.root)
    rows = {r["path"]: r for r in csv.DictReader(open(a.inventory))}
    buckets, order = {}, []
    label = ""
    for line in (sd / "paths.txt").read_text().splitlines():
        if line.startswith("#"):
            label = line[1:].strip()
        elif line.strip():
            buckets[line.strip()] = label
            order.append(line.strip())
    runs = sorted(d.name for d in sd.iterdir() if d.is_dir() and (d.name.endswith(f"-x{a.scale}")))
    verify = {}
    vj = sd / "verify.json"
    if vj.exists():
        for k, res in json.loads(vj.read_text()).items():
            verify[Path(k).name] = {r["path"]: r for r in res}

    out = ['<!doctype html><html lang="en"><head><meta charset="utf-8">'
           '<meta name="viewport" content="width=device-width,initial-scale=1">'
           f'<title>Texture upscale sample</title><style>{CSS}</style></head><body>',
           f"<h1>Texture upscale sample ({len(order)} textures, x{a.scale})</h1>",
           "<p>Original is shown enlarged with nearest-neighbour. Every image sits on a checkerboard; "
           "transparent pixels (FF00FF colour key or _ba alpha map, as the engine applies them) show "
           "the checkerboard. Status comes from verify.py (dimensions, magenta fringes, binary alpha "
           "for colour-keyed sources, seam continuity for tileable textures).</p>"]
    out.append("<ul>" + "".join(f"<li><b>{html.escape(r)}</b>: {html.escape(NOTES.get(r.rsplit('-x', 1)[0], ''))}</li>"
                                 for r in runs) + "</ul>")
    out.append('<div class="wrap"><table><tr><th>source</th><th>original (nearest x%d)</th>' % a.scale
               + "".join(f"<th>{html.escape(r)}</th>" for r in runs) + "</tr>")
    current = None
    for rel in order:
        row = rows[rel]
        if buckets[rel] != current:
            current = buckets[rel]
            out.append(f'<tr><td colspan="{2 + len(runs)}"><h2>{html.escape(current)}</h2></td></tr>')
        plan = pipeline.source_plan(row, root)
        rgb, alpha = pipeline.load_rgba(plan, root)
        orel = "orig/" + os.path.splitext(rel)[0] + ".png"
        (sd / orel).parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(np.dstack([rgb, alpha]), "RGBA").save(sd / orel)
        w, h = int(row["width"]), int(row["height"])
        dw = min(w * a.scale, 384)
        meta = (f"{html.escape(rel)}<br>{w}x{h}, {row['bpp']}-bit, {row['category']}<br>alpha: "
                + ("colour key FF00FF" if plan["mode"] == "key" else f"map {html.escape(plan['alpha'])}")
                + (f"<br>race set {html.escape(row['race_set'])}" if row["race_set"] else "")
                + ("<br>tileable" if row["tileable_h"] == "1" and row["tileable_v"] == "1" else ""))
        cells = [f'<td class="meta">{meta}</td>',
                 f'<td><span class="chk"><img class="px" src="{html.escape(orel)}" width="{dw}" alt=""></span></td>']
        for r in runs:
            p = f"{r}/" + os.path.splitext(rel)[0] + ".png"
            if (sd / p).exists():
                v = verify.get(r, {}).get(rel)
                st = ("" if v is None else
                      (f'<div class="bad">FAIL {", ".join(v["fail"])}</div>' if v["fail"] else '<div class="ok">checks pass</div>'))
                cells.append(f'<td><span class="chk"><img src="{html.escape(p)}" width="{dw}" alt=""></span>{st}</td>')
            else:
                cells.append('<td class="meta">not run</td>')
        out.append("<tr>" + "".join(cells) + "</tr>")
    out.append("</table></div></body></html>")
    (sd / "index.html").write_text("\n".join(out))
    print(f"wrote {sd / 'index.html'}")


if __name__ == "__main__":
    main()
