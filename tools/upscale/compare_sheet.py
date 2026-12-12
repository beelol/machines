#!/usr/bin/env python3
"""One PNG comparing sample outputs of several models, nearest-neighbour display scaling only.

    tools/upscale/python.sh tools/upscale/compare_sheet.py [--models A B ...] [--out PNG]

Rows are fixed representative 3D/terrain sample textures (ROWS); columns are the original and each
model's .run/upscale/sample/<model>-x4 output. Every cell is CELL px: smaller outputs are enlarged
by an integer factor, larger ones are centre-cropped (labelled "crop"), never resampled. A "3x3"
row tiles the texture and crops across tile corners, so wrap seams show. Alpha is composited over
a checkerboard.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402
import engine  # noqa: E402
import models  # noqa: E402

SAMPLE = assets.RUN_DIR / "sample"
CELL = 256
ROWS = [  # (source, label, tiled 3x3)
    ("models/texture4/fctpa1_b.bmp", "metal panel fctpa1_b", False),
    ("models/texture4/asleg3_b.bmp", "race set asleg3_b", False),
    ("models/texture4/dome_b.bmp", "building dome_b", False),
    ("models/texture4/brrla_t.bmp", "_t sprite brrla_t", False),
    ("models/texture4/ex03_bt.bmp", "effect ex03_bt", False),
    ("models/planet/dogbar/texture4/ramp_b.bmp", "terrain ramp_b", False),
    ("models/planet/1o1/texture4/crater_b.bmp", "terrain crater_b", False),
    ("models/planet/1o3/texture4/mud03_b.bmp", "terrain mud03_b 3x3", True),
]
DEFAULT_MODELS = ["4x-PBRify_UpscalerV4", "4x-UltraSharpV2", "RealESRGAN_x4plus",
                  # diffusion SR benchmark leaders (registry kind "external"), in shortlist order
                  "PiSA-SR", "PiSA-SR_fidelity", "OSEDiff", "SeeSR-turbo", "DiffBIR-v2.1", "InvSR", "HYPIR"]


def subtitle(name: str) -> str:
    """Second header line: model family and a NON-COMMERCIAL flag from models.json."""
    if name == "original":
        return "nearest x4"
    try:
        m = models.get(name)
    except SystemExit:
        return "4x model output"
    kind = "diffusion, 4x" if m["kind"] == "external" else "4x model output"
    return kind + (", NON-COMMERCIAL" if m.get("non_commercial") else "")


def checker(h, w, n=8):
    y, x = np.mgrid[0:h, 0:w]
    v = np.where(((y // n) + (x // n)) % 2, 70, 100).astype(np.uint8)
    return np.dstack([v, v, v])


def cell(img: np.ndarray, tiled: bool) -> tuple[np.ndarray, str]:
    """RGBA (H, W, 4) at output resolution -> CELLxCELL RGB, plus a note."""
    note = ""
    if tiled:
        img = np.tile(img, (3, 3, 1))
        h, w = img.shape[:2]
        th, tw = h // 3, w // 3
        y0, x0 = max(0, th - CELL // 2), max(0, tw - CELL // 2)  # centred on a tile corner
        img = img[y0:y0 + CELL, x0:x0 + CELL]
        note = "3x3, crop at a corner"
    h, w = img.shape[:2]
    if max(h, w) > CELL:
        y0, x0 = (h - min(h, CELL)) // 2, (w - min(w, CELL)) // 2
        img = img[y0:y0 + CELL, x0:x0 + CELL]
        note = note or "centre crop"
    k = max(1, CELL // max(img.shape[:2]))
    img = np.repeat(np.repeat(img, k, 0), k, 1)
    a = img[..., 3:4].astype(np.float32) / 255
    rgb = img[..., :3] * a + checker(*img.shape[:2]) * (1 - a)
    out = np.full((CELL, CELL, 3), 30, np.uint8)
    out[:rgb.shape[0], :rgb.shape[1]] = rgb.astype(np.uint8)
    return out, note


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    ap.add_argument("--out", default=str(SAMPLE / "compare-sheet.png"))
    a = ap.parse_args(argv)
    cols = ["original"] + a.models
    font = ImageFont.load_default(size=15)
    small = ImageFont.load_default(size=12)
    lw, top, pad = 170, 44, 6
    W = lw + len(cols) * (CELL + pad)
    H = top + len(ROWS) * (CELL + pad)
    sheet = Image.new("RGB", (W, H), (18, 20, 24))
    d = ImageDraw.Draw(sheet)
    for j, c in enumerate(cols):
        x = lw + j * (CELL + pad)
        d.text((x + 2, 6), c, fill=(230, 230, 230), font=font)
        sub = subtitle(c)
        d.text((x + 2, 25), sub, fill=(240, 120, 100) if "NON-COMM" in sub else (140, 140, 150), font=small)
    for i, (rel, label, tiled) in enumerate(ROWS):
        y = top + i * (CELL + pad)
        d.text((6, y + 4), label, fill=(230, 230, 230), font=font)
        out_rel = engine.output_rel(rel)
        for j, c in enumerate(cols):
            x = lw + j * (CELL + pad)
            if c == "original":
                src = SAMPLE / "orig" / (rel[:-4] + ".png")
            else:
                src = SAMPLE / f"{c}-x4" / out_rel
            if not src.exists():
                d.text((x + 8, y + 8), "missing", fill=(240, 100, 90), font=font)
                continue
            img = np.asarray(Image.open(src).convert("RGBA"))
            if c == "original":
                img = np.repeat(np.repeat(img, 4, 0), 4, 1)
            px, note = cell(img, tiled)
            sheet.paste(Image.fromarray(px), (x, y))
            if note and j == 0:
                d.text((6, y + 24), note, fill=(140, 140, 150), font=small)
        d.text((6, y + 42), f"{Image.open(SAMPLE / 'orig' / (rel[:-4] + '.png')).size[0]} px source",
               fill=(140, 140, 150), font=small)
    sheet.save(a.out)
    print(f"wrote {a.out} ({W}x{H})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
