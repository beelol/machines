"""Shared harness for the diffusion-SR runner scripts (registry kind "external", backends.ExternalBackend).

A runner upscales every RGB PNG in a directory by exactly 4x into another directory (same names):

    <venv python> tools/upscale/runners/sr_<model>.py IN_DIR OUT_DIR [model options]
    <venv python> tools/upscale/runners/sr_<model>.py --serve [model options]

(sr_ prefix: a runner named like its repo's package, e.g. diffbir.py, would shadow that package.)

--serve loads the model once, prints READY, then reads one JSON request per stdin line
({"in": DIR, "out": DIR}) and answers one JSON line ({"ok": true, "n": 3, "secs": 4.2, ...} or
{"ok": false, "error": "..."}). Only the protocol goes to stdout; the repos' own prints go to stderr.
Every image is processed with the same seed, so a texture always gives the same output on one device.

Each runner provides build(args, device) -> model and run(model, args, pil_rgb) -> pil_rgb (4x).
The device is MPS unless --device cpu (or SR_DEVICE=cpu) is given; the patched repos read SR_DEVICE.
"""

from __future__ import annotations

import argparse
import json
import os
import resource
import sys
import time
from pathlib import Path

EXT = Path(__file__).resolve().parent.parent / "ext"
MODELS = Path(os.path.expanduser(os.environ.get("DIFFUSION_SR_MODELS", "~/models/diffusion-sr")))


def enter_repo(name: str) -> Path:
    """cd into tools/upscale/ext/<name> and put it first on sys.path (the repos import relative to cwd)."""
    repo = EXT / name
    if not repo.is_dir():
        raise SystemExit(f"{repo} missing; see tools/upscale/ext-setup.sh")
    os.chdir(repo)
    sys.path.insert(0, str(repo))
    return repo


def _cpu_torch_load():
    """Checkpoints saved on CUDA: load them onto the CPU unless a map_location is given. weights_only is
    forced to True (also where a repo asks for False), so a downloaded checkpoint cannot run pickled code."""
    import functools
    import torch
    orig = torch.load

    @functools.wraps(orig)
    def load(*a, **k):
        if len(a) < 2:
            k.setdefault("map_location", "cpu")
        k["weights_only"] = True
        return orig(*a, **k)
    torch.load = load


class Stats:
    def __init__(self, device: str):
        self.device = device
        self.mps_peak = 0

    def sample(self):
        if self.device == "mps":
            import torch
            self.mps_peak = max(self.mps_peak, torch.mps.driver_allocated_memory())

    def as_dict(self):
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # bytes on macOS
        return {"device": self.device, "peak_rss_mb": round(rss / 2**20), "peak_mps_mb": round(self.mps_peak / 2**20)}


def process_dir(model, args, run, src: Path, dst: Path, stats: Stats) -> int:
    import torch
    from PIL import Image
    dst.mkdir(parents=True, exist_ok=True)
    n = 0
    for p in sorted(src.glob("*.png")):
        im = Image.open(p).convert("RGB")
        torch.manual_seed(args.seed)
        out = run(model, args, im)
        want = (im.width * 4, im.height * 4)
        if out.size != want:
            raise RuntimeError(f"{p.name}: runner returned {out.size}, expected exactly {want}")
        out.convert("RGB").save(dst / p.name)
        stats.sample()
        n += 1
    return n


def main(build, run, add_args=None, doc: str = ""):
    ap = argparse.ArgumentParser(description=doc or __doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dirs", nargs="*", metavar="DIR", help="IN_DIR OUT_DIR (one-shot mode)")
    ap.add_argument("--serve", action="store_true", help="stdin/stdout JSON-lines server (used by backends.py)")
    ap.add_argument("--device", default=os.environ.get("SR_DEVICE", "mps"), choices=["mps", "cpu"])
    ap.add_argument("--seed", type=int, default=42)
    if add_args:
        add_args(ap)
    args = ap.parse_args()
    os.environ["SR_DEVICE"] = args.device
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "0")
    _cpu_torch_load()

    proto = None
    if args.serve:
        proto = os.fdopen(os.dup(1), "w", buffering=1)
        os.dup2(2, 1)  # anything the repos print goes to stderr
        sys.stdout = sys.stderr

    t0 = time.time()
    model = build(args, args.device)
    stats = Stats(args.device)
    print(f"[runner] model ready on {args.device} in {time.time() - t0:.1f}s", file=sys.stderr)

    if not args.serve:
        if len(args.dirs) != 2:
            ap.error("give IN_DIR OUT_DIR, or --serve")
        t = time.time()
        n = process_dir(model, args, run, Path(args.dirs[0]), Path(args.dirs[1]), stats)
        print(json.dumps({"ok": True, "n": n, "secs": round(time.time() - t, 2), **stats.as_dict()}))
        return 0

    proto.write("READY\n")
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            req = json.loads(line)
            t = time.time()
            n = process_dir(model, args, run, Path(req["in"]), Path(req["out"]), stats)
            reply = {"ok": True, "n": n, "secs": round(time.time() - t, 3), **stats.as_dict()}
        except Exception as exc:  # noqa: BLE001  reported to the backend, which fails that job
            import traceback
            traceback.print_exc()
            reply = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:400]}"}
        proto.write(json.dumps(reply) + "\n")
    return 0
