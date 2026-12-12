#!/usr/bin/env python3
"""DiffBIR v2.1 (XPixelGroup/DiffBIR, Apache-2.0): SwinIR cleaner (stage 1) + IRControlNet on SD2.1-zsnr.

Runs the repo's own BSRInferenceLoop (task sr, version v2.1) with the README v2.1 settings: cfg 8,
noise_aug 0, the default sampler (edm_dpm++_3m_sde, 10 steps), MPS natively supported by the repo.
Prompts are neutral: no captioner (the README uses LLaVA), empty positive and negative prompts instead
of the repo defaults ("photo-realistic ... 32k" / "painting, illustration, drawing, ... 3D render").
Inputs are already canvas-padded by backends.ExternalBackend.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402


def add_args(ap):
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--cfg", type=float, default=8.0)
    ap.add_argument("--pos-prompt", default="")
    ap.add_argument("--neg-prompt", default="")
    ap.add_argument("--precision", default="fp16", choices=["fp16", "fp32", "bf16"])


def build(args, device):
    common.enter_repo("DiffBIR")  # weights/ holds symlinks to ~/models/diffusion-sr/hf/DiffBIR-v2 (no auto-download)
    import typing
    import torch
    torch.Tuple = typing.Tuple  # removed from current torch; the repo uses it in annotations only
    import inference
    from accelerate.utils import set_seed
    from diffbir.inference import BSRInferenceLoop
    argv = ["--task", "sr", "--upscale", "4", "--version", "v2.1", "--captioner", "none",
            "--pos_prompt", args.pos_prompt, "--neg_prompt", args.neg_prompt, "--cfg_scale", str(args.cfg),
            "--noise_aug", "0", "--steps", str(args.steps), "--device", device, "--precision", args.precision,
            "--seed", str(args.seed), "--input", "unused", "--output", "unused"]
    sys.argv = ["inference.py", *argv]
    a = inference.parse_args()
    set_seed(a.seed)
    return BSRInferenceLoop(a)


def run(loop, args, im):
    from PIL import Image
    from accelerate.utils import set_seed
    set_seed(args.seed)
    with tempfile.TemporaryDirectory(prefix="diffbir-") as td:
        src, dst = Path(td, "in"), Path(td, "out")
        src.mkdir()
        im.save(src / "x.png")
        loop.args.input, loop.args.output = str(src), str(dst)
        loop.run()
        return Image.open(dst / "x.png").convert("RGB").copy()


if __name__ == "__main__":
    sys.exit(common.main(build, run, add_args, __doc__))
