#!/usr/bin/env python3
"""Full upscale run: every loadable 3D/terrain texture, one model per PR category plus per-texture picks.

    tools/upscale/python.sh tools/upscale/fullrun.py [--only CAT ...] [--dry-run] [--out .run/upscale/hd]

Reads the per-category model from tools/upscale/choices.json and per-texture picks from
tools/upscale/picks.json (both written by the playground), and the category manifest
(.run/upscale/categories.json, from categories.py). A texture's pick wins over its category's model;
"original"/"none" picks are kept original. Runs pipeline.py once per (category, model) into one HD
root, which is what MACH_HD_TEXTURES points at. Resumable: rerun after an
interruption; a category whose model changed is redone. Afterwards run
`audit.py check` and `stage.py`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402
import categories  # noqa: E402
import picks  # noqa: E402

CHOICES = HERE / "choices.json"
HD_ROOT = assets.RUN_DIR / "hd"


def load_choices(path: Path = CHOICES) -> dict:
    return json.loads(path.read_text())


def category_models(choices: dict, only=None, default=None) -> dict[str, str | None]:
    cats = only or list(categories.RUN_CATEGORIES)
    return {c: choices["categories"].get(c) or default for c in cats}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--choices", default=str(CHOICES))
    ap.add_argument("--manifest", default=str(categories.MANIFEST))
    ap.add_argument("--out", default=str(HD_ROOT))
    ap.add_argument("--only", action="append", choices=categories.RUN_CATEGORIES)
    ap.add_argument("--default-model", help="model for categories that choices.json leaves undecided")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    import pipeline  # needs numpy/Pillow

    choices = load_choices(Path(a.choices))
    plan = category_models(choices, a.only, a.default_model)
    man = categories.load(Path(a.manifest))["textures"]
    min_size = int(choices.get("min_size", 8))
    # (category, model) -> texture paths; a pick overrides the category model
    parts: dict[tuple[str, str], list[str]] = {}
    undecided: dict[str, int] = {}
    for rel, e in sorted(man.items()):
        cat = e["category"]
        if e["status"] != "loaded" or cat not in plan or categories.kept_reason(rel, e, min_size):
            continue
        model = picks.effective_model(rel, plan[cat])
        if not model:
            undecided[cat] = undecided.get(cat, 0) + 1
            continue
        parts.setdefault((cat, model), []).append(rel)
    if undecided:
        sys.exit("no model chosen for: " + ", ".join(f"{c} ({n} unpicked textures)" for c, n in undecided.items())
                 + ". Pick one per category in the playground (make upscale-playground) or pass --default-model NAME.")
    lists = Path(a.out).parent / "fullrun-lists"
    lists.mkdir(parents=True, exist_ok=True)
    status = 0
    for (cat, model), rels in parts.items():
        src = "category choice" if model == plan[cat] else "per-texture picks"
        print(f"\n=== {cat}: {model} ({len(rels)} textures, {src})")
        lst = lists / f"{cat}--{model}.txt"
        lst.write_text("\n".join(rels) + "\n")
        args = ["--model", model, "--texture-category", cat, "--category-manifest", a.manifest,
                "--paths-file", str(lst),
                "--scale", str(choices.get("scale", 4)), "--min-size", str(min_size),
                "--out", a.out, "--workers", str(a.workers)]
        if a.dry_run:
            args.append("--dry-run")
        rc = pipeline.main(args)
        status = status or rc
    return status


if __name__ == "__main__":
    sys.exit(main())
