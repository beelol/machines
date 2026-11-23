"""Pure-Python BMP reader (standard library only).

Supports the formats found in the Machines asset tree: BITMAPCOREHEADER and
BITMAPINFOHEADER (and later V4/V5 headers), 1/4/8-bit palettised, 16/24/32-bit
direct colour, BI_RGB, BI_RLE8, BI_RLE4 and BI_BITFIELDS, bottom-up or top-down.

decode(path) -> Bmp with .width, .height, .bpp, .compression, .palette (list of
(r, g, b) or []), .indices (bytearray of palette indices, top-down, or None) and
.rgb (bytearray w*h*3, top-down) and .alpha (bytearray w*h or None, only for
32-bit files whose alpha channel is non-trivial).
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field


class BmpError(ValueError):
    pass


@dataclass
class Bmp:
    width: int
    height: int
    bpp: int
    compression: int
    header_size: int
    palette: list = field(default_factory=list)
    indices: bytearray | None = None
    rgb: bytearray = field(default_factory=bytearray)
    alpha: bytearray | None = None

    @property
    def format_name(self) -> str:
        comp = {0: "RGB", 1: "RLE8", 2: "RLE4", 3: "BITFIELDS"}.get(self.compression, str(self.compression))
        return f"BMP{self.bpp}-{comp}"

    def pixel(self, x: int, y: int) -> tuple:
        i = (y * self.width + x) * 3
        return self.rgb[i], self.rgb[i + 1], self.rgb[i + 2]


def _mask_shift(mask: int):
    if mask == 0:
        return 0, 0
    shift = 0
    while not (mask >> shift) & 1:
        shift += 1
    bits = 0
    while (mask >> (shift + bits)) & 1:
        bits += 1
    return shift, (1 << bits) - 1


def _decode_rle(data: bytes, width: int, height: int, four_bit: bool) -> bytearray:
    """Return bottom-up palette indices for RLE8/RLE4 data."""
    out = bytearray(width * height)
    x = y = 0
    i = 0
    n = len(data)
    while i + 1 < n and y < height:
        count, value = data[i], data[i + 1]
        i += 2
        if count > 0:
            for k in range(count):
                if x < width:
                    if four_bit:
                        out[y * width + x] = (value >> 4) if k % 2 == 0 else (value & 0x0F)
                    else:
                        out[y * width + x] = value
                x += 1
        elif value == 0:  # end of line
            x = 0
            y += 1
        elif value == 1:  # end of bitmap
            break
        elif value == 2:  # delta
            x += data[i]
            y += data[i + 1]
            i += 2
        else:  # absolute run of `value` pixels
            if four_bit:
                nbytes = (value + 1) // 2
                for k in range(value):
                    b = data[i + k // 2]
                    if x < width:
                        out[y * width + x] = (b >> 4) if k % 2 == 0 else (b & 0x0F)
                    x += 1
            else:
                nbytes = value
                for k in range(value):
                    if x < width:
                        out[y * width + x] = data[i + k]
                    x += 1
            i += nbytes + (nbytes & 1)  # word aligned
    return out


def decode(path) -> Bmp:
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 26 or data[:2] != b"BM":
        raise BmpError(f"{path}: not a BMP file")
    pixel_offset = struct.unpack_from("<I", data, 10)[0]
    hsize = struct.unpack_from("<I", data, 14)[0]
    masks = None
    if hsize == 12:
        width, height, planes, bpp = struct.unpack_from("<HHHH", data, 18)
        compression = 0
        clr_used = 0
        pal_entry = 3
    elif hsize >= 40:
        width, height, planes, bpp, compression, _isz, _xr, _yr, clr_used, _ci = struct.unpack_from(
            "<iiHHIIiiII", data, 18)
        pal_entry = 4
        if compression == 3:
            if hsize >= 52:
                masks = struct.unpack_from("<III", data, 14 + 40)
            else:
                masks = struct.unpack_from("<III", data, 14 + hsize)
    else:
        raise BmpError(f"{path}: unsupported DIB header size {hsize}")

    top_down = height < 0
    height = abs(height)
    if width <= 0 or height <= 0:
        raise BmpError(f"{path}: bad dimensions {width}x{height}")

    palette = []
    if bpp <= 8:
        ncolours = clr_used or (1 << bpp)
        pstart = 14 + hsize + (12 if (compression == 3 and hsize == 40) else 0)
        for k in range(ncolours):
            o = pstart + k * pal_entry
            if o + 3 > len(data):
                break
            b, g, r = data[o], data[o + 1], data[o + 2]
            palette.append((r, g, b))

    pix = data[pixel_offset:]
    rgb = bytearray(width * height * 3)
    alpha = None
    indices = None

    def dest_row(row_in_file: int) -> int:
        return row_in_file if top_down else height - 1 - row_in_file

    if compression in (1, 2):
        bottom_up = _decode_rle(pix, width, height, compression == 2)
        indices = bytearray(width * height)
        for fy in range(height):
            dy = dest_row(fy)
            indices[dy * width:(dy + 1) * width] = bottom_up[fy * width:(fy + 1) * width]
    elif bpp <= 8:
        stride = ((width * bpp + 31) // 32) * 4
        indices = bytearray(width * height)
        per_byte = 8 // bpp
        mask = (1 << bpp) - 1
        for fy in range(height):
            row = pix[fy * stride:(fy + 1) * stride]
            dy = dest_row(fy)
            base = dy * width
            if bpp == 8:
                indices[base:base + width] = row[:width]
            else:
                for x in range(width):
                    b = row[x // per_byte]
                    shift = 8 - bpp * (x % per_byte + 1)
                    indices[base + x] = (b >> shift) & mask
    else:
        stride = ((width * bpp + 31) // 32) * 4
        if bpp == 24:
            for fy in range(height):
                row = pix[fy * stride:fy * stride + width * 3]
                dy = dest_row(fy)
                o = dy * width * 3
                # BGR -> RGB
                rgb[o:o + width * 3:3] = row[2::3]
                rgb[o + 1:o + width * 3:3] = row[1::3]
                rgb[o + 2:o + width * 3:3] = row[0::3]
        elif bpp in (16, 32):
            if masks is None:
                masks = (0x7C00, 0x03E0, 0x001F) if bpp == 16 else (0xFF0000, 0x00FF00, 0x0000FF)
            amask = 0xFF000000 if bpp == 32 else 0
            if compression == 3 and hsize >= 56:
                amask = struct.unpack_from("<I", data, 14 + 52)[0]
            shifts = [_mask_shift(m) for m in masks]
            ash = _mask_shift(amask)
            alpha_tmp = bytearray(width * height) if amask else None
            fmt = "<H" if bpp == 16 else "<I"
            step = bpp // 8
            for fy in range(height):
                dy = dest_row(fy)
                for x in range(width):
                    v = struct.unpack_from(fmt, pix, fy * stride + x * step)[0]
                    o = (dy * width + x) * 3
                    for c in range(3):
                        s, m = shifts[c]
                        rgb[o + c] = ((v >> s) & m) * 255 // m if m else 0
                    if alpha_tmp is not None:
                        s, m = ash
                        alpha_tmp[dy * width + x] = ((v >> s) & m) * 255 // m if m else 255
            if alpha_tmp is not None and 0 < sum(alpha_tmp) < 255 * len(alpha_tmp) and any(alpha_tmp):
                alpha = alpha_tmp
        else:
            raise BmpError(f"{path}: unsupported bit depth {bpp}")

    if indices is not None:
        lut = bytearray(256 * 3)
        for k, (r, g, b) in enumerate(palette[:256]):
            lut[k * 3:k * 3 + 3] = bytes((r, g, b))
        for k in range(width * height):
            o = indices[k] * 3
            rgb[k * 3] = lut[o]
            rgb[k * 3 + 1] = lut[o + 1]
            rgb[k * 3 + 2] = lut[o + 2]

    return Bmp(width=width, height=height, bpp=bpp, compression=compression, header_size=hsize,
               palette=palette, indices=indices, rgb=rgb, alpha=alpha)


def read_header(path):
    """Fast header-only read: (width, height, bpp, compression)."""
    with open(path, "rb") as f:
        data = f.read(54)
    if data[:2] != b"BM":
        raise BmpError(f"{path}: not a BMP file")
    hsize = struct.unpack_from("<I", data, 14)[0]
    if hsize == 12:
        w, h, _p, bpp = struct.unpack_from("<HHHH", data, 18)
        return w, h, bpp, 0
    w, h, _p, bpp, comp = struct.unpack_from("<iiHHI", data, 18)
    return w, abs(h), bpp, comp
