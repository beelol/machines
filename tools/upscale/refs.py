"""Texture-name references in the game's model, planet and code data (standard library only).

The engine looks textures up by leaf name (surfmgri.cpp:78-160), so every reference here is a
lower-case leaf name plus the context that made it:

  models.bin        persisted machine/building/weapon/effect meshes (preload.cpp:1180-1221).
                    Mesh paths ("models\\aggresso\\grunt\\...x") and persisted class names
                    ("MachPhysAggressor") precede the texture names of their materials, so each
                    texture is attributed to the latest mesh path or class name before it.
  pdata/<p>.psb     persisted planet surfaces (plansurf.cpp:1325-1335): terrain tile textures.
  models/planet/<p>/{sky,lod0,texture4,...}/*.x|.lod|.agt  sky, tile and scenery meshes.
  src/libdev/machphys/*.cpp   texture names hard-coded in the effect/weapon code.
  data/parmdata.dat TRAIL ... TEXTURE <key> <first> <last>  weapon trail sequences (wepdata.cpp:105-180).
  data/logos.dat    race texture sets; variants 2..4 are created by name at run time (racechbo.cpp:440-455).
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

import assets

STR_RE = re.compile(rb"[\x20-\x7e]{4,}")
BMP_RE = re.compile(r"([A-Za-z0-9_&\-]+\.bmp)$", re.I)

# models/<dir>/... -> category of the thing that uses the texture
MODEL_DIR_CATEGORY = {
    "administ": "machines", "aggresso": "machines", "construc": "machines", "transpor": "machines",
    "locator": "machines", "technici": "machines", "shared": "machines",
    "factory": "buildings", "lab": "buildings", "mine": "buildings", "smelter": "buildings",
    "beacon": "buildings", "pod": "buildings", "garrison": "buildings", "missilee": "buildings",
    "holo": "buildings",
    "weapons": "weapons",
    "destroy": "effects", "debris": "effects", "fire": "effects",
}

_MACHINE_CLASSES = {
    "Administrator", "Aggressor", "APC", "Constructor", "GeoLocator", "SpyLocator", "Locator",
    "ResourceCarrier", "Technician", "Tracks", "TracksImpl", "HoverBoots", "HoverBootsImpl",
    "SpiderLegs", "SpiderLegsImpl", "Wheels", "WheelsImpl", "Glider", "GliderImpl", "Scavenger",
}
_BUILDING_CLASSES = {
    "Factory", "HardwareLab", "MissileEmplacement", "Mine", "Smelter", "Beacon", "Pod", "Garrison",
    "OreHolograph",
}
_WEAPON_CLASSES = {
    "Missile", "MultiLauncher", "Bolter", "PlasmaWeapon", "PlasmaBolt", "FlameThrower",
    "ElectroCharger", "SuperCharger", "PulseRifle", "PulseCannon", "PulseBlob", "VortexWeapon",
    "TreacheryWeapon", "PunchWeapon", "NuclearWeapon", "MetalStingWeapon", "MetalSting",
    "LightStingWeapon", "LightSting", "IonWeapon", "LargeMissile", "BeeBomber", "BeeBomb",
    "LandMine", "Beam",
}


def class_category(name: str) -> str:
    """Category for a persisted class name such as 'MachPhysPlasmaSplat'."""
    short = name[len("MachPhys"):]
    if short in _MACHINE_CLASSES:
        return "machines"
    if short in _BUILDING_CLASSES:
        return "buildings"
    if short in _WEAPON_CLASSES:
        return "weapons"
    return "effects"  # splats, auras, waves, sparks, debris, demolition, mushroom cloud, ...


# Code files whose hard-coded textures belong to something other than an effect.
CODE_FILE_CATEGORY = {
    "factory.cpp": "buildings", "hwlab.cpp": "buildings", "mine.cpp": "buildings",
    "stglwep.cpp": "weapons", "bolter.cpp": "weapons", "wepdata.cpp": "weapons",
    "terrtile.cpp": "terrain", "waterfal.cpp": "terrain",
}


def strings(path: Path):
    """(offset, text) for every printable run of 4+ bytes, like `strings`."""
    data = path.read_bytes()
    for m in STR_RE.finditer(data):
        yield m.start(), m.group().decode("ascii")


def _bmp_in(text: str):
    """Leaf .bmp names inside a printable run (quoted strings in .x files, bare names in .bin)."""
    out = []
    for tok in re.split(r"[\s\";,\\/]+", text):
        m = BMP_RE.search(tok)
        if m:
            out.append(m.group(1))
    return out


class Refs:
    def __init__(self):
        # leaf(lower) -> list of (source, context_category, detail)
        self.by_leaf: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
        self.spelling: dict[str, set[str]] = defaultdict(set)
        self.notes: list[str] = []

    def add(self, leaf: str, source: str, cat: str, detail: str):
        self.by_leaf[leaf.lower()].append((source, cat, detail))
        self.spelling[leaf.lower()].add(leaf)


def scan_models_bin(refs: Refs, root: Path):
    p = root / "models.bin"
    if not p.exists():
        refs.notes.append("models.bin missing: machine/building/weapon references unavailable")
        return
    ctx_cat, ctx = "other", ""
    for _off, s in strings(p):
        low = s.lower().replace("\\", "/")
        if low.startswith("models/"):
            parts = low.split("/")
            if len(parts) > 2 and parts[1] in MODEL_DIR_CATEGORY:
                ctx_cat, ctx = MODEL_DIR_CATEGORY[parts[1]], "/".join(parts[1:3])
            continue
        if s.startswith("MachPhys") and s.isalnum():
            ctx_cat, ctx = class_category(s), s
            continue
        for leaf in _bmp_in(s):
            refs.add(leaf, "models.bin", ctx_cat, ctx)


def scan_planets(refs: Refs, root: Path):
    planets = sorted(d.name for d in (root / "models" / "planet").iterdir() if d.is_dir())
    for p in planets:
        pdir = root / "models" / "planet" / p
        for f in sorted(pdir.rglob("*")):
            if f.is_file() and f.suffix.lower() in (".x", ".lod", ".agt"):
                rel = f.relative_to(root).as_posix()
                sub = "sky" if "/sky/" in rel.lower() else "terrain"
                for _off, s in strings(f):
                    for leaf in _bmp_in(s):
                        refs.add(leaf, rel, "terrain", f"{p}/{sub}")
    for psb in sorted((root / "pdata").glob("*.psb")):
        p = psb.stem.lower()
        for _off, s in strings(psb):
            for leaf in _bmp_in(s):
                refs.add(leaf, f"pdata/{psb.name}", "terrain", f"{p}/surface")
    return planets


_COMMENT_RE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\\n])*"', re.S)


def strip_comments(src: str) -> str:
    """Drop // and /* */ comments (string literals are kept intact)."""
    return _COMMENT_RE.sub(lambda m: m.group() if m.group().startswith('"') else " ", src)


def scan_code(refs: Refs, repo: Path):
    lit = re.compile(r'"([A-Za-z0-9][A-Za-z0-9_]*\.bmp)"', re.I)  # not bare "_bt.bmp" suffixes
    for f in sorted((repo / "src" / "libdev" / "machphys").glob("*.cpp")):
        cat = CODE_FILE_CATEGORY.get(f.name, "effects")
        for m in lit.finditer(strip_comments(f.read_text(errors="replace"))):
            refs.add(m.group(1), f"src/libdev/machphys/{f.name}", cat, f.name)


def scan_parmdata(refs: Refs, root: Path):
    p = root / "data" / "parmdata.dat"
    if not p.exists():
        return
    for line in p.read_text(errors="replace").splitlines():
        tok = line.split()
        if "TRAIL" in tok and "TEXTURE" in tok:
            i = tok.index("TEXTURE")
            key = tok[i + 1]
            first, last = (int(tok[i + 2]), int(tok[i + 3])) if len(tok) >= i + 4 else (0, 0)
            # wepdata.cpp:113-175: "<root>[0]<n><ext>" with ext from the key's _b/_bt suffix
            if key.endswith("_bt"):
                rootk, ext = key[:-3], "_bt.bmp"
            elif key.endswith("_b"):
                rootk, ext = key[:-2], "_b.bmp"
            else:
                rootk, ext = key, ".bmp"
            names = [rootk + ext] if first == last == 0 else \
                [f"{rootk}{i:02d}{ext}" for i in range(first, last + 1)]
            for n in names:
                refs.add(n, "data/parmdata.dat", "effects", f"weapon trail {key}")


def scan_race_sets(refs: Refs, root: Path):
    """Variants 2..4 of each logos.dat set are created by name from variant 1."""
    for leaf, set_id in assets.load_race_sets(root).items():
        refs.add(leaf, "data/logos.dat", "", set_id)


def collect(root: Path = assets.GAME_DATA, repo: Path = assets.REPO) -> tuple[Refs, list[str]]:
    refs = Refs()
    scan_models_bin(refs, root)
    planets = scan_planets(refs, root)
    scan_code(refs, repo)
    scan_parmdata(refs, root)
    scan_race_sets(refs, root)
    return refs, planets
