import os
import re
import stat
import tempfile
from pathlib import Path

from .config import REPO, child

SOURCE = REPO / "shared.properties.txt"
PROTECTED = {"level-name", "server-port"}


def read() -> dict[str, str]:
    settings = {}
    for number, raw in enumerate(SOURCE.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith(("#", "!")):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        where = f"{SOURCE.name}:{number}"
        if not sep or not re.fullmatch(r"[A-Za-z0-9_.-]+", key) or value.endswith("\\"):
            raise ValueError(f"{where}: expected a single-line key=value")
        if key in PROTECTED:
            raise ValueError(f"{where}: protected property {key}")
        if key in settings:
            raise ValueError(f"{where}: duplicate property {key}")
        value.encode("latin1")  # Validate before staging or touching any installation.
        settings[key] = value
    return settings


def write_atomic(path: Path, content: bytes) -> None:
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else 0o600
    stream = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(content)
        temp.chmod(mode)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def apply(folder: Path, name: str, settings: dict[str, str]) -> None:
    path = child(folder, "server.properties")
    original = path.read_bytes().decode("latin1") if path.exists() else ""
    # Keep each physical line ending, including a missing final newline.
    parts = re.split(r"(\r\n|\r|\n)", original)
    newline = parts[1] if len(parts) > 1 else "\n"
    missing = settings.copy()
    changed = set()
    for i in range(0, len(parts), 2):
        line = parts[i]
        if line.lstrip().startswith(("#", "!")):
            continue
        if line.endswith("\\") or "\\" in line.partition("=")[0]:
            raise ValueError(f"{name}: unsupported escaped property key or continuation")
        # Minecraft also accepts colon and whitespace separators in existing files.
        match = re.fullmatch(r"\s*([^\s:=]+)(?:\s*[:=]\s*|\s+)?(.*)", line)
        if not match or match[1] not in settings:
            continue
        key = match[1]
        missing.pop(key, None)
        if match[2] != settings[key]:
            parts[i] = f"{key}={settings[key]}"
            changed.add(key)
    content = "".join(parts)
    if missing:
        if content and not content.endswith(("\r", "\n")):
            content += newline
        content += "".join(f"{k}={v}{newline}" for k, v in missing.items())
        changed.update(missing)
    if changed:
        write_atomic(path, content.encode("latin1"))
        print(f"{name}: changed {', '.join(sorted(changed))}")
    else:
        print(f"{name}: unchanged")
