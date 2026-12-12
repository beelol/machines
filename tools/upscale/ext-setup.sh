#!/bin/sh
# Set up the diffusion SR models (registry kind "external", see knowledge/texture-upscaling.md).
# DOWNLOADS ~35 GB (repos, venvs, weights); run only with owner approval. Idempotent.
#
#   tools/upscale/ext-setup.sh            clone + patch repos, create venvs, fetch weights
#
# Repos: tools/upscale/ext/<name> at the pinned commit, with runners/patches/<name>.patch applied
# (CUDA -> SR_DEVICE (mps), missing A1111 module stub, MPS float64, local BERT path).
# Weights: ~/models/diffusion-sr (DIFFUSION_SR_MODELS). TSD-SR is not set up: its SD3-medium base is
# gated on Hugging Face (licence acceptance needed by the owner).
set -eu
HERE="$( cd "$( dirname "$0" )" && pwd )"
EXT="$HERE/ext"
M="${DIFFUSION_SR_MODELS:-$HOME/models/diffusion-sr}"
mkdir -p "$EXT" "$M"

repo() { # name github-path commit
	d="$EXT/$1"
	if [ ! -d "$d/.git" ]; then
		git clone -q https://github.com/$2 "$d"
		git -C "$d" checkout -q "$3"
		[ -s "$HERE/runners/patches/$1.patch" ] && git -C "$d" apply "$HERE/runners/patches/$1.patch"
	fi
	echo "$1: $(git -C "$d" rev-parse --short HEAD)"
}
repo PiSA-SR csslc/PiSA-SR 9c76e12e261d1980148738a0cff41e5e27d18c9f
repo OSEDiff cswry/OSEDiff cdd3b7b04850fa9bb7faf8f2187edd279cc96507
repo SeeSR cswry/SeeSR b13b8ac3bbcc6b9a6baa970ee5349628070877ee
repo HYPIR XPixelGroup/HYPIR b61d107c6cef38f01a93c7833558869731cfa8c1
repo InvSR zsyOAOA/InvSR 609788cd076f1990e38d3912092ca67286e1e0bc
repo DiffBIR XPixelGroup/DiffBIR 5c2d6c177c3f2965e6d33a32931248d242ef7b3d

venv() { # name packages...
	v="$EXT/.venv-$1"; shift
	[ -x "$v/bin/python" ] && return 0
	uv venv -q --python 3.11 "$v"
	uv pip install -q --python "$v/bin/python" torch torchvision "$@"
}
COMMON='einops pillow numpy<2 opencv-python-headless scipy pyyaml safetensors'
# PiSA-SR + OSEDiff (diffusers 0.25 API), SeeSR (0.21), HYPIR (0.32), InvSR (vendored diffusers), DiffBIR (none)
venv sd025 diffusers==0.25.1 transformers==4.38.2 peft==0.9.0 huggingface_hub==0.25.2 accelerate==0.27.2 timm fairscale loralib $COMMON
venv seesr diffusers==0.21.4 transformers==4.38.2 huggingface_hub==0.25.2 accelerate==0.27.2 timm fairscale loralib $COMMON
venv hypir diffusers==0.32.2 transformers==4.49.0 peft==0.14.0 accelerate==1.4.0 omegaconf tqdm einops pillow numpy safetensors
if [ ! -x "$EXT/.venv-invsr/bin/python" ]; then
	venv invsr transformers==4.44.2 huggingface_hub==0.25.2 accelerate==0.34.2 omegaconf loguru python-box timm sentencepiece scikit-image albumentations==1.4.18 $COMMON
	uv pip install -q --python "$EXT/.venv-invsr/bin/python" --no-deps -e "$EXT/InvSR"
fi
venv diffbir omegaconf==2.3.0 accelerate==0.28.0 timm==0.9.16 open_clip_torch==2.24.0 transformers==4.37.2 ftfy regex lpips pandas torchsde facexlib==0.3.0 $COMMON

hf() { uvx --from huggingface_hub hf download "$@" >/dev/null; }
SDFILES='model_index.json scheduler/scheduler_config.json text_encoder/config.json text_encoder/model.safetensors tokenizer/merges.txt tokenizer/special_tokens_map.json tokenizer/tokenizer_config.json tokenizer/vocab.json unet/config.json unet/diffusion_pytorch_model.safetensors vae/config.json vae/diffusion_pytorch_model.safetensors'
# stabilityai/stable-diffusion-2-1-base was removed from Hugging Face; OSEDiff's README points to this mirror.
hf Manojb/stable-diffusion-2-1-base $SDFILES feature_extractor/preprocessor_config.json --local-dir "$M/hf/sd21-base"
hf stabilityai/sd-turbo $SDFILES LICENSE.md --local-dir "$M/hf/sd-turbo"
hf xinyu1205/recognize-anything ram_swin_large_14m.pth --repo-type space --local-dir "$M/hf/ram"
hf google-bert/bert-base-uncased vocab.txt tokenizer_config.json config.json --local-dir "$M/hf/bert-base-uncased"
hf lxq007/HYPIR HYPIR_sd2.pth --local-dir "$M/hf/HYPIR"
hf OAOA/InvSR noise_predictor_sd_turbo_v5.pth LICENSE --local-dir "$M/hf/InvSR"
hf lxq007/DiffBIR-v2 DiffBIR_v2.1.pt sd2.1-base-zsnr-laionaes5.ckpt realesrgan_s4_swinir_100k.pth --local-dir "$M/hf/DiffBIR-v2"
mkdir -p "$EXT/DiffBIR/weights"
for f in DiffBIR_v2.1.pt sd2.1-base-zsnr-laionaes5.ckpt realesrgan_s4_swinir_100k.pth; do ln -sf "$M/hf/DiffBIR-v2/$f" "$EXT/DiffBIR/weights/$f"; done
# Google Drive releases (README links). OSEDiff's osediff.pkl and DAPE.pth ship in its repo.
[ -f "$M/gdrive/PiSA-SR/pisa_sr.pkl" ] || uvx gdown --folder https://drive.google.com/drive/folders/1oLetijWNd59xwJE5oU-eXylQBifxWdss -O "$M/gdrive/PiSA-SR"
[ -d "$M/gdrive/SeeSR/seesr/unet" ] || uvx gdown --folder https://drive.google.com/drive/folders/12HXrRGEXUAnmHRaf0bIn-S8XSK4Ku0JO -O "$M/gdrive/SeeSR"
echo "done; check with: python3 $HERE/models.py"
