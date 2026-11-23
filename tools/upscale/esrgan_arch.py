"""Minimal ESRGAN-family network definitions for the esrgan-torch backend (PyTorch only).

Covers the three weight layouts used by the candidate models:
  * Real-ESRGAN "new" RRDBNet keys (conv_first/body/conv_body/conv_up1/...), weights wrapped in
    {"params_ema": ...} or {"params": ...}: RealESRGAN_x4plus.pth, RealESRGAN_x4plus_anime_6B.pth,
    RealESRGAN_x2plus.pth
  * original ESRGAN "old" keys (model.0 / model.1.sub.N.RDBk.convj.0 / model.3 ...): community
    models such as 4x-UltraSharp.pth, 4x_foolhardy_Remacri.pth (mapped to the new layout here)
  * SRVGGNetCompact (body.N, PReLU): realesr-animevideov3.pth, realesr-general-x4v3.pth

Verified here only with randomly initialised weights (shape/forward pass); no real weights were
available on this machine.
"""

from __future__ import annotations

import re

import torch
from torch import nn
from torch.nn import functional as F


class ResidualDenseBlock(nn.Module):
    def __init__(self, nf=64, gc=32):
        super().__init__()
        self.conv1 = nn.Conv2d(nf, gc, 3, 1, 1)
        self.conv2 = nn.Conv2d(nf + gc, gc, 3, 1, 1)
        self.conv3 = nn.Conv2d(nf + 2 * gc, gc, 3, 1, 1)
        self.conv4 = nn.Conv2d(nf + 3 * gc, gc, 3, 1, 1)
        self.conv5 = nn.Conv2d(nf + 4 * gc, nf, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(0.2, inplace=True)

    def forward(self, x):
        x1 = self.lrelu(self.conv1(x))
        x2 = self.lrelu(self.conv2(torch.cat((x, x1), 1)))
        x3 = self.lrelu(self.conv3(torch.cat((x, x1, x2), 1)))
        x4 = self.lrelu(self.conv4(torch.cat((x, x1, x2, x3), 1)))
        x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
        return x5 * 0.2 + x


class RRDB(nn.Module):
    def __init__(self, nf, gc=32):
        super().__init__()
        self.rdb1 = ResidualDenseBlock(nf, gc)
        self.rdb2 = ResidualDenseBlock(nf, gc)
        self.rdb3 = ResidualDenseBlock(nf, gc)

    def forward(self, x):
        return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x


class RRDBNet(nn.Module):
    def __init__(self, in_ch=3, out_ch=3, scale=4, nf=64, nb=23, gc=32):
        super().__init__()
        self.scale = scale
        unshuffle = {4: 1, 2: 4, 1: 16}[scale]
        self.conv_first = nn.Conv2d(in_ch * unshuffle, nf, 3, 1, 1)
        self.body = nn.Sequential(*[RRDB(nf, gc) for _ in range(nb)])
        self.conv_body = nn.Conv2d(nf, nf, 3, 1, 1)
        self.conv_up1 = nn.Conv2d(nf, nf, 3, 1, 1)
        self.conv_up2 = nn.Conv2d(nf, nf, 3, 1, 1)
        self.conv_hr = nn.Conv2d(nf, nf, 3, 1, 1)
        self.conv_last = nn.Conv2d(nf, out_ch, 3, 1, 1)
        self.lrelu = nn.LeakyReLU(0.2, inplace=True)

    def forward(self, x):
        if self.scale == 2:
            feat = F.pixel_unshuffle(x, 2)
        elif self.scale == 1:
            feat = F.pixel_unshuffle(x, 4)
        else:
            feat = x
        feat = self.conv_first(feat)
        feat = feat + self.conv_body(self.body(feat))
        feat = self.lrelu(self.conv_up1(F.interpolate(feat, scale_factor=2, mode="nearest")))
        feat = self.lrelu(self.conv_up2(F.interpolate(feat, scale_factor=2, mode="nearest")))
        return self.conv_last(self.lrelu(self.conv_hr(feat)))


class SRVGGNetCompact(nn.Module):
    def __init__(self, in_ch=3, out_ch=3, nf=64, num_conv=16, upscale=4):
        super().__init__()
        self.upscale = upscale
        layers = [nn.Conv2d(in_ch, nf, 3, 1, 1), nn.PReLU(num_parameters=nf)]
        for _ in range(num_conv):
            layers += [nn.Conv2d(nf, nf, 3, 1, 1), nn.PReLU(num_parameters=nf)]
        layers.append(nn.Conv2d(nf, out_ch * upscale * upscale, 3, 1, 1))
        self.body = nn.ModuleList(layers)
        self.upsampler = nn.PixelShuffle(upscale)

    def forward(self, x):
        out = x
        for layer in self.body:
            out = layer(out)
        out = self.upsampler(out)
        return out + F.interpolate(x, scale_factor=self.upscale, mode="nearest")


def _old_to_new(sd: dict) -> dict:
    """Map original-ESRGAN key names to RRDBNet names."""
    new = {}
    for k, v in sd.items():
        m = re.match(r"model\.1\.sub\.(\d+)\.RDB(\d)\.conv(\d)\.0\.(weight|bias)$", k)
        if m:
            new[f"body.{m[1]}.rdb{m[2]}.conv{m[3]}.{m[4]}"] = v
            continue
        m = re.match(r"model\.1\.sub\.(\d+)\.(weight|bias)$", k)
        if m:
            new[f"conv_body.{m[2]}"] = v
            continue
        table = {"model.0": "conv_first", "model.3": "conv_up1", "model.6": "conv_up2",
                 "model.8": "conv_hr", "model.10": "conv_last"}
        m = re.match(r"(model\.\d+)\.(weight|bias)$", k)
        if m and m[1] in table:
            new[f"{table[m[1]]}.{m[2]}"] = v
            continue
        raise KeyError(f"unrecognised ESRGAN key {k}")
    return new


def build_from_state_dict(sd: dict):
    """Return (module, native_scale) with weights loaded (strict)."""
    for wrap in ("params_ema", "params", "state_dict"):
        if wrap in sd and isinstance(sd[wrap], dict):
            sd = sd[wrap]
            break
    if any(k.startswith("model.1.sub.") for k in sd):
        sd = _old_to_new(sd)
    if "conv_first.weight" in sd:
        nb = 1 + max(int(k.split(".")[1]) for k in sd if k.startswith("body."))
        in_ch = sd["conv_first.weight"].shape[1]
        nf = sd["conv_first.weight"].shape[0]
        gc = sd["body.0.rdb1.conv1.weight"].shape[0]
        scale = {3: 4, 12: 2, 48: 1}[in_ch]
        net = RRDBNet(3, sd["conv_last.weight"].shape[0], scale=scale, nf=nf, nb=nb, gc=gc)
    elif "body.0.weight" in sd and "body.1.weight" in sd:
        idx = sorted({int(k.split(".")[1]) for k in sd if k.startswith("body.")})
        last = idx[-1]
        nf = sd["body.0.weight"].shape[0]
        num_conv = (last - 2) // 2
        out_c = sd[f"body.{last}.weight"].shape[0]
        scale = int(round((out_c / 3) ** 0.5))
        net = SRVGGNetCompact(3, 3, nf=nf, num_conv=num_conv, upscale=scale)
    else:
        raise ValueError("unrecognised weight layout (not RRDBNet / ESRGAN / SRVGGNetCompact)")
    net.load_state_dict(sd, strict=True)
    return net, scale


def load(path: str):
    sd = torch.load(path, map_location="cpu", weights_only=True)
    return build_from_state_dict(sd)
