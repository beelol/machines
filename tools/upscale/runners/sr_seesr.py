#!/usr/bin/env python3
"""SeeSR (cswry/SeeSR, Apache-2.0), sd-turbo variant: SeeSR ControlNet + UNet on the sd-turbo base.

Follows test_seesr_turbo.py with its defaults: DAPE (RAM swin-L + DAPE LoRA) tags the input and gives
the image embeddings the ControlNet needs; repo prompt suffix "clean, high-resolution, 8k", negative
prompt "dotted, noise, blur, lowres, smooth"; 2 steps from the LR latent, guidance 1.0, AdaIN colour
fix. Inputs are already canvas-padded by backends.ExternalBackend.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

BASE = common.MODELS / "hf/sd-turbo"
SEESR = common.MODELS / "gdrive/SeeSR/seesr"
RAM = common.MODELS / "hf/ram/ram_swin_large_14m.pth"
DAPE = common.EXT / "OSEDiff/preset/models/DAPE.pth"  # same file (MD5) as SeeSR's DAPE release
FEAT = common.MODELS / "hf/sd21-base/feature_extractor"  # sd-turbo ships none; generic CLIP config


def add_args(ap):
    ap.add_argument("--steps", type=int, default=2)
    ap.add_argument("--prompt", default="")
    ap.add_argument("--added-prompt", default="clean, high-resolution, 8k")
    ap.add_argument("--negative-prompt", default="dotted, noise, blur, lowres, smooth")


def build(args, device):
    import torch
    common.enter_repo("SeeSR")
    from diffusers import AutoencoderKL, DDPMScheduler
    from transformers import CLIPImageProcessor, CLIPTextModel, CLIPTokenizer
    from models.controlnet import ControlNetModel
    from models.unet_2d_condition import UNet2DConditionModel
    from pipelines.pipeline_seesr import StableDiffusionControlNetPipeline
    from ram.models.ram_lora import ram
    b = str(BASE)
    unet = UNet2DConditionModel.from_pretrained_orig(b, str(SEESR), subfolder="unet", use_image_cross_attention=True)
    pipe = StableDiffusionControlNetPipeline(
        vae=AutoencoderKL.from_pretrained(b, subfolder="vae"),
        text_encoder=CLIPTextModel.from_pretrained(b, subfolder="text_encoder"),
        tokenizer=CLIPTokenizer.from_pretrained(b, subfolder="tokenizer"),
        feature_extractor=CLIPImageProcessor.from_pretrained(str(FEAT)), unet=unet,
        controlnet=ControlNetModel.from_pretrained(str(SEESR), subfolder="controlnet"),
        scheduler=DDPMScheduler.from_pretrained(b, subfolder="scheduler"), safety_checker=None,
        requires_safety_checker=False)
    pipe._init_tiled_vae(encoder_tile_size=1024, decoder_tile_size=224)
    for mod in (pipe.vae, pipe.text_encoder, pipe.unet, pipe.controlnet):
        mod.requires_grad_(False)
        mod.to(device, dtype=torch.float32)
    tagger = ram(pretrained=str(RAM), pretrained_condition=str(DAPE), image_size=384, vit="swin_l")
    tagger.eval().to(device)
    return {"pipe": pipe, "tagger": tagger, "device": device}


def run(m, args, im):
    import torch
    from torchvision import transforms
    from ram import inference_ram
    from utils.wavelet_color_fix import adain_color_fix
    lq = transforms.ToTensor()(im).unsqueeze(0).to(m["device"])
    lq = transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225])(transforms.Resize((384, 384))(lq))
    tags = inference_ram(lq, m["tagger"])[0]
    ram_states = m["tagger"].generate_image_embeds(lq)
    prompt = f"{tags}, {args.prompt}," + args.added_prompt
    print(f"[seesr] prompt: {prompt}", file=sys.stderr)
    up = im.resize((im.width * 4, im.height * 4))  # repo default resample (bicubic); canvas is a multiple of 8
    gen = torch.Generator(device=m["device"]).manual_seed(args.seed)
    ns = type("A", (), dict(blending_alpha=1.0, start_steps=999, start_point="lr", latent_tiled_size=96,
                            latent_tiled_overlap=32, vae_decoder_tiled_size=224, vae_encoder_tiled_size=1024))()
    with torch.no_grad():
        out = m["pipe"](prompt, up, num_inference_steps=args.steps, generator=gen, height=up.height, width=up.width,
                        guidance_scale=1.0, negative_prompt=args.negative_prompt, conditioning_scale=1.0,
                        start_point="lr", ram_encoder_hidden_states=ram_states, latent_tiled_size=96,
                        latent_tiled_overlap=32, args=ns).images[0]
    return adain_color_fix(out, up)


if __name__ == "__main__":
    sys.exit(common.main(build, run, add_args, __doc__))
