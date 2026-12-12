#!/usr/bin/env python3
"""Category manifest: which PR each game bitmap belongs to (standard library only).

    python3 tools/upscale/categories.py [--out .run/upscale/categories.json]

Categories (one PR each), decided by what uses the texture (refs.py):
  terrain    every file under models/planet/<p>/texture4 (tiles, scenery, sky), plus a
             models/texture4 file referenced only by planet data
  machines   models.bin meshes of machines and their locomotion (models/{administ,aggresso,...,shared})
  buildings  models.bin meshes of buildings (factory, lab, mine, smelter, beacon, pod, garrison,
             missile emplacements, holograph) and building code (factory/hwlab/mine.cpp)
  weapons    weapon and projectile meshes (models/weapons, MachPhys*Weapon/Missile/Bolt...) and code
  effects    explosions, fire, smoke, splats, auras, shock waves, debris, demolition, trails
  shared     a model texture used by two or more of the above (rule below)
  misc       a preloaded model texture with no static reference found (still loadable: every
             file under models/texture4 is preloaded, so it is upscaled too)
  gui, cursor, font   DEFERRED: 2D surfaces need the logical-size engine change (phase 3);
             listed in the audit, never in the run.

Sharing rule: a texture belongs to exactly one category. Usage categories are collected from
every reference to its leaf name; race-set members (logos.dat) and animation-sequence frames
take the union of their group (transitively), so a set or sequence is never split across PRs. One usage
category -> that category; two or more -> "shared" (its own PR, reviewed against every user).
A texture with no reference inherits from its sequence group, else is "misc".

Not jobs: _a/_ba/_c/_bc companion maps (folded into their main texture's single PNG),
texture2 sets (unused low-memory fallback), planet files shadowed by a models/texture4 file
with the same leaf name (the engine never reads them).
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import assets  # noqa: E402
import engine  # noqa: E402
import refs as refsmod  # noqa: E402

RUN_CATEGORIES = ("terrain", "machines", "buildings", "weapons", "effects", "shared", "misc")
DEFERRED = ("gui", "cursor", "font")
USAGE = ("machines", "buildings", "weapons", "effects", "terrain")
MANIFEST = assets.RUN_DIR / "categories.json"

# Loadable textures deliberately left at their original resolution (besides <= min_size ones).
KEPT_ORIGINAL = {
    "models/texture4/static.bmp": "screen-space noise drawn by graduatedNoisePolygon (device.cpp:1422-1424) "
                                  "in 2D pixel units; upscaling would only change the grain",
}


def kept_reason(rel: str, e: dict, min_size: int) -> str | None:
    """Why a loaded texture gets no HD output, or None. Sizes are those of the file the engine
    decodes (the _bc map for _bt textures), see engine.loaded_file. Per-texture "original" and
    "none" picks from the playground (picks.py) count too."""
    if rel in KEPT_ORIGINAL:
        return KEPT_ORIGINAL[rel]
    if min_size and max(e["w"], e["h"]) <= min_size:
        return f"<= {min_size} px: flat colour, gains nothing"
    import picks  # "original" / "none" picks from the playground (picks.json)
    return picks.kept_reason(rel)


def build(root: Path = assets.GAME_DATA, inventory: Path = assets.RUN_DIR / "inventory.csv"):
    rows = {r["path"]: r for r in csv.DictReader(inventory.open())}
    refs, planets = refsmod.collect(root)
    model = engine.EngineModel(root, planets).build()

    # usage categories per models/texture4 file, from every reference that resolves to it
    usage: dict[str, set[str]] = defaultdict(set)
    evidence: dict[str, list[str]] = defaultdict(list)
    unresolved = []
    for leaf, lst in sorted(refs.by_leaf.items()):
        for source, cat, detail in lst:
            if cat == "":  # logos.dat membership only groups; it is not a use
                target = model.resolve_leaf(leaf)
                if target is None and not any(model.resolve_leaf(leaf, p) for p in planets):
                    unresolved.append({"leaf": leaf, "source": source, "detail": detail})
                continue
            planet = detail.split("/")[0] if cat == "terrain" else None
            target = model.resolve_leaf(leaf, planet)
            if target is None:
                unresolved.append({"leaf": leaf, "source": source, "detail": detail})
                continue
            usage[target].add(cat)
            if len(evidence[target]) < 6:
                evidence[target].append(f"{source}: {detail}")

    # group race sets and animation sequences so they are never split
    groups: dict[str, list[str]] = defaultdict(list)
    for rel in model.model_set:
        r = rows.get(rel, {})
        if r.get("race_set"):
            groups["race:" + r["race_set"]].append(rel)
        if r.get("sequence_group"):
            groups["seq:" + r["sequence_group"]].append(rel)
    group_of: dict[str, list[str]] = defaultdict(list)
    for g, members in groups.items():
        for m in members:
            group_of[m].append(g)

    def group_usage(rel):
        cats = set(usage.get(rel, ()))
        how = "reference" if cats else ""
        # transitive closure over race sets and sequences that share members
        seen, todo, members = set(), list(group_of.get(rel, ())), {rel}
        while todo:
            g = todo.pop()
            if g in seen:
                continue
            seen.add(g)
            for m in groups[g]:
                members.add(m)
                todo.extend(group_of.get(m, ()))
        gc = set().union(*(usage.get(m, set()) for m in members))
        if gc - cats:
            how = how or ("race set" if any(g.startswith("race:") for g in seen) else "sequence")
        return cats | gc, how

    entries = {}
    for rel, r in rows.items():
        e = {"source_category": r["category"], "role": r["role"], "w": int(r["width"] or 0),
             "h": int(r["height"] or 0)}
        if r["category"] in DEFERRED:
            e.update(category=r["category"], status="deferred",
                     reason="2D surface: needs the logical-size engine change (phase 3)")
        elif r["runtime_used"] != "1":
            e.update(category="terrain", status="excluded",
                     reason="texture2 low-memory fallback: the game loads texture4 (sdlapp.cpp:465-473)")
        elif r["role"] != "main":
            e.update(category="", status="companion",
                     reason="alpha/colour map: folded into its main texture's PNG")
        entries[rel] = e

    loads = {l.rel: l for l in model.loads}
    for rel, l in loads.items():
        e = entries.setdefault(rel, {"source_category": "?", "role": "main"})
        r = rows.get(rel)
        if r:
            lw, lh = engine.loaded_size(r, rows)
            if (lw, lh) != (e.get("w"), e.get("h")):
                e["named_size"] = f"{e.get('w')}x{e.get('h')}"
                e["loaded_file"] = engine.loaded_file(r)
            e["w"], e["h"] = lw, lh
        if rel in KEPT_ORIGINAL:
            e["kept_original"] = KEPT_ORIGINAL[rel]
        if rel.startswith("models/planet/"):
            p = rel.split("/")[2]
            sub = "sky" if any(f"{p}/sky" == ev.split(": ")[-1] for ev in evidence.get(rel, [])) else "surface"
            e.update(category="terrain", usage=["terrain"], planet=p, subset=sub)
        else:
            cats, how = group_usage(rel)
            cat = (next(iter(cats)) if len(cats) == 1 else "shared") if cats else "misc"
            e.update(category=cat, usage=sorted(cats), how=how or "no static reference (preloaded)")
        e["evidence"] = evidence.get(rel, [])
        e["groups"] = group_of.get(rel, [])
        if l.status == "shadowed":
            e.update(status="shadowed", reason=f"leaf name already loaded from {l.winner}", winner=l.winner)
        else:
            e["status"] = "loaded"

    # companions take the category of their main texture
    for rel, e in entries.items():
        if e.get("status") != "companion":
            continue
        main = None
        for suf_from, suf_to in (("_ba.bmp", "_bt.bmp"), ("_bc.bmp", "_bt.bmp"), ("_a.bmp", "_t.bmp"),
                                 ("_c.bmp", "_t.bmp")):
            if rel.lower().endswith(suf_from):
                main = rel[: -len(suf_from)] + suf_to
                break
        if main and main in entries and entries[main].get("status") in ("loaded", "shadowed"):
            e["category"], e["main"] = entries[main]["category"], main
        else:
            e.update(category="", status="orphan-companion",
                     reason="alpha/colour map without its _t/_bt main: never read (texbody.cpp:271-332)")

    for rel, e in entries.items():
        if "status" not in e:  # a bitmap outside every directory a texture set or search covers
            e.update(category="terrain" if rel.startswith("models/planet/") else "misc",
                     status="not-loadable",
                     reason="not under models/texture4 or models/planet/<p>/texture4: no texture "
                            "set or search path reaches it")

    counts = Counter((e["category"], e["status"]) for e in entries.values())
    return {
        "version": 1,
        "rule": __doc__.split("Sharing rule:")[1].split("Not jobs:")[0].strip(),
        "run_categories": RUN_CATEGORIES,
        "deferred_categories": DEFERRED,
        "planets": planets,
        "planets_without_texture4": model.planets_without_texture4,
        "unresolved_references": unresolved,
        "notes": refs.notes,
        "counts": {f"{c or '-'}/{s}": n for (c, s), n in sorted(counts.items())},
        "textures": dict(sorted(entries.items())),
    }


def load(path: Path = MANIFEST) -> dict:
    if not path.exists():
        sys.exit(f"{path} missing: run python3 tools/upscale/categories.py first")
    return json.loads(path.read_text())


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default=str(assets.GAME_DATA))
    ap.add_argument("--inventory", default=str(assets.RUN_DIR / "inventory.csv"))
    ap.add_argument("--out", default=str(MANIFEST))
    a = ap.parse_args(argv)
    m = build(Path(a.root), Path(a.inventory))
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(m, indent=1))
    loaded = Counter(e["category"] for e in m["textures"].values() if e["status"] == "loaded")
    print(f"wrote {out}")
    print("loaded textures by category:", dict(sorted(loaded.items())))
    other = Counter(e["status"] for e in m["textures"].values() if e["status"] != "loaded")
    print("not loaded as 3D textures:", dict(sorted(other.items())))
    print(f"unresolved references (absent from the original assets): {len(m['unresolved_references'])}")


if __name__ == "__main__":
    main()
