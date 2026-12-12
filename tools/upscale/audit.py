#!/usr/bin/env python3
"""Coverage audit: does the full run produce a replacement for every texture the game can load,
and will the MACH_HD_TEXTURES hook pick each one up?

    tools/upscale/python.sh tools/upscale/audit.py plan  [--json R]   before the run (no backends run)
    tools/upscale/python.sh tools/upscale/audit.py check [--json R]   after the run (outputs + verify.py)

1. Loadable set, as the engine builds it (engine.py): the models/texture4 preload set and every
   planet's texture4 preload set, with leaf-name sharing (first wins, case-insensitive).
2. Every reference (refs.py: models.bin, planet .psb/.x/.lod/.agt, code literals, parmdata trails,
   logos.dat race sets) must resolve to a loaded texture; also under TEX_NOPRELOAD, which must
   pick the same file. Anything else is listed with its explanation.
3. Checks: _t/_bt companions (_c/_bc, _a/_ba present, same size), race sets complete, animation
   sequences without holes, fire/smoke/exp directories, case-only name differences.
4. Jobs: every loaded texture -> exactly one category, model and output path; excluded ones
   (<= min_size px) carry the reason and must have no output so the hook falls back. Scaled size
   must be a power of two <= 2048. The audit also runs pipeline.select_rows per category and
   requires the union to equal the planned set with no overlap.
5. Hook: engine.relative_override (Python mirror) for every loaded texture, under MACH_ROOT set
   and unset, plus every TEX_NOPRELOAD lookup as spelled in the data; the C++ rule
   (src/libdev/render/hdtex.cpp via hdtex_check.cpp) is compiled and must agree on every path.

Exit status 0 only when there are zero unexplained gaps.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402
import categories  # noqa: E402
import engine  # noqa: E402
import models as modelreg  # noqa: E402
import picks as pickmod  # noqa: E402
import refs as refsmod  # noqa: E402

REPO = assets.REPO
CHECK_BIN = assets.RUN_DIR / "hdtex-check"


class Report:
    def __init__(self):
        self.gaps: list[dict] = []          # unexplained: must be empty
        self.explained: dict[str, list] = defaultdict(list)
        self.info: dict[str, object] = {}

    def gap(self, kind, **kw):
        self.gaps.append({"kind": kind, **kw})

    def explain(self, kind, reason, item):
        self.explained[kind].append({"reason": reason, **item})


def pow2(n: int) -> bool:
    return n > 0 and n & (n - 1) == 0


def build_cxx() -> Path | None:
    src = [HERE / "hdtex_check.cpp", REPO / "src/libdev/render/hdtex.cpp"]
    cxx = shutil.which("c++") or shutil.which("clang++")
    if not cxx:
        return None
    if CHECK_BIN.exists() and all(CHECK_BIN.stat().st_mtime > s.stat().st_mtime for s in src):
        return CHECK_BIN
    CHECK_BIN.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([cxx, "-std=c++11", "-O1", "-I", str(REPO / "include/libdev"), *map(str, src),
                    "-o", str(CHECK_BIN)], check=True)
    return CHECK_BIN


def cxx_rule(triples: list[tuple[str, str, str]]) -> list[str] | None:
    exe = build_cxx()
    if not exe:
        return None
    data = "".join(f"{p}\t{r}\t{c}\n" for p, r, c in triples)
    out = subprocess.run([str(exe)], input=data, capture_output=True, text=True, check=True).stdout
    return out.split("\n")[: len(triples)]


def hook_edge_cases(rep: Report):
    """Run the engine wrapper (hdtex_check --resolve: env parsing, canonicalisation, file probe)
    on a scratch asset tree with relative/'..'/symlinked MACH_ROOT and relative MACH_HD_TEXTURES."""
    import tempfile
    exe = build_cxx()
    if not exe:
        rep.gap("cxx-check-unavailable", note="hook edge cases not run")
        return
    with tempfile.TemporaryDirectory() as td:
        base = Path(os.path.realpath(td))
        (base / "assets/models/texture4").mkdir(parents=True)
        (base / "assets/models/texture4/a_t.bmp").write_bytes(b"BM")
        (base / "hd/models/texture4").mkdir(parents=True)
        png = base / "hd/models/texture4/a_t.png"
        png.write_bytes(b"png")
        (base / "link").symlink_to(base / "assets")
        # an asset root with its own default "hd" folder (what `make hd` installs)
        (base / "withhd/models/texture4").mkdir(parents=True)
        (base / "withhd/models/texture4/a_t.bmp").write_bytes(b"BM")
        (base / "withhd/hd/models/texture4").mkdir(parents=True)
        (base / "withhd/hd/models/texture4/a_t.png").write_bytes(b"png")
        W = str(base / "withhd")
        A, H = str(base / "assets"), str(base / "hd")
        rel = "models/texture4/a_t.bmp"
        hit = str(png)
        cases = [  # (label, env, texture path as the game passes it, expected)
            ("absolute root", {"MACH_ROOT": A, "MACH_HD_TEXTURES": H}, f"{A}/{rel}", hit),
            ("root lower-cased by the game", {"MACH_ROOT": A, "MACH_HD_TEXTURES": H}, f"{A}/{rel}".lower(), hit),
            ("MACH_ROOT=.", {"MACH_ROOT": ".", "MACH_HD_TEXTURES": H}, f"./{rel}", hit),
            ("MACH_ROOT unset, relative path", {"MACH_HD_TEXTURES": H}, rel, hit),
            ("relative MACH_ROOT ../assets", {"MACH_ROOT": "../assets", "MACH_HD_TEXTURES": H},
             f"../assets/{rel}", hit),
            ("MACH_ROOT with ..", {"MACH_ROOT": f"{H}/../assets", "MACH_HD_TEXTURES": H},
             f"{H}/../assets/{rel}", hit),
            ("relative MACH_HD_TEXTURES ../hd", {"MACH_ROOT": A, "MACH_HD_TEXTURES": "../hd"}, f"{A}/{rel}", hit),
            ("MACH_HD_TEXTURES with trailing slash", {"MACH_ROOT": A, "MACH_HD_TEXTURES": H + "/"}, f"{A}/{rel}", hit),
            ("symlinked MACH_ROOT", {"MACH_ROOT": str(base / "link"), "MACH_HD_TEXTURES": H},
             f"{base}/link/{rel}", hit),
            ("symlinked MACH_ROOT, real texture path", {"MACH_ROOT": str(base / "link"), "MACH_HD_TEXTURES": H},
             f"{A}/{rel}", hit),
            ("texture outside the root", {"MACH_ROOT": A, "MACH_HD_TEXTURES": H}, "/elsewhere/x.bmp", "-"),
            ("missing HD dir", {"MACH_ROOT": A, "MACH_HD_TEXTURES": str(base / "nope")}, f"{A}/{rel}", "-"),
            ("unset, no hd folder in the root", {"MACH_ROOT": A}, f"{A}/{rel}", "-"),
            ("unset, default <MACH_ROOT>/hd", {"MACH_ROOT": W}, f"{W}/{rel}", f"{W}/hd/{rel[:-4]}.png"),
            ("MACH_HD_TEXTURES=off beats the default", {"MACH_ROOT": W, "MACH_HD_TEXTURES": "off"}, f"{W}/{rel}", "-"),
        ]
        results = []
        for label, env, path, want in cases:
            e = {k: v for k, v in os.environ.items() if not k.startswith("MACH_")}
            e.update(env)
            p = subprocess.run([str(exe), "--resolve"], input=path + "\n", capture_output=True, text=True,
                               cwd=A, env=e)
            got = p.stdout.strip()
            ok = os.path.realpath(got) == os.path.realpath(want) if want != "-" else got == "-"
            summary = [l for l in p.stderr.splitlines() if l.startswith("[HDTEX] enabled")]
            warn = [l for l in p.stderr.splitlines() if "warning" in l]
            if env.get("MACH_HD_TEXTURES", "off") != "off" and not summary:
                ok = False
            if label == "missing HD dir" and not warn:
                ok = False
            if label == "unset" and p.stderr.strip():
                ok = False
            results.append({"case": label, "ok": ok, "got": got})
            if not ok:
                rep.gap("hook-edge-case", case=label, got=got, want=want, stderr=p.stderr[-300:])
        rep.info["hook_edge_cases"] = {"cases": len(results), "failing": sum(1 for r in results if not r["ok"])}


def audit(a) -> tuple[Report, dict]:
    rep = Report()
    root = Path(a.root).resolve()
    rows = {r["path"]: r for r in csv.DictReader(open(a.inventory))}
    man = categories.build(root, Path(a.inventory))
    tex = man["textures"]
    saved = Path(a.manifest)
    if saved.exists():
        old = json.loads(saved.read_text())["textures"]
        stale = [k for k in tex if old.get(k, {}).get("category") != tex[k]["category"]
                 or old.get(k, {}).get("status") != tex[k]["status"]]
        if stale:
            rep.gap("stale-category-manifest", count=len(stale), example=stale[:5],
                    fix="rerun python3 tools/upscale/categories.py")
    else:
        rep.gap("missing-category-manifest", path=str(saved), fix="run python3 tools/upscale/categories.py")

    refs, planets = refsmod.collect(root)
    model = engine.EngineModel(root, planets).build()
    choices = json.loads(Path(a.choices).read_text())
    scale = int(choices.get("scale", 4))
    min_size = int(choices.get("min_size", 8))

    # ---------------------------------------------------------------- 1. loadable set
    loaded = [l for l in model.loads if l.status == "loaded"]
    rep.info["texture_sets"] = {"models/texture4": len(model.model_set),
                                "planets": len(model.planet_sets),
                                "planet files": sum(len(v) for v in model.planet_sets.values())}
    for l in model.loads:
        if l.status == "shadowed":
            same = rows.get(l.rel, {}).get("sha1") == rows.get(l.winner, {}).get("sha1")
            rep.explain("shadowed (never read)",
                        f"same leaf already loaded from {l.winner} (first wins, surfmgri.cpp:92-93); "
                        + ("identical content" if same else "different content: the original game shows the winner too"),
                        {"path": l.rel})
    for p in model.planets_without_texture4:
        rep.gap("planet-without-texture4", planet=p)
    model_leaf_dups = Counter(r.rsplit("/", 1)[-1].lower() for r in model.model_set)
    for leaf, n in model_leaf_dups.items():
        if n > 1:
            rep.gap("order-dependent-collision", leaf=leaf, note="two models/texture4 files share a leaf; "
                    "which wins depends on readdir order")
    for p, files in model.planet_sets.items():
        c = Counter(r.rsplit("/", 1)[-1].lower() for r in files)
        for leaf, n in c.items():
            if n > 1:
                rep.gap("order-dependent-collision", leaf=leaf, planet=p)

    # every inventory bitmap is accounted for
    for rel, e in tex.items():
        st = e["status"]
        if st in ("deferred", "excluded", "companion", "orphan-companion", "not-loadable"):
            rep.explain(f"not a 3D texture job: {st}", e.get("reason", ""), {"path": rel})
        elif st not in ("loaded", "shadowed"):
            rep.gap("unclassified", path=rel, status=st)

    # ---------------------------------------------------------------- 2. references
    nref = 0
    case_spellings = 0
    mode_diffs = []
    for leaf, lst in sorted(refs.by_leaf.items()):
        spellings = refs.spelling[leaf]
        for source, cat, detail in lst:
            nref += 1
            planet = detail.split("/")[0] if cat == "terrain" else None
            if cat == "" and source == "data/logos.dat":
                target = model.resolve_leaf(leaf)
                if target is None:
                    rep.explain("race-set variant absent", "logos.dat names a set member that is not in the "
                                "assets; the original game cannot load it either", {"leaf": leaf, "set": detail})
                continue
            target = model.resolve_leaf(leaf, planet)
            noload = model.resolve_leaf_noload(leaf, planet)
            if target is None:
                if noload is None:
                    rep.explain("reference to a texture absent from the assets",
                                "no such file anywhere the engine looks; the original game cannot load it either",
                                {"leaf": leaf, "source": source, "detail": detail})
                else:
                    rep.gap("resolves-only-without-preload", leaf=leaf, source=source, file=noload)
                continue
            if noload is not None and noload.lower() != target.lower():
                mode_diffs.append({"leaf": leaf, "preload": target, "noload": noload})
            if any(s != s.lower() for s in spellings):
                case_spellings += 1
    for d in {json.dumps(x, sort_keys=True) for x in mode_diffs}:
        d = json.loads(d)
        same = rows.get(d["preload"], {}).get("sha1") == rows.get(d["noload"], {}).get("sha1")
        if same:
            rep.explain("TEX_NOPRELOAD picks an identical copy", "same content, so the same HD image", d)
        else:
            rep.gap("preload-vs-noload-mismatch", **d)
    rep.info["references"] = {"total": nref, "distinct_leaves": len(refs.by_leaf),
                              "with_mixed_case_spelling": sum(1 for v in refs.spelling.values()
                                                              if any(s != s.lower() for s in v))}

    # ---------------------------------------------------------------- 3. structure checks
    lower_disk = defaultdict(list)
    for rel in rows:
        lower_disk[rel.lower()].append(rel)
    for k, v in lower_disk.items():
        if len(v) > 1:
            rep.gap("case-only-duplicate-files", files=v)
    for l in loaded:
        r = rows.get(l.rel)
        if r is None:
            rep.gap("loaded-but-not-in-inventory", path=l.rel, fix="rerun python3 tools/upscale/inventory.py")
            continue
        if assets.is_transparent(l.rel):
            am, cm = r.get("alpha_companion"), r.get("colour_companion")
            bil = assets.is_bilinear(l.rel)
            if bil and am and cm:
                ra, rc = rows.get(am), rows.get(cm)
                if (ra["width"], ra["height"]) != (rc["width"], rc["height"]):
                    rep.gap("companion-size-mismatch", path=l.rel, alpha=am, colour=cm)
            elif bil and am and not cm:
                ra = rows[am]
                if (ra["width"], ra["height"]) != (r["width"], r["height"]):
                    rep.gap("companion-size-mismatch", path=l.rel, alpha=am)
            if not bil and am:
                rep.explain("_t alpha map unused", "non-bilinear _t textures are colour-keyed; the engine "
                            "ignores the _a map (texbody.cpp:304-305), and so does the pipeline", {"path": l.rel})
    race = assets.load_race_sets(root)
    sets = defaultdict(list)
    for leaf, sid in race.items():
        sets[sid].append(leaf)
    complete = sum(1 for sid, ls in sets.items() if all(model.resolve_leaf(x) for x in ls))
    rep.info["race_sets"] = {"sets": len(sets), "complete": complete}
    split = []
    for sid, ls in sets.items():
        cats = {tex.get(model.resolve_leaf(x) or "", {}).get("category") for x in ls if model.resolve_leaf(x)}
        if len(cats) > 1:
            split.append(sid)
    for sid in split:
        rep.gap("race-set-split-across-categories", set=sid)
    seqs = defaultdict(list)
    for l in loaded:
        g = rows.get(l.rel, {}).get("sequence_group")
        if g:
            seqs[g].append(int(rows[l.rel]["sequence_index"]))
    holes = {g: sorted(set(range(min(v), max(v) + 1)) - set(v)) for g, v in seqs.items()}
    rep.info["sequences"] = {"groups": len(seqs), "with_missing_frames": {g: h for g, h in holes.items() if h}}
    seq_cats = defaultdict(set)
    for l in loaded:
        g = rows.get(l.rel, {}).get("sequence_group")
        if g and not l.rel.startswith("models/planet/"):
            seq_cats[g].add(tex[l.rel]["category"])
    for g, cs in seq_cats.items():
        if len(cs) > 1:
            rep.gap("sequence-split-across-categories", group=g, categories=sorted(cs))
    rep.info["effect_dirs"] = {d: (root / d).is_dir() for d in engine.NOPRELOAD_MODEL_DIRS[1:]}
    if not (root / "models/texture4/exp").is_dir():
        rep.explain("search directory absent", "models/texture4/exp is in the TEX_NOPRELOAD search list "
                    "(sdlapp.cpp:493) but not in the assets; explosion frames live in models/texture4",
                    {"dir": "models/texture4/exp"})

    # ---------------------------------------------------------------- 4. jobs
    chosen = choices.get("categories", {})
    expected: dict[str, dict] = {}      # output rel -> job
    excluded = []
    for l in loaded:
        e = tex[l.rel]
        cat = e["category"]
        if cat not in categories.RUN_CATEGORIES:
            rep.gap("loaded-texture-without-run-category", path=l.rel, category=cat)
            continue
        w, h = e["w"], e["h"]  # of the file the engine decodes (_bc for _bt), see categories.py
        why = categories.kept_reason(l.rel, e, min_size)
        if why:
            excluded.append(l.rel)
            rep.explain(f"kept original: {why}", "no output is written, so the hook finds no file and "
                        "loads the original bitmap", {"path": l.rel})
            continue
        if not (pow2(w) and pow2(h)):
            rep.gap("source-not-power-of-two", path=l.rel, size=f"{w}x{h}")
        ow, oh = w * scale, h * scale
        if not (pow2(ow) and pow2(oh)) or max(ow, oh) > 2048:
            rep.gap("scaled-size-rejected-by-engine", path=l.rel, size=f"{ow}x{oh}")
        out = engine.output_rel(l.rel)
        if out in expected:
            rep.gap("duplicate-output-path", path=l.rel, other=expected[out]["src"])
        r = rows[l.rel]
        plan_inputs = (r["sha1"], r.get("alpha_companion"), r.get("colour_companion"))
        expected[out] = {"src": l.rel, "category": cat, "model": pickmod.effective_model(l.rel, chosen.get(cat)),
                         "w": w, "h": h,
                         "dedup": (rows[r["colour_companion"]]["sha1"] if r.get("colour_companion") and
                                   assets.is_bilinear(l.rel) else r["sha1"],
                                   rows[r["alpha_companion"]]["sha1"] if r.get("alpha_companion") and
                                   assets.is_bilinear(l.rel) else "", r["tileable_h"], r["tileable_v"],
                                   assets.is_transparent(l.rel)),
                         "inputs": plan_inputs}

    # the pipeline's own selection must reproduce exactly this job set
    try:
        import pipeline
        sel_owner: dict[str, str] = {}
        for cat in categories.RUN_CATEGORIES:
            ns = SimpleNamespace(texture_category=[cat], category_manifest=a.manifest_for_pipeline,
                                 min_size=min_size, paths_file=None)
            for r in pipeline.select_rows(Path(a.inventory), ns):
                out = engine.output_rel(r["path"])
                if out in sel_owner:
                    rep.gap("pipeline-selects-twice", path=r["path"], categories=[sel_owner[out], cat])
                sel_owner[out] = cat
        for out, j in expected.items():
            if sel_owner.get(out) != j["category"]:
                rep.gap("pipeline-selection-mismatch", path=j["src"], planned=j["category"],
                        pipeline=sel_owner.get(out))
        for out in set(sel_owner) - set(expected):
            rep.gap("pipeline-selects-unplanned", output=out)
    except ImportError as exc:
        rep.gap("pipeline-not-importable", error=str(exc), fix="run audit.py with tools/upscale/python.sh")

    # ---------------------------------------------------------------- 5. hook simulation
    mach_root = str(root)
    triples, want = [], []
    for l in model.loads:
        winner = l.winner if l.status == "shadowed" else l.rel
        for mr in (mach_root, mach_root + "/"):
            triples.append((engine.engine_name(l.rel, mr), mr, mach_root))
            want.append(engine.output_rel(l.rel))
        # the game passes the root lower-cased ("/users/..."): seen in hook-test.sh logs
        triples.append((engine.engine_name(l.rel, mach_root).lower(), mach_root, mach_root))
        want.append(engine.output_rel(l.rel))
        triples.append((l.rel, "", mach_root))            # MACH_ROOT unset, run from the asset dir
        want.append(engine.output_rel(l.rel))
        triples.append(("./" + l.rel, "", mach_root))
        want.append(engine.output_rel(l.rel))
        # relative MACH_ROOT and a MACH_ROOT with ".." in it
        parent, name = os.path.split(mach_root)
        triples.append((f"../{name}/{l.rel}", f"../{name}", mach_root))
        want.append(engine.output_rel(l.rel))
        triples.append((f"{parent}/x/../{name}/{l.rel}", f"{parent}/x/../{name}", mach_root))
        want.append(engine.output_rel(l.rel))
        _ = winner
    # TEX_NOPRELOAD: "<root>/<search dir>/<leaf as spelled in the data>"; the file it opens is
    # the case-insensitive match, whose output must be the hook's answer
    for leaf, spellings in refs.spelling.items():
        for sp in spellings:
            for planet in [None] + planets:
                f = model.resolve_leaf_noload(sp, planet)
                if f is None or "/" not in f:
                    continue
                d = f.rsplit("/", 1)[0]
                triples.append((f"{mach_root}/{d}/{sp}", mach_root, mach_root))
                want.append(engine.output_rel(f))
                if planet is None:
                    break
    py = [engine.relative_override(*t) for t in triples]
    py_bad = [(t, p, w) for t, p, w in zip(triples, py, want) if p != w]
    for t, p, w in py_bad[:50]:
        rep.gap("hook-python-mismatch", path=t[0], got=p, want=w)
    cx = cxx_rule(triples)
    if cx is None:
        rep.gap("cxx-check-unavailable", note="no c++ compiler; C++ rule not compared")
        cxx_bad = None
    else:
        cxx_bad = [(t, c, p) for t, c, p in zip(triples, cx, py) if c != p]
        for t, c, p in cxx_bad[:50]:
            rep.gap("hook-cxx-vs-python-mismatch", path=t[0], cxx=c, python=p)
    rep.info["hook_simulation"] = {"paths": len(triples), "python_mismatches": len(py_bad),
                                   "cxx_mismatches": None if cxx_bad is None else len(cxx_bad),
                                   "cxx_checker": str(CHECK_BIN) if cx is not None else None}

    hook_edge_cases(rep)

    # ---------------------------------------------------------------- summary
    by_cat = defaultdict(lambda: Counter())
    for out, j in expected.items():
        by_cat[j["category"]]["textures"] += 1
    for l in loaded:
        if l.rel in excluded:
            by_cat[tex[l.rel]["category"]]["kept_original"] += 1
    uniq = defaultdict(set)
    for out, j in expected.items():
        uniq[j["category"]].add(j["dedup"])
    for c in by_cat:
        by_cat[c]["unique_jobs"] = len(uniq[c])
    plan = {"loadable": len(loaded), "covered": len(expected), "kept_original": len(excluded),
            "shadowed": sum(1 for l in model.loads if l.status == "shadowed"),
            "categories": {c: dict(by_cat[c]) | {"model": chosen.get(c)} for c in categories.RUN_CATEGORIES},
            "deferred": dict(Counter(e["category"] for e in tex.values() if e["status"] == "deferred"))}
    # identical copies (picks.copies, the playground's grouping) must be exactly the dedup key's groups
    dk = defaultdict(set)
    for out, j in expected.items():
        dk[j["dedup"]].add(j["src"])
    cp = pickmod.copies(Path(a.manifest), Path(a.inventory))
    for out, j in expected.items():
        mine = {m for m in cp.get(j["src"], [j["src"]]) if m not in excluded}
        if mine != dk[j["dedup"]]:
            rep.gap("copies-differ-from-dedup-key", path=j["src"], copies=sorted(mine), dedup=sorted(dk[j["dedup"]]))
    # a pick must reach every identical copy, race-set member and sequence frame
    pk = pickmod.load()
    for rel, ms in pickmod.groups(Path(a.inventory), Path(a.manifest)).items():
        if rel != ms[0]:
            continue
        got = {pk[m]["model"] if m in pk else None for m in ms if m in tex and tex[m]["status"] == "loaded"}
        if len(got) > 1:
            rep.gap("pick-not-applied-to-whole-group", path=rel, picks=sorted(map(str, got)), members=len(ms))
    if len(expected) + len(excluded) != len(loaded):
        rep.gap("coverage-arithmetic", loadable=len(loaded), covered=len(expected), excluded=len(excluded))
    return rep, {"plan": plan, "expected": expected, "excluded": excluded, "rows": rows, "scale": scale}


def estimates(ctx: dict, measured_bpp: float | None):
    regs = {m["name"]: m for m in modelreg.registry()["models"]}
    scale = ctx["scale"]
    secs, disk = Counter(), Counter()
    seen = set()
    for out, j in ctx["expected"].items():
        ow, oh = j["w"] * scale, j["h"] * scale
        disk[j["category"]] += ow * oh * (measured_bpp or 1.6)
        key = (j["category"], j["dedup"])
        if key in seen:
            continue
        seen.add(key)
        m = regs.get(j["model"] or "", {})
        pad_px = (j["w"] + 16) * (j["h"] + 16)
        secs[j["category"]] += pad_px / 1e6 * m.get("est_s_per_input_mpx", 25) + 0.05
    return secs, disk


def measured_bytes_per_px(run_dirs: list[Path]) -> float | None:
    tot_b = tot_px = 0
    try:
        from PIL import Image
    except ImportError:
        return None
    for d in run_dirs:
        for p in list(d.rglob("*.png"))[:400]:
            try:
                with Image.open(p) as im:
                    tot_px += im.width * im.height
            except (OSError, SyntaxError, ValueError):
                continue  # reported by check_outputs
            tot_b += p.stat().st_size
    return tot_b / tot_px if tot_px else None


def check_outputs(rep: Report, ctx: dict, out_root: Path, run_verify: bool, root: Path, inventory: str):
    expected = ctx["expected"]
    present = {p.relative_to(out_root).as_posix() for p in out_root.rglob("*.png")} if out_root.is_dir() else set()
    missing = sorted(set(expected) - present)
    orphans = sorted(present - set(expected))
    for m in missing:
        rep.gap("missing-output", output=m, source=expected[m]["src"])
    excluded_outputs = {engine.output_rel(x) for x in ctx["excluded"]}
    for o in orphans:
        if o in excluded_outputs:
            rep.gap("output-for-kept-original-texture", output=o,
                    note="the hook would load it; delete it or lower min_size")
        else:
            rep.gap("orphan-output", output=o, note="no loadable texture maps to it")
    man = out_root / "manifest.json"
    entries = json.loads(man.read_text()).get("entries", {}) if man.exists() else {}
    wrong_model = [j["src"] for o, j in expected.items()
                   if o in present and j["model"] and entries.get(j["src"], {}).get("model") != j["model"]]
    for s in wrong_model:
        rep.gap("output-from-other-model", source=s, manifest_model=entries.get(s, {}).get("model"))
    # Every present output must decode, and an output for an opaque (non _t/_bt) name must be
    # fully opaque: the hook keeps alpha_ name-based, so such alpha would be drawn as colour.
    unreadable = opaque_alpha = 0
    try:
        from PIL import Image
    except ImportError:
        Image = None
        rep.gap("pil-unavailable", note="outputs not decoded; run with tools/upscale/python.sh")
    for o in sorted(present & set(expected)) if Image else ():
        try:
            with Image.open(out_root / o) as im:
                im.load()
                amin = im.getextrema()[3][0] if im.mode == "RGBA" else (
                    im.convert("RGBA").getextrema()[3][0] if "transparency" in im.info or im.mode in ("LA", "P") else 255)
        except (OSError, SyntaxError, ValueError) as ex:
            unreadable += 1
            rep.gap("unreadable-output", output=o, error=f"{type(ex).__name__}: {ex}")
            continue
        if not assets.is_transparent(expected[o]["src"]) and amin < 255:
            opaque_alpha += 1
            rep.gap("alpha-in-opaque-name-output", output=o, min_alpha=amin,
                    note="non-transparent name: the engine draws it opaque; the pipeline must write it opaque")
    rep.info["check"] = {"expected": len(expected), "present": len(present & set(expected)),
                         "missing": len(missing), "orphans": len(orphans), "wrong_model": len(wrong_model),
                         "unreadable": unreadable, "alpha_in_opaque_names": opaque_alpha}
    if run_verify and present:
        import verify
        rows = {r["path"]: r for r in csv.DictReader(open(inventory))}
        try:
            res = verify.check(out_root, rows, root, ctx["scale"])
        except Exception as ex:  # never lose the report
            rep.gap("verify-crashed", error=f"{type(ex).__name__}: {ex}")
            res = []
        fails = [r for r in res if r["fail"]]
        for r in fails:
            rep.gap("verify-failed", path=r["path"], checks=r["fail"])
        rep.info["verify"] = {"checked": len(res), "failing": len(fails)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", nargs="?", default="plan", choices=("plan", "check"))
    ap.add_argument("--root", default=str(assets.GAME_DATA))
    ap.add_argument("--inventory", default=str(assets.RUN_DIR / "inventory.csv"))
    ap.add_argument("--manifest", default=str(categories.MANIFEST))
    ap.add_argument("--choices", default=str(HERE / "choices.json"))
    ap.add_argument("--out", default=str(assets.RUN_DIR / "hd"), help="HD root (check mode)")
    ap.add_argument("--no-verify", action="store_true", help="check mode: skip verify.py")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("-v", "--verbose", action="store_true", help="list every explained item")
    ap.add_argument("--show-picks", action="store_true",
                    help="per picked group: the pick and the model the run will use for each member")
    a = ap.parse_args(argv)
    a.manifest_for_pipeline = a.manifest

    rep, ctx = audit(a)
    plan = ctx["plan"]
    if a.mode == "check":
        check_outputs(rep, ctx, Path(a.out), not a.no_verify, Path(a.root), a.inventory)

    # PNG size per pixel from a real run if there is one, else the lanczos sample (nearest
    # copies compress far better than any model output would)
    runs = [d for d in [Path(a.out)] if d.is_dir() and any(d.rglob("*.png"))] or \
        [d for d in (assets.RUN_DIR / "sample").glob("*-x4") if d.is_dir() and not d.name.startswith("nearest")]
    bpp = measured_bytes_per_px(runs[:2])
    secs, disk = estimates(ctx, bpp)

    print(f"== texture coverage audit ({a.mode})")
    ts = rep.info["texture_sets"]
    print(f"engine texture sets: models/texture4 {ts['models/texture4']} files, "
          f"{ts['planets']} planets {ts['planet files']} files")
    print(f"loadable 3D/terrain textures: {plan['loadable']}  covered by a job: {plan['covered']}  "
          f"kept original (<= min_size or by design): {plan['kept_original']}  shadowed (never read): {plan['shadowed']}")
    print(f"deferred 2D (phase 3, not in the run): {plan['deferred']}")
    r = rep.info["references"]
    print(f"references: {r['total']} ({r['distinct_leaves']} leaves, {r['with_mixed_case_spelling']} "
          f"spelled with upper case)")
    print(f"race sets: {rep.info['race_sets']}  sequences: {rep.info['sequences']['groups']} "
          f"(with missing frames: {len(rep.info['sequences']['with_missing_frames'])})")
    hs = rep.info["hook_simulation"]
    print(f"hook rule: {hs['paths']} paths, python mismatches {hs['python_mismatches']}, "
          f"C++ vs python mismatches {hs['cxx_mismatches']}; engine wrapper edge cases "
          f"{rep.info.get('hook_edge_cases')}")
    print("\nplan by category (model from choices.json):")
    print(f"  {'category':10s} {'textures':>8s} {'jobs':>6s} {'kept':>5s}  {'model':28s} {'est. disk':>10s} {'est. time':>9s}")
    for c in categories.RUN_CATEGORIES:
        d = plan["categories"][c]
        print(f"  {c:10s} {d.get('textures', 0):8d} {d.get('unique_jobs', 0):6d} {d.get('kept_original', 0):5d}  "
              f"{str(d['model'] or 'UNDECIDED'):28s} {disk[c] / 1e6:8.0f}MB {secs[c] / 60:7.1f}min")
    print(f"  {'total':10s} {plan['covered']:8d} {sum(d.get('unique_jobs', 0) for d in plan['categories'].values()):6d} "
          f"{plan['kept_original']:5d}  {'':28s} {sum(disk.values()) / 1e6:8.0f}MB {sum(secs.values()) / 60:7.1f}min")
    print(f"  (disk at {bpp or 1.6:.2f} bytes/output px{' measured from the sample' if bpp else ' (guess)'}; "
          "time from models.json est_s_per_input_mpx, an undecided category is costed as RealESRGAN_x4plus)")
    ps = pickmod.summary(Path(a.manifest))
    print("\nper-texture picks (tools/upscale/picks.json; a pick overrides the category model; "
          "'original'/'none' are kept original):")
    for c, v in ps.items():
        print(f"  {c:10s} {v['pictures_picked']:4d}/{v['pictures']:<4d} pictures {v['picked']:4d}/{v['total']:<4d} files  " +
              (", ".join(f"{m} {n}" for m, n in v["wins"].items()) or "-"))
    dup = pickmod.duplicates(Path(a.manifest), Path(a.inventory), Path(a.root))
    pickmod.DUPLICATES.write_text(json.dumps(dup, indent=1) + "\n")
    print(f"identical copies (one picture, one output for all): {dup['groups']} groups, {dup['files']} files, "
          f"byte-verified: {'all' if dup['all_verified'] else 'NOT ALL'}; groups match the dedup key; "
          f"report {pickmod.DUPLICATES.relative_to(assets.REPO)}")
    if not dup["all_verified"]:
        for g in dup["duplicates"]:
            if not g["verified_identical"]:
                rep.gap("copy-not-byte-identical", members=g["members"], differs=g["differs"])
    if a.show_picks:
        pk, shown = pickmod.load(), set()
        exp_by_src = {j["src"]: j for j in ctx["expected"].values()}
        for rel, ms in sorted(pickmod.groups(Path(a.inventory), Path(a.manifest)).items()):
            if ms[0] in shown or not any(m in pk for m in ms):
                continue
            shown.add(ms[0])
            runs = Counter((exp_by_src[m]["model"] if m in exp_by_src else "kept original") for m in ms
                           if m in ctx["rows"] and (m in exp_by_src or m in ctx["excluded"]))
            picked = Counter(pk[m]["model"] if m in pk else "-" for m in ms if m in exp_by_src or m in ctx["excluded"])
            print(f"  {ms[0]} (+{len(ms) - 1}): picks {dict(picked)}  run uses {dict(runs)}")
    if "check" in rep.info:
        print(f"\ncheck: {rep.info['check']}" + (f"  verify: {rep.info['verify']}" if "verify" in rep.info else ""))
    print("\nexplained (not gaps):")
    for k, items in sorted(rep.explained.items()):
        print(f"  {len(items):5d}  {k}" + (f": {items[0].get('reason', '')}" if items else ""))
        if a.verbose:
            for it in items:
                print("           ", {x: y for x, y in it.items() if x != "reason"})
    undecided = [c for c in categories.RUN_CATEGORIES if not plan["categories"][c]["model"]]
    if undecided:
        print(f"\nnot a coverage gap, but the run needs a model for: {', '.join(undecided)} "
              "(or a pick for every texture in it)")
    print(f"\nUNEXPLAINED GAPS: {len(rep.gaps)}")
    for g in rep.gaps[:60]:
        print("  ", json.dumps(g))
    if a.json:
        Path(a.json).write_text(json.dumps({"plan": plan, "info": rep.info, "gaps": rep.gaps,
                                            "explained": rep.explained,
                                            "expected_outputs": ctx["expected"]}, indent=1, default=str))
        print(f"report: {a.json}")
    return 1 if rep.gaps else 0


if __name__ == "__main__":
    sys.exit(main())
