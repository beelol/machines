#!/usr/bin/env python3
"""InvSR (zsyOAOA/InvSR; S-Lab License 1.0, NON-COMMERCIAL): diffusion inversion on sd-turbo, 1 step.

Follows inference_invsr.py with configs/sample-sd-turbo.yaml: noise_predictor_sd_turbo_v5, 1 step
(timestep 200), fp16 SD pipeline, no colour fix (repo default), 128 px LR chopping. The repo's fixed
prompt ("Cinematic, high-contrast, photo-realistic, 8k ...", also used in training) is replaced by an
empty prompt (--prompt to change). Inputs are already canvas-padded by backends.ExternalBackend.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SD = common.MODELS / "hf/sd-turbo"
CKPT = common.MODELS / "hf/InvSR/noise_predictor_sd_turbo_v5.pth"


def add_args(ap):
    ap.add_argument("--prompt", default="")
    ap.add_argument("--color-fix", default="", choices=["", "wavelet", "ycbcr"])


def build(args, device):
    common.enter_repo("InvSR")
    from omegaconf import OmegaConf
    import sampler_invsr
    sampler_invsr._positive = args.prompt
    cfg = OmegaConf.load("configs/sample-sd-turbo.yaml")
    cfg.timesteps = [200]
    cfg.sd_pipe.params.pretrained_model_name_or_path = str(SD)
    cfg.sd_pipe.params.cache_dir = None
    cfg.model_start.ckpt_path = str(CKPT)
    cfg.bs = 1
    cfg.tiled_vae = True
    cfg.color_fix = args.color_fix
    cfg.basesr.chopping.pch_size = 128
    cfg.basesr.chopping.extra_bs = 8
    return sampler_invsr.InvSamplerSR(cfg)


def run(sampler, args, im):
    import numpy as np
    import torch
    from PIL import Image
    x = torch.from_numpy(np.asarray(im, dtype=np.float32) / 255.0).permute(2, 0, 1).unsqueeze(0)
    res = sampler.sample_func(x.to(common.os.environ["SR_DEVICE"]))[0]
    return Image.fromarray((np.clip(res, 0, 1) * 255.0 + 0.5).astype(np.uint8))


if __name__ == "__main__":
    sys.exit(common.main(build, run, add_args, __doc__))
