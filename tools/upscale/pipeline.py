#!/usr/bin/env python3
"""Resumable texture upscaling pipeline for Machines (reads machines-game-data, never writes it).

    source BMP(s) -> RGBA (FF00FF key -> alpha 0, or real alpha from the _ba map)
      -> bleed opaque colour under transparent pixels -> wrap/reflect padding
      -> backend upscale (RGB) + Lanczos (alpha) -> crop -> alpha clean-up
      -> PNG mirrored by relative path + manifest.json (reruns skip unchanged work)

Needs numpy + Pillow (present for /opt/homebrew/bin/python3.11). Examples:

    PY=/opt/homebrew/bin/python3.11
    $PY tools/upscale/pipeline.py --backend lanczos --scale 4 --category model_texture --dry-run
    $PY tools/upscale/pipeline.py --backend lanczos --scale 4 --paths-file .run/upscale/sample/paths.txt \\
        --out .run/upscale/sample/lanczos-x4
    $PY tools/upscale/pipeline.py --backend realesrgan-ncnn --backend-opt model=realesrgan-x4plus \\
        --backend-opt models_dir=$HOME/tools/realesrgan/models --scale 4 --category model_texture --workers 1

Engine rules mirrored here are cited in knowledge/texture-upscaling.md.
"""

from __future__ import annotations

import argparse
import csv
import fnmatch
import hashlib
import json
import os
import shutil
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    import numpy as np
    from PIL import Image
except ImportError:  # pragma: no cover
    sys.exit("pipeline.py needs numpy and Pillow; run it with /opt/homebrew/bin/python3.11 "
             "(both are already installed there).")

import assets  # noqa: E402
import backends  # noqa: E402
import bmpio  # noqa: E402
import engine  # noqa: E402
import models  # noqa: E402

PIPELINE_VERSION = 6  # 6: 5 limited to 3D textures (2D keys stay transparent); 5: opaque 3D names with FF00FF texels -> black, opaque output (as drawn); 4: smooth _ba alpha maps upscaled bilinear (no ringing), lower-case output paths
DEFAULT_CATEGORIES = ("model_texture", "terrain")


# ------------------------------------------------------------------ decoding ---

def load_rgb(path: Path) -> np.ndarray:
    b = bmpio.decode(path)
    return np.frombuffer(bytes(b.rgb), dtype=np.uint8).reshape(b.height, b.width, 3).copy()


def source_plan(row: dict, root: Path) -> dict:
    """Decide which files feed this texture and how its alpha is formed, following
    RenITexBody::read (texbody.cpp:265-368) with all capabilities on (capablei.cpp:48-52)."""
    rel = row["path"]
    transparent = assets.is_transparent(rel)
    bilinear = assets.is_bilinear(rel)
    rgb_rel, alpha_rel, mode = rel, None, "key"
    if row["category"] in ("model_texture", "terrain") and transparent:
        cm = row.get("colour_companion") or ""
        am = row.get("alpha_companion") or ""
        if bilinear and cm:
            rgb_rel = cm  # texbody.cpp:276-288 loads the _c/_bc colour map instead
        if bilinear and am:
            alpha_rel, mode = am, "alpha"  # texbody.cpp:301-335 separate alpha map
    # 3D textures (RenITexBody) are drawn opaque unless the name says _t/_bt; 2D surfaces (GUI,
    # cursors, fonts) are colour-keyed blits, so their key must stay transparent.
    opaque = row["category"] in ("model_texture", "terrain") and not transparent
    return {"rel": rel, "rgb": rgb_rel, "alpha": alpha_rel, "mode": mode, "opaque": opaque}


def load_rgba(plan: dict, root: Path):
    rgb = load_rgb(root / plan["rgb"])
    if plan["mode"] == "alpha":
        am = load_rgb(root / plan["alpha"])
        # copyWithAlpha (surfbody.cpp:657-690) takes the top byte of BGRA8888 = the blue channel.
        alpha = am[:, :, 2].astype(np.uint8)
    else:
        key = (rgb[:, :, 0] == 255) & (rgb[:, :, 1] == 0) & (rgb[:, :, 2] == 255)
        if not plan.get("opaque"):
            alpha = np.where(key, 0, 255).astype(np.uint8)
        else:
            # Opaque name: copyWithColourKeyEmulation still turns FF00FF into (0,0,0,0), but the
            # texture is drawn in the opaque pass (alpha_ = false, no alpha test), so those texels
            # show as black. Reproduce that and keep the override opaque (the hook keeps alpha_
            # name-based, so alpha < 255 here would never be used anyway).
            rgb[key] = 0
            alpha = np.full(key.shape, 255, np.uint8)
    return rgb, alpha


# ------------------------------------------------------------------ image ops ---

def bleed(rgb: np.ndarray, alpha: np.ndarray, max_iter: int = 256) -> np.ndarray:
    """Replace colour under alpha==0 with the average of nearby opaque colours (iterative dilation)."""
    out = rgb.astype(np.float32)
    known = alpha > 0
    if known.all():
        return rgb.copy()
    if not known.any():
        return np.zeros_like(rgb)
    h, w = known.shape
    for _ in range(max_iter):
        if known.all():
            break
        acc = np.zeros_like(out)
        cnt = np.zeros((h, w), np.float32)
        kp = np.pad(known, 1)
        op = np.pad(out * known[..., None], ((1, 1), (1, 1), (0, 0)))
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                acc += op[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
                cnt += kp[1 + dy:1 + dy + h, 1 + dx:1 + dx + w]
        grow = (~known) & (cnt > 0)
        out[grow] = acc[grow] / cnt[grow][:, None]
        known = known | grow
    if not known.all():
        out[~known] = out[known].mean(axis=0)
    return np.clip(out + 0.5, 0, 255).astype(np.uint8)


def pad(img: np.ndarray, p: int, wrap_h: bool, wrap_v: bool) -> np.ndarray:
    if p <= 0:
        return img
    extra = ((0, 0),) * (img.ndim - 2)
    img = np.pad(img, ((p, p), (0, 0)) + extra, mode="wrap" if wrap_v else "symmetric")
    img = np.pad(img, ((0, 0), (p, p)) + extra, mode="wrap" if wrap_h else "symmetric")
    return img


def upscale_alpha(alpha: np.ndarray, scale: int, smooth_map: bool = False) -> np.ndarray:
    """Lanczos for colour-key masks (thresholded afterwards). A _ba alpha map is used as is, so it
    is resampled bilinearly: Lanczos ringing clipped at 0/255 would shift its mean opacity."""
    h, w = alpha.shape
    im = Image.fromarray(alpha, "L").resize((w * scale, h * scale),
                                            Image.BILINEAR if smooth_map else Image.LANCZOS)
    return np.asarray(im, dtype=np.uint8)


def process_one(plan: dict, row: dict, root: Path, backend, scale: int, opts: dict):
    rgb, alpha = load_rgba(plan, root)
    h, w = alpha.shape
    keyed = bool(plan["mode"] == "key" and (alpha == 0).any())
    filled = bleed(rgb, alpha)
    wrap_h = row.get("tileable_h") == "1" and opts["wrap"]
    wrap_v = row.get("tileable_v") == "1" and opts["wrap"]
    p = min(opts["pad"], h, w)
    up = backend.upscale(pad(filled, p, wrap_h, wrap_v), scale)
    a_up = upscale_alpha(pad(alpha, p, wrap_h, wrap_v), scale, smooth_map=plan["mode"] == "alpha")
    ps = p * scale
    up = up[ps:ps + h * scale, ps:ps + w * scale]
    a_up = a_up[ps:ps + h * scale, ps:ps + w * scale]
    if up.shape[:2] != (h * scale, w * scale):
        raise RuntimeError(f"backend returned {up.shape[:2]}, expected {(h * scale, w * scale)}")
    if plan["mode"] == "key":
        a_up = np.where(a_up >= opts["alpha_threshold"], 255, 0).astype(np.uint8) if keyed \
            else np.full_like(a_up, 255)
    if (a_up < 255).any():
        # colour under fully transparent output pixels: bleed again at output resolution so
        # bilinear filtering and mipmaps never pull in black/magenta (see engine patch notes)
        up = bleed(up, a_up)
    return up, a_up, keyed


def write_outputs(out_root: Path, plan: dict, up, a_up, fmt: str) -> list[str]:
    rel = plan["rel"]
    written = []
    if fmt == "png":
        # the path MACH_HD_TEXTURES looks up: lower case, .png (engine.relative_override)
        dst = out_root / engine.output_rel(rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if (a_up == 255).all():
            Image.fromarray(up, "RGB").save(dst, optimize=False)
        else:
            Image.fromarray(np.dstack([up, a_up]), "RGBA").save(dst, optimize=False)
        written.append(str(dst.relative_to(out_root)))
    else:  # bmp-key: drop-in replacement BMPs in a mirrored data root (no engine change)
        keyed = up.copy()
        keyed[a_up < 128] = (255, 0, 255)
        dst = out_root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(keyed, "RGB").save(dst, format="BMP")
        written.append(rel)
        if plan["mode"] == "alpha":
            for comp, data in ((plan["rgb"], up), (plan["alpha"], np.dstack([a_up] * 3))):
                if comp == rel:
                    continue
                d = out_root / comp
                d.parent.mkdir(parents=True, exist_ok=True)
                Image.fromarray(data, "RGB").save(d, format="BMP")
                written.append(comp)
    return written


# ------------------------------------------------------------------ jobs ---

def sha1_file(p: Path) -> str:
    return hashlib.sha1(p.read_bytes()).hexdigest()


def select_rows(inv_path: Path, a) -> list[dict]:
    rows = list(csv.DictReader(inv_path.open()))
    if a.texture_category:
        import categories
        man = categories.load(Path(a.category_manifest))["textures"]
        by = {r["path"]: r for r in rows}
        only = None
        if getattr(a, "paths_file", None):  # with --texture-category: restrict to these paths
            only = {l.strip() for l in Path(a.paths_file).read_text().splitlines()
                    if l.strip() and not l.startswith("#")}
        out = []
        for rel, e in man.items():
            if e["status"] != "loaded" or e["category"] not in a.texture_category:
                continue
            if only is not None and rel not in only:
                continue
            if categories.kept_reason(rel, e, a.min_size):
                continue
            out.append(by[rel])
        return out
    if a.paths_file:
        wanted = [l.strip() for l in Path(a.paths_file).read_text().splitlines()
                  if l.strip() and not l.startswith("#")]
        by = {r["path"]: r for r in rows}
        missing = [w for w in wanted if w not in by]
        if missing:
            sys.exit(f"paths not in inventory: {missing[:5]}")
        return [by[w] for w in wanted]
    cats = set(a.category or DEFAULT_CATEGORIES)
    by_path = {x["path"]: x for x in rows}
    out = []
    for r in rows:
        if r["error"] or r["category"] not in cats or r["role"] != "main":
            continue
        if not a.include_unused and r["runtime_used"] != "1":
            continue
        if a.include and not any(fnmatch.fnmatch(r["path"], g) for g in a.include):
            continue
        if a.exclude and any(fnmatch.fnmatch(r["path"], g) for g in a.exclude):
            continue
        if a.min_size and max(engine.loaded_size(r, by_path)) <= a.min_size:
            continue
        out.append(r)
    return out


_WORKER = {}


def _init_worker(backend_name, backend_opts):
    _WORKER["backend"] = backends.make(backend_name, **backend_opts)


def _run_job(args):
    plan, row, root, out_root, scale, opts, fmt = args
    t0 = time.time()
    try:
        up, a_up, keyed = process_one(plan, row, Path(root), _WORKER["backend"], scale, opts)
        written = write_outputs(Path(out_root), plan, up, a_up, fmt)
        return plan["rel"], written, None, round(time.time() - t0, 3), keyed
    except Exception as exc:  # report and continue
        return plan["rel"], [], f"{type(exc).__name__}: {exc}", round(time.time() - t0, 3), False


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--model", help="model name from models.json (sets --backend and its options), "
                                     "e.g. RealESRGAN_x4plus, realesr-general-x4v3, lanczos")
    ap.add_argument("--backend", default="lanczos", choices=sorted(backends.BACKENDS))
    ap.add_argument("--backend-opt", action="append", default=[], metavar="KEY=VALUE",
                    help="backend option, e.g. model=realesrgan-x4plus, weights=/path.pth, mode=lowlatency")
    ap.add_argument("--scale", type=int, default=4, choices=(2, 4))
    ap.add_argument("--root", default=str(assets.GAME_DATA))
    ap.add_argument("--inventory", default=str(assets.RUN_DIR / "inventory.csv"))
    ap.add_argument("--out", help="output root (default .run/upscale/out/<backend>-x<scale>)")
    ap.add_argument("--format", default="png", choices=("png", "bmp-key"),
                    help="png = RGBA override files for the engine patch; bmp-key = drop-in BMPs with "
                         "FF00FF re-applied (+ _bc/_ba pairs) for a mirrored data root")
    ap.add_argument("--category", action="append", choices=assets.CATEGORIES,
                    help=f"repeatable; default {', '.join(DEFAULT_CATEGORIES)}")
    ap.add_argument("--include", action="append", help="fnmatch glob on relative path (repeatable)")
    ap.add_argument("--exclude", action="append", help="fnmatch glob on relative path (repeatable)")
    ap.add_argument("--paths-file", help="explicit list of relative paths, one per line (with "
                    "--texture-category: only those of the category's textures)")
    ap.add_argument("--texture-category", action="append",
                    help="PR category from the category manifest (terrain, machines, buildings, weapons, "
                         "effects, shared, misc); repeatable; selects every loaded texture in it")
    ap.add_argument("--category-manifest", default=str(assets.RUN_DIR / "categories.json"))
    ap.add_argument("--include-unused", action="store_true", help="also process texture2 fallback sets")
    ap.add_argument("--min-size", type=int, default=0,
                    help="skip textures whose larger side is <= this (e.g. 8: flat-colour tiles; the "
                         "engine then keeps using the original)")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=2, help="max 4")
    ap.add_argument("--pad", type=int, default=8, help="source-pixel padding before upscaling")
    ap.add_argument("--no-wrap", dest="wrap", action="store_false", help="never wrap-pad tileable textures")
    ap.add_argument("--alpha-threshold", type=int, default=128)
    ap.add_argument("--force", action="store_true", help="ignore the manifest and redo everything")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    root = Path(a.root).resolve()
    label = a.backend
    if a.model:
        m = models.get(a.model)
        ok, why = models.available(m)
        if not ok and not a.dry_run:
            sys.exit(f"model {m['name']} unavailable: {why}")
        a.backend, mopts = models.backend_args(m)
        a.backend_opt = [f"{k}={v}" for k, v in mopts.items()] + a.backend_opt
        label = m["name"]
    out_root = Path(a.out or assets.RUN_DIR / "out" / f"{label}-x{a.scale}").resolve()
    if root in out_root.parents or out_root == root:
        sys.exit("refusing to write inside the game data directory")
    bopts = dict(kv.split("=", 1) for kv in a.backend_opt)
    backend = backends.make(a.backend, **bopts)
    opts = {"pad": a.pad, "wrap": a.wrap, "alpha_threshold": a.alpha_threshold}
    settings = {"model": label, "backend": a.backend, "scale": a.scale, "format": a.format, "pipeline": PIPELINE_VERSION,
                **opts, **backend.settings()}

    rows = select_rows(Path(a.inventory), a)
    if a.limit:
        rows = rows[: a.limit]

    manifest_path = out_root / "manifest.json"
    manifest = {}
    if manifest_path.exists() and not a.force:
        manifest = json.loads(manifest_path.read_text()).get("entries", {})

    # Build jobs; identical inputs (e.g. the same tile in several planets) are processed once.
    todo, skipped, groups = [], 0, {}
    for r in rows:
        plan = source_plan(r, root)
        inputs = {p: sha1_file(root / p) for p in {plan["rgb"], plan["alpha"], plan["rel"]} if p}
        # transparency is part of the key: the same bitmap under an opaque and a _t name (hedge_b /
        # hedge_t) is keyed in one and painted black in the other
        key = hashlib.sha1(json.dumps([sorted(inputs.values()), settings, r.get("tileable_h"),
                                       r.get("tileable_v"), plan["mode"], bool(plan.get("opaque"))],
                                      sort_keys=True).encode()).hexdigest()
        prev = manifest.get(plan["rel"])
        if prev and prev.get("key") == key and all((out_root / o).exists() for o in prev.get("outputs", [])):
            skipped += 1
            continue
        entry = {"plan": plan, "row": r, "inputs": inputs, "key": key}
        if key in groups:
            groups[key]["dups"].append(entry)
        else:
            entry["dups"] = []
            groups[key] = entry
            todo.append(entry)

    ndups = sum(len(g["dups"]) for g in todo)
    print(f"backend={a.backend} scale={a.scale} format={a.format} out={out_root}")
    print(f"selected {len(rows)} textures: {skipped} up to date, {len(todo)} to process "
          f"(+{ndups} identical copies)")
    modes = {}
    for g in todo:
        modes[g["plan"]["mode"]] = modes.get(g["plan"]["mode"], 0) + 1
    print(f"alpha modes: {modes}")
    if a.dry_run:
        for g in todo[:15]:
            p = g["plan"]
            print(f"  {p['rel']}  rgb={p['rgb']}  alpha={p['alpha'] or 'colour-key'}"
                  + (f"  (+{len(g['dups'])} copies)" if g["dups"] else ""))
        if isinstance(backend, backends.RealEsrganNcnnBackend):
            print("example backend command:", " ".join(backend.command(Path("in.png"), Path("out.png"), a.scale)))
        try:
            backend.check()
            print("backend check: OK")
        except backends.BackendUnavailable as exc:
            print(f"backend check: UNAVAILABLE - {exc}")
        return 0

    try:
        backend.check()
    except backends.BackendUnavailable as exc:
        sys.exit(f"backend {a.backend} unavailable: {exc}")

    workers = max(1, min(a.workers, 4))
    if not backend.parallel_ok:
        workers = 1
    out_root.mkdir(parents=True, exist_ok=True)
    jobs = [(g["plan"], g["row"], str(root), str(out_root), a.scale, opts, a.format) for g in todo]
    by_rel = {g["plan"]["rel"]: g for g in todo}
    errors = 0
    done = 0
    t0 = time.time()

    def record(res):
        nonlocal errors, done
        rel, written, err, secs, keyed = res
        g = by_rel[rel]
        done += 1
        if err:
            errors += 1
            print(f"  FAIL {rel}: {err}", file=sys.stderr)
            return
        manifest[rel] = {"key": g["key"], "inputs": g["inputs"], "outputs": written, "seconds": secs,
                         "colour_keyed": keyed, "alpha_mode": g["plan"]["mode"], **settings}
        for d in g["dups"]:
            outs = []
            for w_rel in written:
                dst_rel = _map_dup(rel, d["plan"]["rel"], w_rel)
                (out_root / dst_rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(out_root / w_rel, out_root / dst_rel)
                outs.append(dst_rel)
            manifest[d["plan"]["rel"]] = {"key": d["key"], "inputs": d["inputs"], "outputs": outs,
                                          "copied_from": rel, "alpha_mode": d["plan"]["mode"], **settings}
        if done % 50 == 0:
            print(f"  {done}/{len(jobs)}  {time.time() - t0:.0f}s")
            save_manifest(manifest_path, manifest)

    if workers == 1:
        _init_worker(a.backend, bopts)
        for j in jobs:
            record(_run_job(j))
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init_worker,
                                 initargs=(a.backend, bopts)) as ex:
            for res in ex.map(_run_job, jobs, chunksize=4):
                record(res)
    save_manifest(manifest_path, manifest)
    print(f"done: {done - errors} ok, {errors} failed, {time.time() - t0:.1f}s; manifest {manifest_path}")
    return 1 if errors else 0


def _map_dup(rep_rel: str, dup_rel: str, out_rel: str) -> str:
    """Map an output written for rep_rel (main file or one of its companions) to dup_rel."""
    if out_rel == engine.output_rel(rep_rel):  # the main PNG: always the hook path of dup_rel
        return engine.output_rel(dup_rel)
    rep_dir, rep_leaf = os.path.split(rep_rel)
    dup_dir, dup_leaf = os.path.split(dup_rel)
    rep_base = assets.split_suffix(os.path.splitext(rep_leaf)[0])[0]
    dup_base = assets.split_suffix(os.path.splitext(dup_leaf)[0])[0]
    leaf = os.path.basename(out_rel)
    if leaf.startswith(rep_base):
        leaf = dup_base + leaf[len(rep_base):]
    return os.path.join(dup_dir, leaf)


def save_manifest(path: Path, entries: dict):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": PIPELINE_VERSION, "entries": entries}, indent=1, sort_keys=True))
    tmp.replace(path)


if __name__ == "__main__":
    sys.exit(main())
