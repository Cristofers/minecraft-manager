import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.request import urlopen

from .config import Profile

MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"


def parts(version: str) -> tuple[int, ...]:
    return tuple(map(int, version.split(".")))


def required(version: str) -> int:
    try:
        with urlopen(MANIFEST, timeout=6) as response:
            versions = json.load(response)["versions"]
        url = next(v["url"] for v in versions if v["id"] == version)
        with urlopen(url, timeout=6) as response:
            return int(json.load(response)["javaVersion"]["majorVersion"])
    except (OSError, ValueError, KeyError, StopIteration, TypeError):
        print("Official Java metadata unavailable. Using release defaults.", file=sys.stderr)
        v = parts(version)
        return 25 if v >= (26,) else 21 if v >= (1, 20, 5) else 17 if v >= (1, 18) else 16 if v >= (1, 17) else 8


def discover() -> dict[int, Path]:
    found = {}
    for binary in sorted(Path("/usr/lib/jvm").glob("*/bin/java")):
        if not os.access(binary, os.X_OK):
            continue
        result = subprocess.run([binary, "-version"], capture_output=True, text=True, timeout=10)
        match = re.search(r'version "(?:1\.)?(\d+)', result.stderr + result.stdout)
        if match and not result.returncode:
            found[int(match[1])] = binary.resolve()
    return found


def choose(p: Profile) -> Path:
    v = parts(p.version)
    if p.loader == "neoforge" and v < (1, 20, 1):
        raise ValueError("NeoForge requires Minecraft 1.20.1 or later")
    if p.loader == "forge" and int(p.release.split(".")[0]) < 37 and v >= (1, 17):
        raise ValueError("Legacy Forge incompatible with modern Minecraft")
    base = required(p.version)
    wanted = p.java or base
    if wanted < base or (p.loader in ("forge", "neoforge") and wanted != base):
        raise ValueError(f"{p.loader} on {p.version} expects Java {base}, requested {wanted}")
    available = discover()
    if wanted not in available:
        raise ValueError(f"Java {wanted} required, detected {sorted(available)}")
    return available[wanted]


def environment(binary: Path) -> dict[str, str]:
    return dict(os.environ, JAVA_HOME=str(binary.parent.parent),
                PATH=f"{binary.parent}:{os.environ['PATH']}")
