import os
from pathlib import Path

from .config import DEFS, LIVE, ROOT, Profile, child, load

ACTIVE = ROOT / "active-profile.txt"


def active() -> str:
    if not ACTIVE.exists():
        raise ValueError("No active profile. Use mc profile NAME")
    name = ACTIVE.read_text().strip()
    child(LIVE, name)
    return name


def definition(name: str) -> Profile:
    return load(child(DEFS, name))


def installed(name: str) -> tuple[Path, Profile]:
    folder = child(LIVE, name)
    profile = load(child(folder, "manager"))
    if not child(folder, profile.jar).is_file():
        raise ValueError(f"Missing launcher for {name}")
    return folder, profile


def select(name: str) -> None:
    installed(name)
    temp = ACTIVE.with_suffix(".tmp")
    with temp.open("x") as stream:
        stream.write(name + "\n")
    os.replace(temp, ACTIVE)
