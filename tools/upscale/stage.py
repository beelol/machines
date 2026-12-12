#!/usr/bin/env python3
"""Stage a finished full run per PR category (standard library only).

    python3 tools/upscale/stage.py [--hd .run/upscale/hd] [--out .run/upscale/staged] [--only CAT ...]
                                   [--link] [--allow-missing]

For each run category it creates <out>/<category>/ holding:
  hd/<path>.png   that category's outputs at the exact paths MACH_HD_TEXTURES looks up, so the
                  directory is itself a working HD root:  MACH_HD_TEXTURES=<out>/<category>/hd
  MANIFEST.json   per texture: source path and SHA1 (identifies the original, never contains it),
                  output SHA256, size, model and pipeline settings, plus the category rule
It copies from the HD root (hard-links with --link: faster, but then editing a staged file in place
also changes the HD root) and never touches git.

Upscaled images are derivatives of copyrighted, git-ignored game assets. Where they are committed
(this repo, Git LFS, or a separate private asset repo) is an open decision; every option works
with this layout: copy or `git add` one category's hd/ tree, or point a submodule/LFS path at it.
Before staging, `audit.py check` must report zero gaps; stage.py refuses missing outputs unless
--allow-missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402
import categories  # noqa: E402
import engine  # noqa: E402


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hd", default=str(assets.RUN_DIR / "hd"))
    ap.add_argument("--out", default=str(assets.RUN_DIR / "staged"))
    ap.add_argument("--manifest", default=str(categories.MANIFEST))
    ap.add_argument("--inventory", default=str(assets.RUN_DIR / "inventory.csv"))
    ap.add_argument("--only", action="append", choices=categories.RUN_CATEGORIES)
    ap.add_argument("--link", action="store_true",
                    help="hard-link instead of copying (shares inodes with the HD root; falls back to copy)")
    ap.add_argument("--allow-missing", action="store_true")
    a = ap.parse_args(argv)

    import csv
    rows = {r["path"]: r for r in csv.DictReader(open(a.inventory))}
    man = categories.load(Path(a.manifest))
    hd, out = Path(a.hd), Path(a.out)
    run_entries = {}
    pm = hd / "manifest.json"
    if pm.exists():
        run_entries = json.loads(pm.read_text()).get("entries", {})
    if out.resolve() == hd.resolve() or hd.resolve() in out.resolve().parents:
        sys.exit("--out must not be inside the HD root")

    min_size = int(json.loads((HERE / "choices.json").read_text()).get("min_size", 8))
    status = 0
    for cat in a.only or categories.RUN_CATEGORIES:
        textures = {rel: e for rel, e in man["textures"].items() if e["category"] == cat and e["status"] == "loaded"}
        dst_root = out / cat
        if dst_root.exists():
            shutil.rmtree(dst_root)
        items, missing, kept = [], [], 0
        for rel, e in sorted(textures.items()):
            o = engine.output_rel(rel)
            src = hd / o
            if not src.exists():
                ent = run_entries.get(rel)
                if ent is None and categories.kept_reason(rel, e, min_size):
                    kept += 1  # kept original by design (min_size, KEPT_ORIGINAL); the hook falls back
                    continue
                missing.append(rel)
                continue
            dst = dst_root / "hd" / o
            dst.parent.mkdir(parents=True, exist_ok=True)
            if a.link:
                try:
                    os.link(src, dst)
                except OSError:
                    shutil.copy2(src, dst)
            else:
                shutil.copy2(src, dst)
            ent = run_entries.get(rel, {})
            items.append({"source": rel, "source_sha1": rows.get(rel, {}).get("sha1"), "output": o,
                          "output_sha256": sha256(dst), "bytes": dst.stat().st_size,
                          "model": ent.get("model"), "backend": ent.get("backend"), "scale": ent.get("scale"),
                          "pipeline": ent.get("pipeline"), "copied_from": ent.get("copied_from")})
        if missing and not a.allow_missing:
            print(f"{cat}: {len(missing)} outputs missing (e.g. {missing[:3]}); run fullrun.py and "
                  f"audit.py check first, or pass --allow-missing", file=sys.stderr)
            status = 1
        dst_root.mkdir(parents=True, exist_ok=True)
        (dst_root / "MANIFEST.json").write_text(json.dumps({
            "category": cat, "rule": man["rule"], "hd_root": "hd",
            "usage": "MACH_HD_TEXTURES=<this dir>/hd  (outputs mirror the asset tree, lower case, .png)",
            "licence_notice": "Derived from the copyrighted Machines game assets; not covered by the "
                              "code licence. Destination (repo / Git LFS / separate asset repo) undecided.",
            "kept_original": kept, "missing": missing, "textures": items}, indent=1))
        total = sum(i["bytes"] for i in items)
        print(f"{cat:10s} {len(items):5d} files  {total / 1e6:8.1f} MB  kept original {kept}  "
              f"missing {len(missing)}  -> {dst_root}")
    return status


if __name__ == "__main__":
    sys.exit(main())
