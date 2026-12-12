#!/usr/bin/env python3
"""HYPIR (XPixelGroup/HYPIR; HYPIR Software License, NON-COMMERCIAL): one-step SD2.1-base with a rank-256 LoRA.

Settings from the README inference command (model_t 200, coeff_t 200, rank 256, patch 512, stride 256,
scale_by factor 4) with an empty prompt; HYPIR has no tagger (its demo writes prompts with a VLM).
bf16 as the repo; wavelet colour reconstruction is part of its enhance(). Inputs are already
canvas-padded by backends.ExternalBackend.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SD = common.MODELS / "hf/sd21-base"
WEIGHTS = common.MODELS / "hf/HYPIR/HYPIR_sd2.pth"
LORA = "to_k to_q to_v to_out.0 conv conv1 conv2 conv_shortcut conv_out proj_in proj_out ff.net.2 ff.net.0.proj".split()


def add_args(ap):
    ap.add_argument("--prompt", default="")
    ap.add_argument("--model-t", type=int, default=200)
    ap.add_argument("--coeff-t", type=int, default=200)


def build(args, device):
    common.enter_repo("HYPIR")
    from HYPIR.enhancer.sd2 import SD2Enhancer
    model = SD2Enhancer(base_model_path=str(SD), weight_path=str(WEIGHTS), lora_modules=LORA, lora_rank=256,
                        model_t=args.model_t, coeff_t=args.coeff_t, device=device)
    model.init_models()
    return model


def run(model, args, im):
    import torch
    import torchvision.transforms.functional as F
    lq = F.to_tensor(im).unsqueeze(0)
    out = model.enhance(lq=lq, prompt=args.prompt, scale_by="factor", upscale=4, patch_size=512, stride=256,
                        return_type="pil")[0]
    return out


if __name__ == "__main__":
    sys.exit(common.main(build, run, add_args, __doc__))
