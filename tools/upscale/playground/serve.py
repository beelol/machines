#!/usr/bin/env python3
"""Texture upscale playground: compare models per texture and pick a model per PR category.

  tools/upscale/python.sh tools/upscale/playground/serve.py [--port 8766]     (make upscale-playground)

  GET  /                    the page (index.html next to this script)
  GET  /api/textures        every bitmap in the category manifest with inventory facts
  GET  /api/runs            output trees found: .run/upscale/sample/*-x<s>, .run/upscale/playground/*-x<s>,
                            .run/upscale/hd*; per run the model and the sources it has outputs for
  GET  /api/models          models.json entries and whether each can run now
  GET  /api/choices         tools/upscale/choices.json
  POST /api/choices         {"categories": {cat: model|null}, "notes": {...}} -> choices.json
  GET  /api/picks           tools/upscale/picks.json picks + per-category progress and wins
  POST /api/picks           {"path": rel, "model": M|"original"|"none"|null, "note": str} -> picks.json,
                            written for every member of the texture's race set / sequence group and
                            every identical copy (picks.groups); null clears the whole group

/api/textures lists every file; "copies" names its identical copies (same engine-rendered sources,
byte for byte: one upscaled output serves all). The page shows one entry per distinct picture.
At start, picks.spread() copies existing picks to group members that have none.
  POST /api/run             {"model": M, "paths": [rel, ...]} upscale those textures now with M into
                            .run/upscale/playground/<M>-x<scale> (builtin or downloaded models only)
  GET  /img/orig/<rel>      the original as the engine sees it (FF00FF key or _ba map -> alpha), PNG
  GET  /img/run/<id>/<out>  an output PNG of run <id>

Binds to 127.0.0.1 only. Needs numpy + Pillow (tools/upscale/python.sh finds them).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
UP = HERE.parent
sys.path.insert(0, str(UP))
import assets  # noqa: E402
import categories  # noqa: E402
import engine  # noqa: E402
import models as modelreg  # noqa: E402
import picks as pickmod  # noqa: E402

CHOICES = UP / "choices.json"
PLAY_DIR = assets.RUN_DIR / "playground"
RUN_LOCK = threading.Lock()
PICK_LOCK = threading.Lock()


def run_dirs(scale: int):
    out = []
    for base, kind in ((assets.RUN_DIR / "sample", "sample"), (PLAY_DIR, "playground")):
        if base.is_dir():
            for d in sorted(base.iterdir()):
                if d.is_dir() and d.name.endswith(f"-x{scale}"):
                    out.append((f"{kind}:{d.name}", d, d.name[: -len(f'-x{scale}')]))
    for d in sorted(assets.RUN_DIR.glob("hd*")):
        if d.is_dir() and (d / "manifest.json").exists():
            out.append((f"hd:{d.name}", d, None))
    return out


def run_info(scale: int):
    runs = []
    for rid, d, label in run_dirs(scale):
        man = d / "manifest.json"
        entries = json.loads(man.read_text()).get("entries", {}) if man.exists() else {}
        model = None
        srcs = {}
        for rel, e in entries.items():
            model = model or e.get("model") or e.get("weights") or e.get("backend")
            srcs[rel] = e.get("model") or e.get("backend")
        if not entries:  # older runs without a manifest: list the files
            for p in d.rglob("*.png"):
                srcs[p.relative_to(d).as_posix()[:-4] + ".bmp"] = label
        models_in = sorted({m for m in srcs.values() if m})
        verify = {}
        for vj in (d / "verify.json", d.parent / "verify.json"):
            if vj.exists():
                for k, res in json.loads(vj.read_text()).items():
                    if Path(k).name == d.name:
                        verify = {r["path"]: r["fail"] for r in res}
        runs.append({"id": rid, "label": label or d.name, "models": models_in, "count": len(srcs),
                     "sources": srcs, "verify": verify})
    return runs


class Handler(BaseHTTPRequestHandler):
    server_version = "upscale-playground/1"
    quiet = True
    textures_cache = None

    def log_message(self, fmt, *args):
        if not self.quiet:
            sys.stderr.write("%s %s\n" % (self.log_date_time_string(), fmt % args))

    def send(self, code, body: bytes, ctype: str):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, code=200):
        self.send(code, json.dumps(obj).encode(), "application/json; charset=utf-8")

    def scale(self):
        return int(json.loads(CHOICES.read_text()).get("scale", 4))

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        url = urlparse(self.path)
        path = unquote(url.path)
        try:
            if path in ("/", "/index.html"):
                self.send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
            elif path == "/api/textures":
                self.send_json(self.textures())
            elif path == "/api/runs":
                self.send_json(run_info(self.scale()))
            elif path == "/api/models":
                out = []
                for m in modelreg.registry()["models"]:
                    ok, why = modelreg.available(m)
                    out.append({**m, "available": ok, "why": why})
                self.send_json(out)
            elif path == "/api/choices":
                self.send_json(json.loads(CHOICES.read_text()))
            elif path == "/api/picks":
                self.send_json(self.picks_state())
            elif path.startswith("/img/orig/"):
                self.serve_orig(path[len("/img/orig/"):])
            elif path.startswith("/img/run/"):
                rid, _, rel = path[len("/img/run/"):].partition("/")
                self.serve_run(rid, rel)
            elif path == "/favicon.ico":
                self.send(204, b"", "image/x-icon")
            else:
                self.send(404, b"not found", "text/plain")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def textures(self):
        if Handler.textures_cache is None:
            man = categories.load()
            rows = {r["path"]: r for r in csv.DictReader(open(assets.RUN_DIR / "inventory.csv"))}
            choices = json.loads(CHOICES.read_text())
            min_size = int(choices.get("min_size", 8))
            groups = pickmod.groups()
            copies = pickmod.copies()
            out = []
            for rel, e in man["textures"].items():
                if e["status"] not in ("loaded", "deferred"):
                    continue
                r = rows.get(rel, {})
                out.append({
                    "path": rel, "out": engine.output_rel(rel), "category": e["category"], "status": e["status"],
                    "kept": e["status"] == "loaded" and max(e["w"], e["h"]) <= min_size,
                    "w": e["w"], "h": e["h"], "planet": e.get("planet", ""), "usage": e.get("usage", []),
                    "evidence": e.get("evidence", []), "race_set": r.get("race_set", ""),
                    "sequence": r.get("sequence_group", ""), "seq_index": r.get("sequence_index", ""),
                    "tileable": r.get("tileable_h") == "1" and r.get("tileable_v") == "1",
                    "alpha": "map " + r["alpha_companion"] if r.get("alpha_companion") and assets.is_bilinear(rel)
                    else ("colour key" if int(r.get("magenta_pixels") or 0) else "opaque"),
                    "bpp": r.get("bpp", ""), "group": groups.get(rel, []),
                    "copies": copies.get(rel, []) if len(copies.get(rel, [])) > 1 else [],
                })
            Handler.textures_cache = {"textures": out, "run_categories": categories.RUN_CATEGORIES,
                                      "deferred": categories.DEFERRED, "rule": man["rule"]}
        return Handler.textures_cache

    def serve_orig(self, rel):
        import numpy as np
        from PIL import Image
        import pipeline
        if not rel.endswith(".bmp") or ".." in rel:
            return self.send(400, b"bad path", "text/plain")
        cache = PLAY_DIR / "orig" / (rel[:-4] + ".png")
        if not cache.exists():
            rows = {r["path"]: r for r in csv.DictReader(open(assets.RUN_DIR / "inventory.csv"))}
            row = rows.get(rel)
            if row is None:
                return self.send(404, b"not in inventory", "text/plain")
            if row["category"] in ("model_texture", "terrain"):
                plan = pipeline.source_plan(row, assets.GAME_DATA)
                rgb, alpha = pipeline.load_rgba(plan, assets.GAME_DATA)
            else:  # 2D surfaces: colour key only
                rgb = pipeline.load_rgb(assets.GAME_DATA / rel)
                key = (rgb[..., 0] == 255) & (rgb[..., 1] == 0) & (rgb[..., 2] == 255)
                alpha = np.where(key, 0, 255).astype(np.uint8)
            cache.parent.mkdir(parents=True, exist_ok=True)
            Image.fromarray(np.dstack([rgb, alpha]), "RGBA").save(cache)
        self.send(200, cache.read_bytes(), "image/png")

    def serve_run(self, rid, rel):
        for r, d, _label in run_dirs(self.scale()):
            if r == rid:
                p = (d / rel).resolve()
                if d.resolve() not in p.parents or not p.is_file():
                    return self.send(404, b"no such output", "text/plain")
                return self.send(200, p.read_bytes(), "image/png")
        self.send(404, b"no such run", "text/plain")

    # ------------------------------------------------------------------ POST
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            return self.send_json({"error": "bad JSON"}, 400)
        path = urlparse(self.path).path
        if path == "/api/choices":
            return self.save_choices(body)
        if path == "/api/run":
            return self.run_model(body)
        if path == "/api/picks":
            return self.save_pick(body)
        self.send_json({"error": "not found"}, 404)

    def save_choices(self, body):
        names = {m["name"] for m in modelreg.registry()["models"]}
        cur = json.loads(CHOICES.read_text())
        cats = body.get("categories", {})
        for c, m in cats.items():
            if c not in categories.RUN_CATEGORIES:
                return self.send_json({"error": f"unknown category {c}"}, 400)
            if m is not None and m not in names:
                return self.send_json({"error": f"unknown model {m}"}, 400)
        cur["categories"].update(cats)
        if isinstance(body.get("notes"), dict):
            cur.setdefault("notes", {}).update({k: str(v) for k, v in body["notes"].items()
                                                if k in categories.RUN_CATEGORIES})
        tmp = CHOICES.with_suffix(".tmp")
        tmp.write_text(json.dumps(cur, indent=2) + "\n")
        tmp.replace(CHOICES)
        self.send_json(cur)

    def picks_state(self):
        return {"picks": pickmod.load(), "summary": pickmod.summary(), "special": pickmod.SPECIAL}

    def save_pick(self, body):
        rel, model = body.get("path"), body.get("model")
        tex = {t["path"]: t for t in self.textures()["textures"] if t["status"] == "loaded"}
        if rel not in tex:
            return self.send_json({"error": f"not a loadable 3D/terrain texture: {rel}"}, 400)
        names = {m["name"] for m in modelreg.registry()["models"]}
        if model is not None and model not in names and model not in pickmod.SPECIAL:
            return self.send_json({"error": f"unknown model {model}"}, 400)
        members = [m for m in (tex[rel]["group"] or [rel]) if m in tex] or [rel]
        with PICK_LOCK:
            pickmod.set_pick(rel, model, str(body.get("note") or "")[:500], members)
        self.send_json(self.picks_state())

    def run_model(self, body):
        try:
            m = modelreg.get(str(body.get("model", "")))
        except SystemExit as exc:
            return self.send_json({"error": str(exc)}, 400)
        ok, why = modelreg.available(m)
        if not ok:
            return self.send_json({"error": why}, 409)
        tex = {t["path"] for t in self.textures()["textures"] if t["status"] == "loaded"}
        paths = [p for p in body.get("paths", []) if p in tex][:64]
        if not paths:
            return self.send_json({"error": "no loadable 3D/terrain texture in the request"}, 400)
        PLAY_DIR.mkdir(parents=True, exist_ok=True)
        lst = PLAY_DIR / "paths-request.txt"
        out = PLAY_DIR / f"{m['name']}-x{self.scale()}"
        with RUN_LOCK:
            lst.write_text("\n".join(paths) + "\n")
            proc = subprocess.run([str(UP / "python.sh"), str(UP / "pipeline.py"), "--model", m["name"],
                                   "--scale", str(self.scale()), "--paths-file", str(lst), "--out", str(out),
                                   "--workers", "1"], capture_output=True, text=True, cwd=str(assets.REPO))
        self.send_json({"ok": proc.returncode == 0, "log": (proc.stdout + proc.stderr)[-3000:]},
                       200 if proc.returncode == 0 else 500)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--verbose", action="store_true", help="log requests")
    a = ap.parse_args()
    Handler.quiet = not a.verbose
    if not categories.MANIFEST.exists():
        sys.exit(f"{categories.MANIFEST} missing: run python3 tools/upscale/categories.py")
    for line in pickmod.spread():
        print("picks.json " + line, flush=True)
    d = pickmod.duplicates()
    pickmod.DUPLICATES.write_text(json.dumps(d, indent=1) + "\n")
    print(f"identical copies: {d['groups']} groups, {d['files']} files, byte-verified: {d['all_verified']} "
          f"({pickmod.DUPLICATES})", flush=True)
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    except OSError as e:
        sys.exit("cannot listen on 127.0.0.1:%d: %s" % (a.port, e))
    httpd.daemon_threads = True
    print("Upscale playground on http://127.0.0.1:%d/  (Ctrl-C to stop)" % a.port, flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
