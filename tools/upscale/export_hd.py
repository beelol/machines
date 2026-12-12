#!/usr/bin/env python3
"""Build the HD texture folder the game loads by default: machines-game-data/hd.

    make hd                      (= tools/upscale/python.sh tools/upscale/export_hd.py)
    make hd HD_ARGS="--strict"   fail instead of substituting a model this machine cannot run

Everyone builds their own copy from their own game files, so no upscaled art is distributed.
The repo ships only the recipe: the model registry (models.json, models.sha256), the
per-texture picks (picks.json) and per-category choices (choices.json).

Steps:
 1. inventory + category manifest, if missing (inventory.py, categories.py)
 2. resolve the model for every texture: its pick, else its category's choice, else
    --default-model. A model this machine cannot run is downloaded when it is a plain weights
    file (fetch-models.sh, SHA256-pinned); otherwise (diffusion models that need
    tools/upscale/ext-setup.sh) its textures use --fallback-model, listed, unless --strict
 3. fullrun.py into the work dir (.run/upscale/hd; resumable, reruns skip finished work)
 4. audit.py check: every expected output exists, comes from the resolved model and verifies
 5. install: copy into <asset root>/hd and swap it in. A folder there without this script's
    marker file is never touched.

The engine (src/libdev/render/hdtex.cpp) uses <MACH_ROOT>/hd when MACH_HD_TEXTURES is unset;
MACH_HD_TEXTURES=off plays with the original textures.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import assets  # noqa: E402
import categories  # noqa: E402
import models  # noqa: E402
import picks  # noqa: E402

DEFAULT_MODEL = "4x-PBRify_UpscalerV4"
MARKER = ".machines-hd"
EXPORT_DIR = assets.RUN_DIR / "export"


def run(cmd, env=None):
    print("+ " + " ".join(str(c) for c in cmd), flush=True)
    return subprocess.call([str(c) for c in cmd], env=env)


def ensure_manifest():
    if not (assets.RUN_DIR / "inventory.csv").exists():
        if run([sys.executable, HERE / "inventory.py"]):
            sys.exit("inventory.py failed")
    if not categories.MANIFEST.exists():
        if run([sys.executable, HERE / "categories.py"]):
            sys.exit("categories.py failed")


def usable(name: str, fetch: bool) -> tuple[bool, str]:
    m = models.get(name)
    ok, why = models.available(m)
    if not ok and fetch and m["kind"] not in ("external", "builtin"):
        run([HERE / "fetch-models.sh", m["name"]])
        ok, why = models.available(m)
    return ok, why


def resolve(a) -> tuple[Path, Path, dict]:
    """Write resolved choices + picks files; return their paths and a summary."""
    choices = json.loads(Path(a.choices).read_text())
    man = categories.load(categories.MANIFEST)["textures"]
    min_size = int(choices.get("min_size", 8))
    cat_model = {c: choices["categories"].get(c) or a.default_model for c in categories.RUN_CATEGORIES}
    src_picks = picks.load(picks.PICKS)
    need: dict[str, list[str]] = {}
    for rel, e in man.items():
        if e["status"] != "loaded" or e["category"] not in cat_model or categories.kept_reason(rel, e, min_size):
            continue
        need.setdefault(picks.effective_model(rel, cat_model[e["category"]], picks.PICKS), []).append(rel)

    fallback_ok, why = usable(a.fallback_model, a.fetch)
    swap: dict[str, str] = {}
    for name, rels in sorted(need.items()):
        ok, why = usable(name, a.fetch)
        print(f"  {name:28} {len(rels):5} textures  {'ok' if ok else 'UNAVAILABLE: ' + why}")
        if ok:
            continue
        if a.strict or name == a.fallback_model or not fallback_ok:
            sys.exit(f"cannot run {name}: {why}" + ("" if a.strict else f" (and no usable fallback {a.fallback_model})"))
        swap[name] = a.fallback_model
    for name, to in swap.items():
        print(f"  fallback: {len(need[name])} textures picked {name} use {to} instead")

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    rch = dict(choices, categories={c: swap.get(m, m) for c, m in cat_model.items()})
    rch_path = EXPORT_DIR / "choices.json"
    rch_path.write_text(json.dumps(rch, indent=1) + "\n")
    rp = {}
    for rel, e in src_picks.items():
        e = dict(e)
        if e["model"] in swap:
            e["note"] = f"fallback from {e['model']}"
            e["model"] = swap[e["model"]]
        rp[rel] = e
    rp_path = EXPORT_DIR / "picks.json"
    picks.save(rp, rp_path)
    used = {}
    for name, rels in need.items():
        used[swap.get(name, name)] = used.get(swap.get(name, name), 0) + len(rels)
    return rch_path, rp_path, {"models": used, "fallbacks": {k: len(need[k]) for k in swap}}


def install(work: Path, dest: Path, summary: dict):
    if dest.exists() and not (dest / MARKER).exists():
        sys.exit(f"{dest} exists but was not made by this script ({MARKER} missing); move it away first")
    tmp, old = dest.with_name(dest.name + ".new"), dest.with_name(dest.name + ".old")
    for d in (tmp, old):
        if d.exists():
            shutil.rmtree(d)
    n = 0
    for src in work.rglob("*.png"):
        out = tmp / src.relative_to(work)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, out)
        n += 1
    if (work / "manifest.json").exists():
        shutil.copy2(work / "manifest.json", tmp / "manifest.json")
    (tmp / MARKER).write_text(json.dumps(dict(summary, files=n, built=dt.datetime.now().isoformat(timespec="seconds")),
                                         indent=1) + "\n")
    (tmp / "README.txt").write_text(
        "Upscaled 3D and terrain textures, built locally by `make hd` from this copy of the game.\n"
        "The game loads them by default (an 'hd' folder in the game data). To play with the\n"
        "original textures set MACH_HD_TEXTURES=off, or delete this folder. Not for redistribution:\n"
        "it is derived from the original game art and some models have non-commercial licences.\n")
    if dest.exists():
        dest.rename(old)
    tmp.rename(dest)
    if old.exists():
        shutil.rmtree(old)
    return n


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--choices", default=str(HERE / "choices.json"))
    ap.add_argument("--default-model", default=DEFAULT_MODEL, help="for categories choices.json leaves undecided")
    ap.add_argument("--fallback-model", default=DEFAULT_MODEL, help="for picked models this machine cannot run")
    ap.add_argument("--strict", action="store_true", help="fail instead of using the fallback model")
    ap.add_argument("--no-fetch", dest="fetch", action="store_false", help="do not download missing weights")
    ap.add_argument("--work", default=str(assets.RUN_DIR / "hd"))
    ap.add_argument("--dest", default=str(assets.GAME_DATA / "hd"))
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--skip-run", action="store_true", help="only check + install an existing work dir")
    a = ap.parse_args(argv)

    if not (assets.GAME_DATA / "models").is_dir():
        sys.exit(f"game data not found at {assets.GAME_DATA} (copy your Machines install there)")
    print("== 1/5 inventory"); ensure_manifest()
    print("== 2/5 models"); rch, rp, summary = resolve(a)
    env = dict(os.environ, UPSCALE_PICKS=str(rp))
    work = Path(a.work)
    if not a.skip_run:
        print("== 3/5 upscale")
        if run([sys.executable, HERE / "fullrun.py", "--choices", rch, "--out", work, "--workers", a.workers], env):
            sys.exit("fullrun.py failed; rerun `make hd` to resume")
    print("== 4/5 check")
    report = EXPORT_DIR / "audit-check.json"
    if run([sys.executable, HERE / "audit.py", "check", "--choices", rch, "--out", work, "--json", report], env):
        gaps = json.loads(report.read_text())["gaps"] if report.exists() else [{"kind": "no-report"}]
        # verify-failed = a quality heuristic (seam at the wrap edge, magenta tint) on an output that
        # exists and loads; anything else (missing, wrong model, unreadable) is a coverage failure
        hard = [g for g in gaps if g.get("kind") != "verify-failed"]
        if hard or a.strict:
            sys.exit(f"audit found {len(gaps)} gaps (see {report}); nothing installed")
        summary["quality_warnings"] = [{"path": g["path"], "checks": g.get("checks")} for g in gaps]
        print(f"WARNING: {len(gaps)} outputs fail a quality check (listed in {report} and the hd marker);"
              " installing anyway. Review them in the playground (pick another model or 'original').")
    print("== 5/5 install")
    n = install(work, Path(a.dest), summary)
    print(f"installed {n} textures into {a.dest}; `make run` uses them (MACH_HD_TEXTURES=off to disable)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
