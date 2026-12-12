#!/usr/bin/env python3
"""PiSA-SR (csslc/PiSA-SR, Apache-2.0): one-step SD2.1-base with a pixel LoRA and a semantic LoRA.

Follows test_pisasr.py: bicubic 4x of the input, empty prompt (the repo's default), one UNet step,
AdaIN colour fix. --default is the paper's default setting (both LoRAs at 1.0). Without it the two
guidance scales apply: lambda_sem < 1 leans to fidelity (less invented detail), lambda_pix raises
the pixel-level clean-up. Inputs are already canvas-padded by backends.ExternalBackend.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SD = common.MODELS / "hf/sd21-base"
CKPT = common.MODELS / "gdrive/PiSA-SR/pisa_sr.pkl"


def add_args(ap):
    ap.add_argument("--default", action="store_true", help="paper default (lambda_pix = lambda_sem = 1)")
    ap.add_argument("--lambda-pix", type=float, default=1.0)
    ap.add_argument("--lambda-sem", type=float, default=1.0)
    ap.add_argument("--prompt", default="")
    ap.add_argument("--precision", default="fp32", choices=["fp16", "fp32"])


def build(args, device):
    common.enter_repo("PiSA-SR")
    from pisasr import PiSASR_eval
    ns = type("A", (), dict(
        pretrained_model_path=str(SD), pretrained_path=str(CKPT), mixed_precision=args.precision,
        lambda_pix=args.lambda_pix, lambda_sem=args.lambda_sem, default=args.default,
        vae_decoder_tiled_size=224, vae_encoder_tiled_size=1024, latent_tiled_size=96, latent_tiled_overlap=32))()
    model = PiSASR_eval(ns)
    model.set_eval()
    return {"net": model, "device": device}


def run(m, args, im):
    import torch
    import torchvision.transforms.functional as F
    from torchvision import transforms
    from src.my_utils.wavelet_color_fix import adain_color_fix
    lq_im = im.resize((im.width * 4, im.height * 4), resample=3)  # bicubic, as the repo
    with torch.no_grad():
        c_t = F.to_tensor(lq_im).unsqueeze(0).to(m["device"]) * 2 - 1
        _, out = m["net"](args.default, c_t, prompt=args.prompt)
    pil = transforms.ToPILImage()(torch.clip(out[0].float().cpu() * 0.5 + 0.5, 0, 1))
    return adain_color_fix(target=pil, source=lq_im)


if __name__ == "__main__":
    sys.exit(common.main(build, run, add_args, __doc__))
