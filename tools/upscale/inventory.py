#!/usr/bin/env python3
"""Inventory every .bmp in machines-game-data (read only) -> .run/upscale/inventory.csv.

Standard library only. Usage:
    python3 tools/upscale/inventory.py [--root DIR] [--out CSV] [--workers 4]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import assets  # noqa: E402
import bmpio  # noqa: E402

MAGENTA = (255, 0, 255)

FIELDS = [
    "path", "category", "subset", "runtime_used", "role", "format", "width", "height", "bpp",
    "palette_size", "palette_has_magenta", "magenta_pixels", "magenta_fraction", "near_magenta_pixels",
    "transparent_name", "bilinear_name", "alpha_companion", "colour_companion",
    "has_alpha_channel", "pow2", "tileable_h", "tileable_v", "wrap_ratio_h", "wrap_ratio_v",
    "sequence_group", "sequence_index", "sequence_len", "race_set", "sha1", "dup_count", "error",
]


def _edge_stats(rgb: bytearray, w: int, h: int, mask: bytearray | None):
    """Return (wrap_ratio_h, wrap_ratio_v): wrap-around edge difference divided by the
    average difference between adjacent interior columns/rows. ~1 or less means the
    left/right (top/bottom) edges continue each other like the interior does."""
    if w < 8 or h < 8:
        return None, None

    def px(x, y):
        o = (y * w + x) * 3
        return rgb[o], rgb[o + 1], rgb[o + 2]

    def coldiff(x0, x1):
        t = 0
        for y in range(h):
            a, b = px(x0, y), px(x1, y)
            t += abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])
        return t / (3 * h)

    def rowdiff(y0, y1):
        t = 0
        for x in range(w):
            a, b = px(x, y0), px(x, y1)
            t += abs(a[0] - b[0]) + abs(a[1] - b[1]) + abs(a[2] - b[2])
        return t / (3 * w)

    step_x = max(1, (w - 1) // 16)
    step_y = max(1, (h - 1) // 16)
    interior_h = sum(coldiff(x, x + 1) for x in range(0, w - 1, step_x)) / len(range(0, w - 1, step_x))
    interior_v = sum(rowdiff(y, y + 1) for y in range(0, h - 1, step_y)) / len(range(0, h - 1, step_y))
    wrap_h = coldiff(w - 1, 0)
    wrap_v = rowdiff(h - 1, 0)
    rh = wrap_h / max(interior_h, 1.0)
    rv = wrap_v / max(interior_v, 1.0)
    return round(rh, 3), round(rv, 3)


def analyse(args):
    root, rel = args
    full = Path(root) / rel
    row = {k: "" for k in FIELDS}
    row["path"] = rel
    cat, subset, used = assets.category(rel)
    row.update(category=cat, subset=subset, runtime_used=int(used), role=assets.role(rel),
               transparent_name=int(assets.is_transparent(rel)), bilinear_name=int(assets.is_bilinear(rel)))
    try:
        raw = full.read_bytes()
        row["sha1"] = hashlib.sha1(raw).hexdigest()
        img = bmpio.decode(full)
    except Exception as exc:  # keep going; record the failure
        row["error"] = str(exc)[:200]
        return row
    w, h = img.width, img.height
    row.update(format=img.format_name, width=w, height=h, bpp=img.bpp, palette_size=len(img.palette),
               has_alpha_channel=int(img.alpha is not None),
               pow2=int(w & (w - 1) == 0 and h & (h - 1) == 0))
    row["palette_has_magenta"] = int(MAGENTA in img.palette) if img.palette else ""
    rgb = img.rgb
    n = w * h
    mag = 0
    near = 0
    mask = bytearray(n)
    for k in range(n):
        r, g, b = rgb[3 * k], rgb[3 * k + 1], rgb[3 * k + 2]
        if r == 255 and g == 0 and b == 255:
            mag += 1
            mask[k] = 1
        elif r >= 200 and g <= 60 and b >= 200:
            near += 1
    row["magenta_pixels"] = mag
    row["magenta_fraction"] = round(mag / n, 4)
    row["near_magenta_pixels"] = near
    if row["role"] == "main" and mag / n < 0.01:
        rh, rv = _edge_stats(rgb, w, h, None)
        if rh is not None:
            row["wrap_ratio_h"], row["wrap_ratio_v"] = rh, rv
            row["tileable_h"] = int(rh <= 1.5)
            row["tileable_v"] = int(rv <= 1.5)
    return row


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(assets.GAME_DATA))
    ap.add_argument("--out", default=str(assets.RUN_DIR / "inventory.csv"))
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    root = Path(a.root)
    rels = list(assets.iter_images(root))
    lower_set = {r.lower() for r in rels}
    race = assets.load_race_sets(root)

    workers = max(1, min(a.workers, 4))
    with ProcessPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(analyse, [(str(root), r) for r in rels], chunksize=32))

    # Companion maps (texbody.cpp:271-332) and duplicates
    sha_count = Counter(r["sha1"] for r in rows if r["sha1"])
    seq_groups = defaultdict(list)
    for r in rows:
        rel = r["path"]
        if r["sha1"]:
            r["dup_count"] = sha_count[r["sha1"]]
        if r["role"] == "main" and assets.is_transparent(rel):
            am, cm = assets.alpha_map_name(rel), assets.colour_map_name(rel)
            r["alpha_companion"] = am if am.lower() in lower_set else ""
            r["colour_companion"] = cm if cm.lower() in lower_set else ""
        leaf = rel.rsplit("/", 1)[-1].lower()
        if leaf in race and r["category"] == "model_texture":
            r["race_set"] = race[leaf]
        sk = assets.sequence_key(rel)
        if sk:
            seq_groups[sk[0]].append((sk[1], r))
    for key, members in seq_groups.items():
        if len(members) < 3:
            continue
        if all(m[1]["race_set"] for m in members):
            continue  # race variants, not an animation
        gid = f"{key[0]}/{key[1]}*{key[2]}"
        for idx, r in members:
            r["sequence_group"] = gid
            r["sequence_index"] = idx
            r["sequence_len"] = len(members)

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=FIELDS)
        wr.writeheader()
        wr.writerows(rows)

    summarise(rows, out)


def _bucket(w, h):
    m = max(int(w or 0), int(h or 0))
    for lim in (8, 16, 32, 64, 128, 256, 512):
        if m <= lim:
            return f"<={lim}"
    return ">512"


def summarise(rows, out):
    ok = [r for r in rows if not r["error"]]
    print(f"Wrote {out}  ({len(rows)} images, {len(rows) - len(ok)} decode errors)")
    print("\nBy category (all / runtime-used / main role / unique content):")
    cats = Counter(r["category"] for r in rows)
    for c in assets.CATEGORIES:
        sub = [r for r in rows if r["category"] == c]
        if not sub:
            continue
        used = [r for r in sub if r["runtime_used"] == 1]
        main = [r for r in used if r["role"] == "main"]
        uniq = len({r["sha1"] for r in used})
        print(f"  {c:14s} {cats[c]:5d}  used {len(used):5d}  main {len(main):5d}  unique {uniq:5d}")
    print("\nBy bit depth:", dict(sorted(Counter(r["bpp"] for r in ok).items(), key=lambda kv: int(kv[0]))))
    print("By format:", dict(Counter(r["format"] for r in ok).most_common()))
    print("By max dimension:", dict(sorted(Counter(_bucket(r["width"], r["height"]) for r in ok).items(),
                                         key=lambda kv: int(kv[0].strip("<=>")))))
    for c in ("model_texture", "terrain", "gui", "font", "cursor"):
        sub = [r for r in ok if r["category"] == c]
        if sub:
            print(f"  {c:14s} sizes:", dict(Counter(f"{r['width']}x{r['height']}" for r in sub).most_common(8)))
    npow2 = [r for r in ok if r["category"] in ("model_texture", "terrain") and r["pow2"] == 0]
    print(f"\n3D/terrain textures that are not power-of-two: {len(npow2)}"
          + (f" e.g. {[r['path'] for r in npow2[:5]]}" if npow2 else ""))
    keyed = [r for r in ok if int(r["magenta_pixels"] or 0) > 0]
    print(f"Images containing FF00FF pixels: {len(keyed)}  "
          f"(by category: {dict(Counter(r['category'] for r in keyed))})")
    near = [r for r in ok if int(r["near_magenta_pixels"] or 0) > 0]
    print(f"Images with near-magenta (not exact) pixels: {len(near)}")
    tr = [r for r in ok if r["transparent_name"] == 1 and r["role"] == "main"]
    print(f"Transparent-named mains (_t/_bt): {len(tr)}; with alpha companion: "
          f"{sum(1 for r in tr if r['alpha_companion'])}; with colour companion: "
          f"{sum(1 for r in tr if r['colour_companion'])}")
    print(f"Roles: {dict(Counter(r['role'] for r in rows))}")
    print(f"Files with a real alpha channel (32-bit): {sum(1 for r in ok if r['has_alpha_channel'] == 1)}")
    tile = [r for r in ok if r["tileable_h"] == 1 and r["tileable_v"] == 1]
    print(f"Likely tileable both ways: {len(tile)} (by category: {dict(Counter(r['category'] for r in tile))})")
    seq = {r["sequence_group"] for r in rows if r["sequence_group"]}
    print(f"Numbered sequences (>=3 frames, excl. race sets): {len(seq)} groups, "
          f"{sum(1 for r in rows if r['sequence_group'])} files")
    rs = {r["race_set"] for r in rows if r["race_set"]}
    print(f"Race texture sets from data/logos.dat: {len(rs)} sets, "
          f"{sum(1 for r in rows if r['race_set'])} files present")
    used_unique = len({r["sha1"] for r in rows if r["runtime_used"] == 1 and r["role"] != "x"})
    print(f"Unique runtime-used images (by content hash): {used_unique}")
    for r in rows:
        if r["error"]:
            print("  ERROR", r["path"], r["error"])


if __name__ == "__main__":
    main()
