import json
import re
from dataclasses import dataclass
from pathlib import Path
from zipfile import ZipFile

ROOT = Path("/srv/minecraft")
REPO = Path(__file__).resolve().parents[2]
DEFS = REPO / "profiles"
LIVE = ROOT / "profiles"
BACKUPS = ROOT / "backups"


def child(parent: Path, name: str) -> Path:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
        raise ValueError(f"Invalid name: {name!r}")
    path = parent / name
    if path.resolve() != path:
        raise ValueError(f"Symlink forbidden: {path}")
    return path


def heap(value: str) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[1-9]\d{0,5}[MG]", value):
        raise ValueError("Heap must be a positive size like 512M or 2G")
    return int(value[:-1]) * (1024 if value.endswith("G") else 1)


@dataclass(frozen=True)
class Profile:
    version: str
    loader: str
    release: str
    minimum: str
    maximum: str
    port: int
    java: int | None
    pack: Path | None

    @property
    def jar(self) -> str:
        return "mc.jar" if self.loader == "quilt-loader" else "server.jar"


def load(folder: Path) -> Profile:
    data = json.loads(child(folder, "profile.json").read_text(encoding="utf8"))
    if not isinstance(data, dict) or data.get("type") not in ("vanilla", "modpack"):
        raise ValueError("Expected vanilla or modpack profile")
    modded = data["type"] == "modpack"
    fields = {"type", "memory", "port", "modpack" if modded else "minecraftVersion"}
    if set(data) - {"javaVersion"} != fields:
        raise ValueError(f"Expected {sorted(fields)} and optional javaVersion")
    mem = data["memory"]
    if not isinstance(mem, dict) or set(mem) != {"min", "max"} or heap(mem["min"]) > heap(mem["max"]):
        raise ValueError("Invalid memory bounds")
    port = data["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    java = data.get("javaVersion")
    if "javaVersion" in data and (type(java) is not int or java not in (17, 21, 25)):
        raise ValueError("javaVersion must be 17, 21 or 25")
    pack, loader, release = None, "vanilla", ""
    if modded:
        pack = child(folder, data["modpack"])
        if pack.suffix != ".mrpack":
            raise ValueError("Expected .mrpack")
        with ZipFile(pack) as archive:
            for item in archive.infolist():
                if item.filename.startswith("/") or "\\" in item.filename or ".." in item.filename.split("/"):
                    raise ValueError("Unsafe archive path")
            index = json.loads(archive.read("modrinth.index.json"))
        if not isinstance(index, dict) or index.get("game") != "minecraft":
            raise ValueError("Invalid modpack index")
        deps = index["dependencies"]
        if not isinstance(deps, dict) or len(deps) != 2:
            raise ValueError("Expected Minecraft and one loader")
        version = deps.pop("minecraft")
        loader, release = deps.popitem()
        if loader not in ("fabric-loader", "quilt-loader", "forge", "neoforge"):
            raise ValueError(f"Unsupported loader: {loader}")
        child(folder, release)
    else:
        version = data["minecraftVersion"]
    if not isinstance(version, str) or not re.fullmatch(r"\d{1,3}\.\d{1,3}(?:\.\d{1,3})?", version):
        raise ValueError("Expected numeric Minecraft release")
    return Profile(version, loader, release, mem["min"], mem["max"], port, java, pack)
