import tarfile
from datetime import datetime, timezone
from pathlib import Path

from .config import BACKUPS


def stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")


def backup(folder: Path) -> Path:
    target = BACKUPS / f"{folder.name}-{stamp()}.tar.gz"
    partial = target.with_suffix(".partial")
    with tarfile.open(partial, "x:gz") as archive:
        archive.add(folder, arcname=folder.name)
    partial.rename(target)
    print(f"Backup saved to {target}", flush=True)
    return target
