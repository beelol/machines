"""Pluggable upscale backends.

Every backend takes an RGB uint8 numpy array (H, W, 3) and returns (H*s, W*s, 3).
Alpha is never sent to a backend: the pipeline upscales alpha itself (see pipeline.py).

    nearest           Pillow NEAREST (placeholder, exact pixel copy)
    lanczos           Pillow LANCZOS, falls back to ImageMagick `magick` if Pillow is missing
    realesrgan-ncnn   external `realesrgan-ncnn-vulkan` binary (NOT installed; owner approval)
    esrgan-torch      in-process PyTorch (already installed for python3.11) running ESRGAN /
                      Real-ESRGAN / SRVGGNetCompact .pth weights (weights NOT on disk; owner approval)
    spandrel          in-process PyTorch via spandrel (tools/upscale/.venv): any arch spandrel knows
                      (DAT2, RealPLKSR, SwinIR, ESRGAN, ...) from .pth/.safetensors; MPS with a
                      per-model CPU fallback
    external          per-model runner script in its own venv (diffusion SR repos in tools/upscale/ext;
                      runners/), kept alive across calls; small inputs are mirror-padded onto a canvas
    vtsr              macOS VideoToolbox super-resolution via tools/upscale/vtsr (see vtsr/README)
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent


class BackendUnavailable(RuntimeError):
    pass


class Backend:
    name = "base"
    #: True if the backend is safe to run in several processes at once
    parallel_ok = True

    def __init__(self, **opts):
        self.opts = opts

    def check(self):
        """Raise BackendUnavailable with a precise message if the backend cannot run."""

    def settings(self) -> dict:
        return {}

    def upscale(self, rgb: np.ndarray, scale: int) -> np.ndarray:
        raise NotImplementedError


class NearestBackend(Backend):
    name = "nearest"

    def upscale(self, rgb, scale):
        return np.repeat(np.repeat(rgb, scale, axis=0), scale, axis=1)


class LanczosBackend(Backend):
    name = "lanczos"

    def upscale(self, rgb, scale):
        h, w = rgb.shape[:2]
        im = Image.fromarray(rgb, "RGB").resize((w * scale, h * scale), Image.LANCZOS)
        return np.asarray(im, dtype=np.uint8)


class MagickLanczosBackend(Backend):
    """ImageMagick resize; kept for machines without Pillow."""
    name = "magick-lanczos"

    def check(self):
        if not shutil.which("magick"):
            raise BackendUnavailable("ImageMagick `magick` not found on PATH")

    def upscale(self, rgb, scale):
        h, w = rgb.shape[:2]
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td, "in.png"), Path(td, "out.png")
            Image.fromarray(rgb, "RGB").save(src)
            subprocess.run(["magick", str(src), "-filter", "Lanczos", "-resize", f"{w * scale}x{h * scale}!",
                            str(dst)], check=True, capture_output=True)
            return np.asarray(Image.open(dst).convert("RGB"), dtype=np.uint8)


# ---------------------------------------------------------------- Real-ESRGAN (ncnn) ---

REALESRGAN_NATIVE_SCALES = {
    # model name (-n)            supported -s values
    "realesrgan-x4plus": (4,),
    "realesrgan-x4plus-anime": (4,),
    "realesr-animevideov3": (2, 3, 4),
}


class RealEsrganNcnnBackend(Backend):
    """Adapter for https://github.com/xinntao/Real-ESRGAN-ncnn-vulkan (not installed here).

    Options: binary (default: $REALESRGAN_NCNN or `realesrgan-ncnn-vulkan` on PATH),
             model (default realesrgan-x4plus), models_dir (-m), tile (-t), gpu (-g).
    For a model without a native 2x, it runs at 4x and downsamples with Lanczos.
    """
    name = "realesrgan-ncnn"
    parallel_ok = False  # one GPU process at a time

    def _binary(self):
        cand = self.opts.get("binary") or os.environ.get("REALESRGAN_NCNN") or "realesrgan-ncnn-vulkan"
        path = shutil.which(cand) or (cand if Path(cand).is_file() else None)
        return path

    def check(self):
        if not self._binary():
            raise BackendUnavailable(
                "realesrgan-ncnn-vulkan is not installed. It needs owner approval to download "
                "(see knowledge/texture-upscaling.md, 'Needs owner approval'). Then pass "
                "--backend-opt binary=/path/to/realesrgan-ncnn-vulkan --backend-opt models_dir=/path/to/models")
        md = self.opts.get("models_dir")
        model = self.opts.get("model", "realesrgan-x4plus")
        if md and not Path(md, model + ".param").exists():
            raise BackendUnavailable(f"model files {model}.param/.bin not found in {md}")

    def settings(self):
        return {k: self.opts.get(k) for k in ("model", "tile") if self.opts.get(k)} | {
            "model": self.opts.get("model", "realesrgan-x4plus")}

    def command(self, src: Path, dst: Path, scale: int) -> list[str]:
        cmd = [self._binary() or "realesrgan-ncnn-vulkan", "-i", str(src), "-o", str(dst),
               "-n", self.opts.get("model", "realesrgan-x4plus"), "-s", str(scale), "-f", "png"]
        if self.opts.get("models_dir"):
            cmd += ["-m", str(self.opts["models_dir"])]
        if self.opts.get("tile"):
            cmd += ["-t", str(self.opts["tile"])]
        if self.opts.get("gpu") is not None:
            cmd += ["-g", str(self.opts["gpu"])]
        return cmd

    def upscale(self, rgb, scale):
        self.check()
        model = self.opts.get("model", "realesrgan-x4plus")
        native = REALESRGAN_NATIVE_SCALES.get(model, (4,))
        run_scale = scale if scale in native else max(native)
        h, w = rgb.shape[:2]
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td, "in.png"), Path(td, "out.png")
            Image.fromarray(rgb, "RGB").save(src)
            proc = subprocess.run(self.command(src, dst, run_scale), capture_output=True, text=True)
            if proc.returncode != 0 or not dst.exists():
                raise RuntimeError(f"realesrgan-ncnn-vulkan failed ({proc.returncode}): {proc.stderr[-500:]}")
            im = Image.open(dst).convert("RGB")
        if im.size != (w * scale, h * scale):
            im = im.resize((w * scale, h * scale), Image.LANCZOS)
        return np.asarray(im, dtype=np.uint8)


# ---------------------------------------------------------------- ESRGAN in PyTorch ---

class EsrganTorchBackend(Backend):
    """Runs ESRGAN-family .pth weights with the PyTorch already installed for python3.11.

    No pip packages are needed: the network definitions live in esrgan_arch.py.
    Options: weights=/path/model.pth (required), device=mps|cpu, tile=192.
    """
    name = "esrgan-torch"
    parallel_ok = False

    _cache: dict = {}

    def check(self):
        try:
            import torch  # noqa: F401
        except ImportError as exc:
            raise BackendUnavailable(f"PyTorch not importable in this interpreter: {exc}")
        wp = self.opts.get("weights")
        if not wp:
            raise BackendUnavailable("esrgan-torch needs --backend-opt weights=/path/to/model.pth "
                                     "(no ESRGAN weights exist on this machine; download needs owner approval)")
        if not Path(wp).is_file():
            raise BackendUnavailable(f"weights file not found: {wp}")

    def settings(self):
        wp = self.opts.get("weights", "")
        return {"weights": Path(wp).name, "tile": int(self.opts.get("tile", 192))}

    def _model(self):
        import torch
        import esrgan_arch
        key = (self.opts.get("weights"), self.opts.get("device"))
        if key not in self._cache:
            dev = self.opts.get("device") or ("mps" if torch.backends.mps.is_available() else "cpu")
            net, native_scale = esrgan_arch.load(self.opts["weights"])
            self._cache[key] = (net.to(dev).eval(), native_scale, dev)
        return self._cache[key]

    def upscale(self, rgb, scale):
        import torch
        self.check()
        net, native, dev = self._model()
        x = torch.from_numpy(rgb.astype(np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0).to(dev)
        tile = int(self.opts.get("tile", 192))
        with torch.no_grad():
            y = _tiled(net, x, native, tile, overlap=16)
        out = (y.squeeze(0).permute(1, 2, 0).clamp(0, 1).cpu().numpy() * 255.0 + 0.5).astype(np.uint8)
        h, w = rgb.shape[:2]
        if out.shape[:2] != (h * scale, w * scale):
            out = np.asarray(Image.fromarray(out).resize((w * scale, h * scale), Image.LANCZOS))
        return out


def _tiled(net, x, s, tile, overlap):
    import torch
    _, c, h, w = x.shape
    if h <= tile and w <= tile:
        return net(x)
    out = torch.zeros((1, c, h * s, w * s), device=x.device)
    for y0 in range(0, h, tile):
        for x0 in range(0, w, tile):
            ya, xa = max(0, y0 - overlap), max(0, x0 - overlap)
            yb, xb = min(h, y0 + tile + overlap), min(w, x0 + tile + overlap)
            part = net(x[:, :, ya:yb, xa:xb])
            ty, tx = (y0 - ya) * s, (x0 - xa) * s
            th, tw = (min(h, y0 + tile) - y0) * s, (min(w, x0 + tile) - x0) * s
            out[:, :, y0 * s:y0 * s + th, x0 * s:x0 * s + tw] = part[:, :, ty:ty + th, tx:tx + tw]
    return out


# ---------------------------------------------------------------- spandrel ---

class SpandrelBackend(Backend):
    """Any architecture spandrel supports (DAT2, RealPLKSR, SwinIR, ESRGAN, ...), .pth or .safetensors.

    Options: weights=/path (required), device=mps|cpu (default: MPS if it passes the probe),
             tile=320 (input px; every padded 3D/terrain texture fits, larger inputs are tiled with 16 px overlap).
    MPS check, once per weights file: a fixed 48x48 probe runs on MPS and on CPU. If MPS raises,
    returns NaN, or differs from CPU by more than max(2/255, 1.5 x the model's own run-to-run
    noise on CPU) anywhere, that model runs on CPU instead (logged). Stochastic models (AuraSR's
    GAN noise) are seeded before every call, so a texture always gives the same output on one
    device. A later MPS error during a job also switches that model to CPU and retries the job.
    """
    name = "spandrel"
    parallel_ok = False

    _cache: dict = {}

    def check(self):
        try:
            import torch  # noqa: F401
            import spandrel  # noqa: F401
        except ImportError as exc:
            raise BackendUnavailable(f"spandrel/torch not importable ({exc}); create tools/upscale/.venv "
                                     "(see knowledge/texture-upscaling.md)")
        wp = self.opts.get("weights")
        if not wp:
            raise BackendUnavailable("spandrel needs --backend-opt weights=/path/to/model.pth|.safetensors")
        if not Path(wp).is_file():
            raise BackendUnavailable(f"weights file not found: {wp}")

    def settings(self):
        return {"weights": Path(self.opts.get("weights", "")).name, "tile": int(self.opts.get("tile", 320))}

    @staticmethod
    def _run(desc, x, tile, seed=0):
        import torch
        torch.manual_seed(seed)  # stochastic models (AuraSR) give repeatable output
        with torch.inference_mode():
            return _tiled(desc, x, desc.scale, tile, overlap=16)

    def _probe_mps(self, desc) -> str:
        import sys
        import torch
        g = torch.Generator().manual_seed(0)
        x = torch.rand((1, 3, 48, 48), generator=g)
        try:
            ref = self._run(desc.to("cpu"), x, 1 << 30)
            noise = float((self._run(desc, x, 1 << 30, seed=1) - ref).abs().max())
            got = self._run(desc.to("mps"), x.to("mps"), 1 << 30).cpu()
            diff = float((got - ref).abs().max())
            if not torch.isfinite(got).all() or diff > max(2 / 255, 1.5 * noise):
                return f"MPS output differs from CPU (max {diff * 255:.1f}/255, CPU noise {noise * 255:.1f}/255)"
            if noise:
                print(f"[spandrel] stochastic model: CPU run-to-run {noise * 255:.1f}/255, "
                      f"MPS vs CPU {diff * 255:.1f}/255", file=sys.stderr)
            return ""
        except Exception as exc:  # noqa: BLE001  any MPS failure means CPU for this model
            return f"MPS failed: {type(exc).__name__}: {str(exc)[:200]}"

    def _model(self):
        import sys
        import torch
        from spandrel import ImageModelDescriptor, ModelLoader
        key = self.opts["weights"]
        if key not in self._cache:
            desc = ModelLoader().load_from_file(key)
            if not isinstance(desc, ImageModelDescriptor):
                raise RuntimeError(f"{key}: not a single-image model ({type(desc).__name__})")
            desc.eval()
            dev = self.opts.get("device")
            if not dev:
                dev = "cpu"
                if torch.backends.mps.is_available():
                    why = self._probe_mps(desc)
                    dev = "cpu" if why else "mps"
                    if why:
                        print(f"[spandrel] {Path(key).name}: {why}; using CPU", file=sys.stderr)
            desc.to(dev)
            print(f"[spandrel] {Path(key).name}: {desc.architecture.name} x{desc.scale} on {dev}", file=sys.stderr)
            self._cache[key] = desc
        return self._cache[key]

    def device(self) -> str:
        return str(self._model().device)

    def upscale(self, rgb, scale):
        import sys
        import torch
        self.check()
        desc = self._model()
        tile = int(self.opts.get("tile", 320))
        x = torch.from_numpy(rgb.astype(np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0)
        try:
            y = self._run(desc, x.to(desc.device), tile)
        except Exception as exc:  # noqa: BLE001
            if desc.device.type != "mps":
                raise
            print(f"[spandrel] {Path(self.opts['weights']).name}: MPS error ({type(exc).__name__}: "
                  f"{str(exc)[:160]}); switching this model to CPU", file=sys.stderr)
            desc.to("cpu")
            y = self._run(desc, x, tile)
        out = (y.squeeze(0).permute(1, 2, 0).clamp(0, 1).float().cpu().numpy() * 255.0 + 0.5).astype(np.uint8)
        h, w = rgb.shape[:2]
        if out.shape[:2] != (h * scale, w * scale):
            out = np.asarray(Image.fromarray(out).resize((w * scale, h * scale), Image.LANCZOS))
        return out


# ---------------------------------------------------------------- external runners ---

class ExternalBackend(Backend):
    """A per-model runner script in its own venv (registry kind "external"; tools/upscale/runners/).

    Used for the diffusion SR models cloned under tools/upscale/ext/, whose pinned dependencies
    conflict with .venv. The runner is started once (`--serve`) and kept alive; each call writes the
    RGB input as a PNG into a fresh directory and asks the runner to upscale that directory.

    Canvas: these models work on ~128-512 px inputs (SD latents at 1/8 of the 4x output), while the
    padded textures are 16-144 px. Each input is mirror-padded (np.pad 'symmetric', centred) to at
    least `canvas` px per side and to a multiple of `multiple` px, upscaled, and the centre is cropped
    back to exactly 4x of the input. The pipeline's own wrap/mirror padding, bleed, alpha and crop
    run unchanged around this. The runner must return exactly 4x of the canvas or the job fails.

    Options: runner=runners/x.py, python=ext/.venv-x/bin/python (relative to tools/upscale),
             args="--flag value ..." (passed to the runner), canvas=128, multiple=16, device=mps|cpu.
    """
    name = "external"
    parallel_ok = False

    _procs: dict = {}

    def _path(self, key):
        p = Path(self.opts.get(key, ""))
        return p if p.is_absolute() else HERE / p

    def check(self):
        for key in ("runner", "python"):
            if not self.opts.get(key) or not self._path(key).exists():
                raise BackendUnavailable(f"external: {key} {self._path(key)} missing; see tools/upscale/ext-setup.sh")

    def settings(self):
        return {"runner": Path(self.opts.get("runner", "")).name, "args": self.opts.get("args", ""),
                "canvas": int(self.opts.get("canvas", 128)), "multiple": int(self.opts.get("multiple", 16))}

    def _proc(self):
        import atexit
        import json
        import shlex
        import sys
        key = (self.opts.get("runner"), self.opts.get("args", ""), self.opts.get("device", ""))
        p = self._procs.get(key)
        if p is None or p.poll() is not None:
            cmd = [str(self._path("python")), str(self._path("runner")), "--serve", *shlex.split(self.opts.get("args", ""))]
            if self.opts.get("device"):
                cmd += ["--device", self.opts["device"]]
            print(f"[external] starting {' '.join(cmd[1:])}", file=sys.stderr)
            p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
            line = p.stdout.readline()
            if line.strip() != "READY":
                raise RuntimeError(f"external runner did not start (exit {p.poll()}); see stderr above")
            p.last = {}
            self._procs[key] = p

            def stop(p=p):
                if p.poll() is None:
                    print(f"[external] {Path(self.opts['runner']).name} {self.opts.get('args', '')}: "
                          f"{json.dumps(p.last)}", file=sys.stderr)
                    p.stdin.close()
                    p.wait(timeout=60)
            atexit.register(stop)
        return p

    def upscale(self, rgb, scale):
        import json
        if scale != 4:
            raise RuntimeError(f"external runners are 4x only (asked for {scale}x)")
        h, w = rgb.shape[:2]
        canvas, mult = int(self.opts.get("canvas", 128)), int(self.opts.get("multiple", 16))
        ch = max(canvas, -(-h // mult) * mult)
        cw = max(canvas, -(-w // mult) * mult)
        top, left = (ch - h) // 2, (cw - w) // 2
        big = np.pad(rgb, ((top, ch - h - top), (left, cw - w - left), (0, 0)), mode="symmetric")
        p = self._proc()
        with tempfile.TemporaryDirectory(prefix="sr-ext-") as td:
            src, dst = Path(td, "in"), Path(td, "out")
            src.mkdir()
            Image.fromarray(big, "RGB").save(src / "t.png")
            p.stdin.write(json.dumps({"in": str(src), "out": str(dst)}) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
            if not line:
                raise RuntimeError(f"external runner exited ({p.poll()})")
            reply = json.loads(line)
            if not reply.get("ok"):
                raise RuntimeError(f"external runner: {reply.get('error')}")
            p.last = reply
            out = np.asarray(Image.open(dst / "t.png").convert("RGB"), dtype=np.uint8)
        if out.shape[:2] != (ch * scale, cw * scale):
            raise RuntimeError(f"external runner returned {out.shape[:2]} for canvas {(ch, cw)} x{scale}")
        return out[top * scale:(top + h) * scale, left * scale:(left + w) * scale]


# ---------------------------------------------------------------- VideoToolbox ---

VTSR_BIN = HERE / "vtsr" / "build" / "vtsr"


class VtsrBackend(Backend):
    """macOS VideoToolbox ML super-resolution through the Swift helper in tools/upscale/vtsr.

    Options: mode=lowlatency|full (default lowlatency). The helper refuses to run (exit 3) if the
    framework reports that a model download would be required; it never requests a download.
    """
    name = "vtsr"
    parallel_ok = False

    def check(self):
        if not VTSR_BIN.exists():
            raise BackendUnavailable(f"{VTSR_BIN} not built; run tools/upscale/vtsr/build.sh")

    def settings(self):
        return {"mode": self.opts.get("mode", "lowlatency")}

    def upscale(self, rgb, scale):
        self.check()
        h, w = rgb.shape[:2]
        # The low-latency scaler only accepts 96..960 px inputs and offers x4 only from ~128 px
        # (see .run/upscale/vtsr-probe.json); mirror-pad small textures up and crop afterwards.
        min_side = int(self.opts.get("min_side", 128))
        ph, pw = max(0, min_side - h), max(0, min_side - w)
        if ph or pw:
            rgb = np.pad(rgb, ((0, ph), (0, pw), (0, 0)), mode="symmetric")
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td, "in.png"), Path(td, "out.png")
            Image.fromarray(rgb, "RGB").save(src)
            proc = subprocess.run([str(VTSR_BIN), "upscale", "--mode", self.opts.get("mode", "lowlatency"),
                                   "--scale", str(scale), str(src), str(dst)], capture_output=True, text=True)
            if proc.returncode != 0 or not dst.exists():
                raise RuntimeError(f"vtsr failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-600:]}")
            out = np.asarray(Image.open(dst).convert("RGB"), dtype=np.uint8)
        out = out[: h * scale, : w * scale]
        if out.shape[:2] != (h * scale, w * scale):
            raise RuntimeError(f"vtsr returned {out.shape[:2]} for {(h, w)} x{scale}")
        return out


BACKENDS = {b.name: b for b in (NearestBackend, LanczosBackend, MagickLanczosBackend,
                                 RealEsrganNcnnBackend, EsrganTorchBackend, SpandrelBackend, ExternalBackend,
                                 VtsrBackend)}


def make(name: str, **opts) -> Backend:
    if name not in BACKENDS:
        raise SystemExit(f"unknown backend {name!r}; choose from {', '.join(BACKENDS)}")
    return BACKENDS[name](**opts)
