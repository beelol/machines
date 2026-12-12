#!/usr/bin/env python3
"""Upscale model registry (tools/upscale/models.json), standard library only.

    python3 tools/upscale/models.py            list models, whether weights are on disk, pinned SHA256
    python3 tools/upscale/models.py --names    names only (for scripts)

pipeline.py --model NAME turns a registry entry into a backend + options.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRY = HERE / "models.json"
PINS = HERE / "models.sha256"


def registry() -> dict:
    return json.loads(REGISTRY.read_text())


def models_dir() -> Path:
    return Path(os.path.expanduser(os.environ.get("UPSCALE_MODELS_DIR") or registry()["models_dir"]))


def get(name: str) -> dict:
    for m in registry()["models"]:
        if m["name"].lower() == name.lower():
            return m
    names = ", ".join(m["name"] for m in registry()["models"])
    raise SystemExit(f"unknown model {name!r}; registry has: {names}")


def weights_path(m: dict) -> Path | None:
    return models_dir() / m["file"] if m.get("file") else None


def pins() -> dict[str, str]:
    out = {}
    if PINS.exists():
        for line in PINS.read_text().splitlines():
            parts = line.split()
            if len(parts) == 2 and not line.startswith("#"):
                out[parts[1]] = parts[0]
    return out


def available(m: dict) -> tuple[bool, str]:
    """(usable now, reason)."""
    if m["kind"] == "builtin":
        return True, "built in"
    if m["kind"] == "external":
        missing = [r for r in [m["runner"], m["python"]] + m.get("requires", [])
                   if not (HERE / os.path.expanduser(r)).exists()]
        return (False, "missing: " + ", ".join(missing) + " (see tools/upscale/ext-setup.sh)") if missing \
            else (True, f"{m['runner']} in {m['python'].split('/bin/')[0]}")
    wp = weights_path(m)
    if not wp.is_file():
        return False, f"weights not downloaded ({wp}); run tools/upscale/fetch-models.sh {m['name']}"
    pin = pins().get(m["file"])
    if pin:
        h = hashlib.sha256(wp.read_bytes()).hexdigest()
        if h != pin:
            return False, f"{wp} SHA256 {h[:12]}... does not match the pin {pin[:12]}... in {PINS.name}"
    return True, str(wp)


def backend_args(m: dict) -> tuple[str, dict]:
    """(backend name, backend options) for pipeline.py."""
    if m["kind"] == "builtin":
        return m["backend"], {}
    if m["kind"] == "external":
        return "external", {k: str(m[k]) for k in ("runner", "python", "args", "canvas", "multiple") if k in m}
    return m["backend"], {"weights": str(weights_path(m))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--names", action="store_true")
    a = ap.parse_args(argv)
    reg = registry()
    if a.names:
        print("\n".join(m["name"] for m in reg["models"]))
        return 0
    print(f"models dir: {models_dir()}")
    for m in reg["models"]:
        ok, why = available(m)
        print(f"  {'OK ' if ok else '-- '} {m['name']:28s} {m['kind']:8s} x{m['scale']}  "
              f"{str(m.get('size_mb', '')) + ' MB' if m.get('size_mb') else '':8s} {why}")
        if m.get("licence"):
            print(f"       licence: {m['licence']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
