"""Python model of how the engine finds and loads 3D/terrain textures, and of the
MACH_HD_TEXTURES hook (standard library only). Used by audit.py and categories.py.

Default game start (textures preloaded; sdlapp.cpp:477-520, plansurf.cpp:85-147):
  1. RenTextureSet("models/texture4"): every file under it, recursively, whose name ends in
     "bmp" (case-sensitive: filefind.cpp:299-305 compares the last 3 characters with the
     extension of "*.bmp"), except *_a.bmp/_ba.bmp/_c.bmp/_bc.bmp (case-insensitive,
     texseti.cpp:57-83, 121). Directory order is readdir() order.
  2. On each planet load, RenTextureSet("models/planet/<p>/texture4") the same way.
  Each file is created by full path, but textures are shared by lower-case leaf name and the
  first one loaded wins (surfmgri.cpp:78-160): a later file with the same leaf is never read.
  Model data asks for leaf names; the search list then holds "." and the dummy
  "preload/texture4", so a leaf that no set loaded is not found.

TEX_NOPRELOAD=1 (developer switch): no sets; leaves are searched in ".", models/texture4,
models/texture4/{exp,fire,smoke}, then the planet's texture4 (non-recursive).

The name RenITexBody::read receives is "<MACH_ROOT>/<relative path>" (SysPathName::pathname()
prefixes the root to relative paths, pathname.cpp:174-199; SysFileData, filedata.cpp:24-35).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ALPHA_COLOUR_SUFFIXES = ("_a.bmp", "_ba.bmp", "_c.bmp", "_bc.bmp")
NOPRELOAD_MODEL_DIRS = ("models/texture4", "models/texture4/exp", "models/texture4/fire",
                        "models/texture4/smoke")


def skipped_by_texture_set(leaf: str) -> bool:
    low = leaf.lower()
    return any(low.endswith(s) for s in ALPHA_COLOUR_SUFFIXES)


def enumerate_texture_set(root: Path, rel_dir: str) -> list[str]:
    """Relative paths RenTextureSet(rel_dir) creates textures for, in load order."""
    out: list[str] = []

    def walk(d: Path):
        try:
            entries = list(os.scandir(d))  # readdir order, like filefind.cpp:291
        except OSError:
            return
        for e in entries:
            if e.is_dir():
                walk(Path(e.path))
            elif e.name[-3:] == "bmp" and not skipped_by_texture_set(e.name):
                out.append(Path(e.path).relative_to(root).as_posix())

    walk(root / rel_dir)
    return out


@dataclass
class Load:
    rel: str               # file the engine reads (relative to the asset root)
    texture_set: str       # "models/texture4" or "planet:<p>"
    status: str            # "loaded" or "shadowed"
    winner: str = ""       # for "shadowed": the file whose texture is used instead


@dataclass
class EngineModel:
    root: Path
    planets: list[str]
    model_set: list[str] = field(default_factory=list)
    planet_sets: dict[str, list[str]] = field(default_factory=dict)
    loads: list[Load] = field(default_factory=list)
    planets_without_texture4: list[str] = field(default_factory=list)

    def build(self):
        self.model_set = enumerate_texture_set(self.root, "models/texture4")
        model_leaves: dict[str, str] = {}
        for rel in self.model_set:
            leaf = rel.rsplit("/", 1)[-1].lower()
            if leaf in model_leaves:
                self.loads.append(Load(rel, "models/texture4", "shadowed", model_leaves[leaf]))
            else:
                model_leaves[leaf] = rel
                self.loads.append(Load(rel, "models/texture4", "loaded"))
        self.model_leaves = model_leaves
        self.planet_leaves: dict[str, dict[str, str]] = {}
        for p in self.planets:
            d = f"models/planet/{p}/texture4"
            if not (self.root / d).is_dir():
                self.planets_without_texture4.append(p)
                continue
            files = enumerate_texture_set(self.root, d)
            self.planet_sets[p] = files
            leaves: dict[str, str] = {}
            for rel in files:
                leaf = rel.rsplit("/", 1)[-1].lower()
                if leaf in model_leaves:
                    self.loads.append(Load(rel, f"planet:{p}", "shadowed", model_leaves[leaf]))
                elif leaf in leaves:
                    self.loads.append(Load(rel, f"planet:{p}", "shadowed", leaves[leaf]))
                else:
                    leaves[leaf] = rel
                    self.loads.append(Load(rel, f"planet:{p}", "loaded"))
            self.planet_leaves[p] = leaves
        return self

    def resolve_leaf(self, leaf: str, planet: str | None = None) -> str | None:
        """File whose texture a leaf-name request gets (preload mode)."""
        low = leaf.lower()
        if low in self.model_leaves:
            return self.model_leaves[low]
        if planet and low in self.planet_leaves.get(planet, {}):
            return self.planet_leaves[planet][low]
        return None

    def resolve_leaf_noload(self, leaf: str, planet: str | None = None) -> str | None:
        """TEX_NOPRELOAD search (macOS: case-insensitive existence check via std::ifstream)."""
        dirs = ["."] + list(NOPRELOAD_MODEL_DIRS)
        if planet:
            dirs.append(f"models/planet/{planet}/texture4")
        for d in dirs:
            cand = self._ci_file(d, leaf)
            if cand:
                return cand
        return None

    def _ci_file(self, d: str, leaf: str) -> str | None:
        key = (d, leaf.lower())
        cache = self.__dict__.setdefault("_dircache", {})
        if d not in cache:
            try:
                cache[d] = {n.lower(): n for n in os.listdir(self.root / d)
                            if (self.root / d / n).is_file()}
            except OSError:
                cache[d] = {}
        n = cache[d].get(key[1])
        if n is None:
            return None
        return n if d == "." else f"{d}/{n}"


# ----------------------------------------------------------------- the hook ---

def _normalise(path: str, cwd: str):
    """Absolute, lexically normalised components, or None (mirror of hdtex.cpp normalise)."""
    full = path.replace("\\", "/")
    if not full.startswith("/"):
        if not cwd.startswith("/"):
            return None
        full = cwd + "/" + full
    out = []
    for c in full.split("/"):
        if c == "..":
            if not out:
                return None
            out.pop()
        elif c and c != ".":
            out.append(c)
    return out


def _strip(comps: list[str], prefix: str, cwd: str):
    if not prefix:
        return None
    pre = _normalise(prefix, cwd)
    if pre is None or len(pre) >= len(comps):
        return None
    if any(a.lower() != b.lower() for a, b in zip(pre, comps)):
        return None
    return comps[len(pre):]


def relative_override(texture_path: str, mach_root: str, cwd: str) -> str:
    """Mirror of RenIHdTex::relativeOverride (src/libdev/render/hdtex.cpp)."""
    comps = _normalise(texture_path, cwd)
    if not comps:
        return ""
    stripped = _strip(comps, mach_root, cwd)
    if stripped is None:
        stripped = _strip(comps, cwd, cwd)
    if stripped is None:
        return ""
    rel = "/".join(stripped).lower()
    if len(rel) <= 4 or not rel.endswith(".bmp"):
        return ""
    return rel[:-4] + ".png"


def engine_name(rel: str, mach_root: str) -> str:
    """The path string RenITexBody::read receives for a file loaded by a texture set."""
    return f"{mach_root.rstrip('/')}/{rel}" if mach_root else rel


def loaded_file(row: dict) -> str:
    """The file RenITexBody::read actually decodes for an inventory row: the _bc colour map for
    a "_bt" texture that has one (texbody.cpp:276-288), else the named file."""
    rel = row["path"]
    low = rel.lower()
    if low.endswith("_bt.bmp") and row.get("colour_companion"):
        return row["colour_companion"]
    return rel


def loaded_size(row: dict, rows: dict) -> tuple[int, int]:
    src = rows.get(loaded_file(row), row)
    return int(src["width"] or 0), int(src["height"] or 0)


def output_rel(rel: str) -> str:
    """Where the pipeline writes the HD override for source file `rel` (relative to the HD root)."""
    return rel[:-4].lower() + ".png"
