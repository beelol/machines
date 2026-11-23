"""Shared knowledge about the Machines asset tree and the engine's naming rules.

Naming rules mirror src/libdev/render/texbody.cpp:
  * "_t.bmp" / "_bt.bmp"  -> transparent (colour key or alpha map)  texbody.cpp:135-144
  * "_b.bmp" / "_bt.bmp"  -> bilinear required                       texbody.cpp:177-186
  * alpha map  = name with char at len-5 replaced by 'a' (_t->_a, _bt->_ba)  texbody.cpp:190-197
  * colour map = name with char at len-5 replaced by 'c' (_t->_c, _bt->_bc)  texbody.cpp:203-210
Race texture sets come from data/logos.dat (racechbo.cpp:370-463): each listed
"<root>1<ext>" has siblings <root>2..4<ext> for blue/green/yellow.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GAME_DATA = REPO / "machines-game-data"
RUN_DIR = REPO / ".run" / "upscale"

SUFFIXES = ("_bt", "_ba", "_bc", "_b", "_t", "_a", "_c")

CATEGORIES = ("model_texture", "terrain", "gui", "font", "cursor", "other")


def split_suffix(stem: str):
    low = stem.lower()
    for s in SUFFIXES:
        if low.endswith(s):
            return stem[: -len(s)], s
    return stem, ""


def is_transparent(name: str) -> bool:
    low = name.lower()
    return low.endswith("_t.bmp") or low.endswith("_bt.bmp")


def is_bilinear(name: str) -> bool:
    low = name.lower()
    return low.endswith("_b.bmp") or low.endswith("_bt.bmp")


def is_alpha_map(name: str) -> bool:
    low = name.lower()
    return low.endswith("_a.bmp") or low.endswith("_ba.bmp")


def is_colour_map(name: str) -> bool:
    low = name.lower()
    return low.endswith("_c.bmp") or low.endswith("_bc.bmp")


def _replace_len5(rel: str, ch: str) -> str:
    # Same index arithmetic as alphaMapName()/colourMapName(): "...x_t.bmp" -> position of 't'
    return rel[: len(rel) - 5] + ch + rel[len(rel) - 4:]


def alpha_map_name(rel: str) -> str:
    return _replace_len5(rel, "a")


def colour_map_name(rel: str) -> str:
    return _replace_len5(rel, "c")


def role(name: str) -> str:
    if is_alpha_map(name):
        return "alpha_map"
    if is_colour_map(name):
        return "colour_map"
    return "main"


def category(rel: str) -> tuple[str, str, bool]:
    """Return (category, subset, runtime_used) for a path relative to the game data root."""
    parts = rel.replace("\\", "/").split("/")
    low = [p.lower() for p in parts]
    name = low[-1]
    if low[0] == "models":
        if len(low) > 2 and low[1] == "planet":
            subset = low[3] if len(low) > 3 else ""
            if len(low) == 4 and name == "map.bmp":
                # models/planet/<p>/map.bmp is the 2D mini-map image (non power-of-two),
                # drawn by the GUI, not a terrain texture.
                return "gui", f"planet-minimap/{low[2]}", True
            # texture2 is the 2 MB-card fallback; the game picks texture4 when it exists
            # (sdlapp.cpp:465-473, plansurf.cpp:99-130).
            return "terrain", f"{low[2]}/{subset}", subset != "texture2"
        if len(low) > 1 and low[1] in ("texture4", "texture2"):
            sub = low[2] if len(low) > 3 else ""
            return "model_texture", low[1] + ("/" + sub if sub else ""), low[1] == "texture4"
        return "other", "models", True
    if low[0] == "gui":
        if name.endswith("fnt.bmp"):
            return "font", "/".join(low[1:-1]), True
        if len(low) > 1 and low[1] == "cursor":
            return "cursor", "/".join(low[1:-1]), True
        return "gui", "/".join(low[1:-1]), True
    if low[0] == "flics":
        return "gui", "flics/" + "/".join(low[1:-1]), True
    return "other", "/".join(low[:-1]), True


def load_race_sets(data_root: Path = GAME_DATA) -> dict[str, str]:
    """Map lower-case leaf filename -> race-set id ("<root><ext>") from data/logos.dat."""
    result: dict[str, str] = {}
    for candidate in (data_root / "data" / "logos.dat", REPO / "data" / "logos.dat"):
        if candidate.exists():
            text = candidate.read_text(errors="replace")
            break
    else:
        return result
    for line in text.splitlines():
        tok = line.strip().split()
        if not tok:
            continue
        logo = tok[0]
        low = logo.lower()
        if low.endswith("_bt.bmp"):
            root, ext = logo[:-8], "_bt.bmp"
        elif low.endswith("_b.bmp"):
            root, ext = logo[:-7], "_b.bmp"
        elif low.endswith(".bmp"):
            root, ext = logo[:-5], ".bmp"
        else:
            continue
        set_id = f"{root}#{ext}".lower()
        for i in range(1, 5):
            result[f"{root}{i}{ext}".lower()] = set_id
    return result


_SEQ_RE = re.compile(r"^(.*?)(\d+)$")


def sequence_key(rel: str):
    """(group_key, index) if the file name ends with a number before its suffix, else None."""
    d, leaf = os.path.split(rel)
    stem, _ext = os.path.splitext(leaf)
    base, suf = split_suffix(stem)
    m = _SEQ_RE.match(base)
    if not m or not m.group(1):
        return None
    return (d.lower(), m.group(1).lower(), suf.lower()), int(m.group(2))


def iter_images(root: Path = GAME_DATA):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for fn in sorted(filenames):
            if fn.lower().endswith(".bmp"):
                full = Path(dirpath) / fn
                yield full.relative_to(root).as_posix()
