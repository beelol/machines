#!/usr/bin/env python3
"""OSEDiff (cswry/OSEDiff, Apache-2.0): one-step SD2.1-base + LoRA, prompts from its own DAPE tagger.

Follows test_osediff.py: bicubic 4x of the input, DAPE (RAM swin-L + DAPE LoRA) tags it, one UNet step,
AdaIN colour fix against the bicubic input. Inputs are already canvas-padded by backends.ExternalBackend.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

SD = common.MODELS / "hf/sd21-base"
RAM = common.MODELS / "hf/ram/ram_swin_large_14m.pth"


def add_args(ap):
    ap.add_argument("--prompt", default="", help="appended to the DAPE tags (default empty)")
    ap.add_argument("--no-tagger", action="store_true", help="empty prompt instead of DAPE tags")
    ap.add_argument("--precision", default="fp32", choices=["fp16", "fp32"])


def build(args, device):
    import torch
    common.enter_repo("OSEDiff")
    from osediff import OSEDiff_test
    ns = type("A", (), dict(
        pretrained_model_name_or_path=str(SD), osediff_path="preset/models/osediff.pkl",
        mixed_precision=args.precision, merge_and_unload_lora=False, vae_decoder_tiled_size=224,
        vae_encoder_tiled_size=1024, latent_tiled_size=96, latent_tiled_overlap=32))()
    model = OSEDiff_test(ns)
    dape = None
    if not args.no_tagger:
        from ram.models.ram_lora import ram
        dape = ram(pretrained=str(RAM), pretrained_condition="preset/models/DAPE.pth", image_size=384, vit="swin_l")
        dape.eval().to(device, dtype=model.weight_dtype)
    return {"net": model, "dape": dape, "dtype": model.weight_dtype, "device": device}


def run(m, args, im):
    import torch
    from torchvision import transforms
    from my_utils.wavelet_color_fix import adain_color_fix
    from ram import inference_ram
    lq_im = im.resize((im.width * 4, im.height * 4), resample=3)  # bicubic, as the repo
    lq = transforms.ToTensor()(lq_im).unsqueeze(0).to(m["device"])
    prompt = args.prompt
    if m["dape"] is not None:
        ram_in = transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])(
            transforms.Resize((384, 384))(lq)).to(m["dtype"])
        prompt = f"{inference_ram(ram_in, m['dape'])[0]}, {args.prompt},"
    print(f"[osediff] prompt: {prompt}", file=sys.stderr)
    with torch.no_grad():
        out = m["net"](lq * 2 - 1, prompt=prompt)
    pil = transforms.ToPILImage()((out[0].float().cpu() * 0.5 + 0.5).clamp(0, 1))
    return adain_color_fix(target=pil, source=lq_im)


if __name__ == "__main__":
    sys.exit(common.main(build, run, add_args, __doc__))
