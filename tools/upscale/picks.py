#!/usr/bin/env python3
"""Per-texture model picks (tools/upscale/picks.json), standard library only.

The playground writes one pick per texture: a model name from models.json, "original" (keep the
original bitmap) or "none" (no model is good enough; keep the original and flag it for manual
work). Race sets, animation sequences and identical copies share one pick: a pick is written to every
member of the texture's group (transitive closure over logos.dat sets, numbered sequences, as
categories.py, and identical copies, see duplicates()).

Identical copies: loaded textures whose engine-rendered sources are byte-identical (the file itself, or
for _bt textures the _bc colour map plus the _ba alpha map) with the same transparency class and tiling
flags. This is exactly the pipeline's dedup key (pipeline.py: source files' SHA1 + tiling + mode/opaque;
it also hashes the _bt file itself, which never splits a group on the current data), so every copy gets
the same upscaled output. `--duplicates` writes .run/upscale/duplicates.json (members, planets, and a
full byte comparison of the sources per member).

The full run uses a texture's pick when there is one, else its category's model from choices.json.
"original" and "none" picks are kept-original textures (categories.kept_reason), so pipeline,
audit and stage agree.

    python3 tools/upscale/picks.py              wins per model per category, progress
    python3 tools/upscale/picks.py --json       the same as JSON
    python3 tools/upscale/picks.py --duplicates write .run/upscale/duplicates.json
    python3 tools/upscale/picks.py --spread     copy each pick to every member of its group (idempotent;
                                                the playground does this at start)

picks.json: {"version": 1, "picks": {"<source rel path>": {"model": M, "at": ISO time,
             "note": str, "picked_on": rel (only on the other members of a group)}}}
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402

# UPSCALE_PICKS points every tool at another picks file (export_hd.py: picks with fallbacks resolved)
PICKS = Path(os.environ.get("UPSCALE_PICKS") or HERE / "picks.json")
DUPLICATES = assets.RUN_DIR / "duplicates.json"
ORIGINAL = "original"
NONE = "none"
SPECIAL = {ORIGINAL: "keep the original bitmap", NONE: "no model is good: original kept, needs manual work"}

_cache: dict = {}


def load(path: Path = PICKS) -> dict[str, dict]:
    """rel path -> pick entry. Cached per file mtime."""
    try:
        mt = path.stat().st_mtime_ns
    except FileNotFoundError:
        return {}
    hit = _cache.get(path)
    if hit and hit[0] == mt:
        return hit[1]
    data = json.loads(path.read_text()).get("picks", {})
    _cache[path] = (mt, data)
    return data


def save(picks: dict[str, dict], path: Path = PICKS):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "picks": dict(sorted(picks.items()))}, indent=1) + "\n")
    tmp.replace(path)


def _rows(inventory: Path) -> dict[str, dict]:
    return {r["path"]: r for r in csv.DictReader(inventory.open())}


def _loaded(manifest: Path | None) -> dict[str, dict]:
    import categories
    man = categories.load(manifest or categories.MANIFEST)["textures"]
    return {rel: e for rel, e in man.items() if e["status"] == "loaded"}


def render_sources(row: dict) -> tuple[str, str]:
    """The files the engine decodes for a 3D/terrain texture (pipeline.source_plan): colour, alpha."""
    rel = row["path"]
    if assets.is_transparent(rel) and assets.is_bilinear(rel):
        return row.get("colour_companion") or rel, row.get("alpha_companion") or ""
    return rel, ""


def content_key(row: dict, rows: dict[str, dict]) -> tuple:
    """What the engine renders: SHA1 of the decoded colour and alpha sources, tiling, transparency."""
    c, a = render_sources(row)
    return (rows[c]["sha1"], rows[a]["sha1"] if a else "", row.get("tileable_h"), row.get("tileable_v"),
            assets.is_transparent(row["path"]))


def copies(manifest: Path | None = None, inventory: Path = assets.RUN_DIR / "inventory.csv") -> dict[str, list[str]]:
    """rel -> sorted identical copies (loaded textures only; every loaded texture, groups of 1 included)."""
    rows = _rows(inventory)
    by: dict[tuple, list[str]] = defaultdict(list)
    for rel in _loaded(manifest):
        by[content_key(rows[rel], rows)].append(rel)
    out: dict[str, list[str]] = {}
    for ms in by.values():
        ms = sorted(ms)
        for m in ms:
            out[m] = ms
    return out


def duplicates(manifest: Path | None = None, inventory: Path = assets.RUN_DIR / "inventory.csv",
               root: Path = assets.GAME_DATA) -> dict:
    """Groups of 2+ identical copies, each verified by a full byte comparison of every member's decoded
    sources against the first member's (SHA1 only finds the candidates)."""
    rows = _rows(inventory)
    man = _loaded(manifest)
    groups_out, seen = [], set()
    for rel, ms in sorted(copies(manifest, inventory).items()):
        if len(ms) < 2 or ms[0] in seen:
            continue
        seen.add(ms[0])
        ref = [(root / f).read_bytes() if f else b"" for f in render_sources(rows[ms[0]])]
        diff = [m for m in ms[1:] if [(root / f).read_bytes() if f else b"" for f in render_sources(rows[m])] != ref]
        c, a = render_sources(rows[ms[0]])
        groups_out.append({
            "leaf": ms[0].rsplit("/", 1)[-1], "members": ms,
            "planets": sorted({man[m].get("planet") or "models/texture4" for m in ms}),
            "categories": sorted({man[m]["category"] for m in ms}),
            "sources": [Path(c).name] + ([Path(a).name] if a else []),
            "transparent": assets.is_transparent(ms[0]),
            "verified_identical": not diff, "differs": diff})
    return {"version": 1,
            "rule": "same engine-rendered sources (file, or _bc colour + _ba alpha for _bt), byte for byte, "
                    "same transparency class and tiling flags: one upscaled output serves every member",
            "groups": len(groups_out), "files": sum(len(g["members"]) for g in groups_out),
            "all_verified": all(g["verified_identical"] for g in groups_out), "duplicates": groups_out}


def groups(inventory: Path = assets.RUN_DIR / "inventory.csv", manifest: Path | None = None,
           with_copies: bool = True) -> dict[str, list[str]]:
    """rel path -> sorted members of its pick group (only paths that have one): the transitive closure
    over race sets, sequences and (with_copies) identical copies."""
    raw: dict[str, list[str]] = defaultdict(list)
    for r in csv.DictReader(inventory.open()):
        if r.get("race_set"):
            raw["race:" + r["race_set"]].append(r["path"])
        if r.get("sequence_group"):
            raw["seq:" + r["sequence_group"]].append(r["path"])
    if with_copies:
        for rel, ms in copies(manifest, inventory).items():
            if len(ms) > 1 and rel == ms[0]:
                raw["copy:" + rel] = ms
    of: dict[str, list[str]] = defaultdict(list)
    for g, ms in raw.items():
        for m in ms:
            of[m].append(g)
    out: dict[str, list[str]] = {}
    for rel in of:
        if rel in out:
            continue
        seen, todo, members = set(), list(of[rel]), {rel}
        while todo:
            g = todo.pop()
            if g in seen:
                continue
            seen.add(g)
            for m in raw[g]:
                if m not in members:
                    members.add(m)
                    todo.extend(of.get(m, ()))
        ms = sorted(members)
        for m in ms:
            out[m] = ms
    return out


def spread(path: Path = PICKS, manifest: Path | None = None) -> list[str]:
    """Make every pick group consistent: members without a pick get the group's newest pick. Members
    that disagree are reported and left alone. Returns report lines."""
    picks = dict(load(path))
    loaded = _loaded(manifest)
    gs = groups(manifest=manifest)
    done, changed, report = set(), 0, []
    for rel in sorted(picks):
        ms = [m for m in gs.get(rel, [rel]) if m in loaded]
        if not ms or ms[0] in done:
            continue
        done.add(ms[0])
        have = {m: picks[m] for m in ms if m in picks}
        models = {e["model"] for e in have.values()}
        if len(models) > 1:
            report.append(f"conflict, left as is: group of {ms[0]} has picks " + ", ".join(sorted(models)))
            continue
        src_rel, src = max(have.items(), key=lambda kv: kv[1].get("at", ""))
        for m in ms:
            if m not in picks:
                picks[m] = {"model": src["model"], "at": src.get("at", ""), "note": src.get("note", ""),
                            "picked_on": src.get("picked_on", src_rel)}
                changed += 1
    # old format: drop the long "group" member lists (the group is recomputed from the data)
    for rel, e in picks.items():
        if "group" in e:
            e = dict(e)
            del e["group"]
            picks[rel] = e
            changed += 1
    if changed:
        save(picks, path)
    report.append(f"spread: {changed} entries written")
    return report


def set_pick(rel: str, model: str | None, note: str = "", members: list[str] | None = None,
             path: Path = PICKS) -> list[str]:
    """Write (or clear, model=None) the pick for rel and every member of its group. Returns the paths."""
    picks = dict(load(path))
    targets = members or [rel]
    now = dt.datetime.now().isoformat(timespec="seconds")
    for t in targets:
        if model is None:
            picks.pop(t, None)
        else:
            e = {"model": model, "at": now, "note": note}
            if t != rel:
                e["picked_on"] = rel
            picks[t] = e
    save(picks, path)
    return targets


def picked_model(rel: str, path: Path = PICKS) -> str | None:
    e = load(path).get(rel)
    return e["model"] if e else None


def kept_reason(rel: str, path: Path = PICKS) -> str | None:
    m = picked_model(rel, path)
    if m in SPECIAL:
        return f"picked '{m}' in the playground (picks.json): {SPECIAL[m]}"
    return None


def effective_model(rel: str, category_model: str | None, path: Path = PICKS) -> str | None:
    """The model the full run uses for rel: its pick if that is a model, else the category's."""
    m = picked_model(rel, path)
    if m and m not in SPECIAL:
        return m
    return category_model


def summary(manifest: Path | None = None, path: Path = PICKS) -> dict:
    """Per category: files picked/total, distinct pictures picked/total (identical copies count once),
    and wins per model (files)."""
    import categories
    man = categories.load(manifest or categories.MANIFEST)["textures"]
    picks = load(path)
    total = Counter(e["category"] for e in man.values() if e["status"] == "loaded")
    wins: dict[str, Counter] = defaultdict(Counter)
    for rel, p in picks.items():
        e = man.get(rel)
        if e and e["status"] == "loaded":
            wins[e["category"]][p["model"]] += 1
    pics: dict[str, set] = defaultdict(set)
    pics_picked: dict[str, set] = defaultdict(set)
    for rel, ms in copies(manifest).items():
        c = man[rel]["category"]
        pics[c].add(ms[0])
        if rel in picks:
            pics_picked[c].add(ms[0])
    return {c: {"picked": sum(wins[c].values()), "total": total[c],
                "pictures_picked": len(pics_picked[c]), "pictures": len(pics[c]),
                "wins": dict(wins[c].most_common())}
            for c in categories.RUN_CATEGORIES}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--duplicates", action="store_true", help=f"write {DUPLICATES}")
    ap.add_argument("--spread", action="store_true", help="copy each pick to every member of its group")
    a = ap.parse_args(argv)
    if a.duplicates:
        d = duplicates()
        DUPLICATES.write_text(json.dumps(d, indent=1) + "\n")
        print(f"wrote {DUPLICATES}: {d['groups']} groups of identical copies, {d['files']} files, "
              f"all verified byte-identical: {d['all_verified']}")
        return 0 if d["all_verified"] else 1
    if a.spread:
        print("\n".join(spread()))
        return 0
    s = summary()
    if a.json:
        print(json.dumps(s, indent=1))
        return 0
    print(f"picks.json: {sum(v['picked'] for v in s.values())} files picked, "
          f"{sum(v['pictures_picked'] for v in s.values())} distinct pictures (wins count files)")
    for c, v in s.items():
        wins = ", ".join(f"{m} {n}" for m, n in v["wins"].items()) or "-"
        print(f"  {c:10s} {v['pictures_picked']:4d}/{v['pictures']:<4d} pictures  "
              f"{v['picked']:4d}/{v['total']:<4d} files  {wins}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
