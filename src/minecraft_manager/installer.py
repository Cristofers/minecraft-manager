import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import java, profiles
from .backup import backup, stamp
from .config import BACKUPS, LIVE, Profile, child, load


def command(p: Profile, target: Path) -> list[str]:
    source = [str(p.pack)] if p.pack else ["server", "vanilla", "--minecraft-version", p.version]
    return ["mrpack-install", *source, "--server-dir", str(target), "--server-file", p.jar]


def launch(p: Profile, folder: Path, binary: Path) -> list[str]:
    args = [str(binary)]
    if p.loader == "neoforge" or (p.loader == "forge" and java.parts(p.version) >= (1, 17)):
        if not child(folder, "user_jvm_args.txt").is_file():
            raise ValueError("Missing loader user_jvm_args.txt")
        args.append("@user_jvm_args.txt")
    if not child(folder, p.jar).is_file():
        raise ValueError(f"Installer did not provide {p.jar}")
    return [*args, f"-Xms{p.minimum}", f"-Xmx{p.maximum}", "-jar", p.jar, "nogui"]


def properties(folder: Path, port: int | None = None) -> str:
    path = child(folder, "server.properties")
    lines = path.read_text(encoding="latin1").splitlines() if path.exists() else []
    world = "world"
    output = []
    for line in lines:
        if line.lstrip().startswith(("#", "!")):
            output.append(line)
            continue
        if "\\" in line.split("=", 1)[0] or line.endswith("\\"):
            raise ValueError("Unsupported escaped property key or continuation")
        entry = re.fullmatch(r"\s*(level-name|server-port)(?:\s*[:=]\s*|\s+)(.*)", line)
        if entry and entry[1] == "level-name":
            world = entry[2]
            child(folder, world)
        if not entry or entry[1] != "server-port":
            output.append(line)
    if port is not None:
        path.write_text("\n".join([*output, f"server-port={port}", ""]), encoding="latin1")
    return world


def apply(name: str, update: bool = False) -> None:
    dest = child(LIVE, name)
    if dest.exists() != update:
        raise ValueError("Update requires an installation, install requires an unused name")
    p = profiles.definition(name)
    binary = java.choose(p)
    protected = {"world", "eula.txt", "server.properties", "ops.json", "whitelist.json",
                 "banned-ips.json", "banned-players.json", "usercache.json", "manager"}
    if update:
        _, old = profiles.installed(name)
        if old.loader != p.loader:
            raise ValueError("Use a new profile to change loaders")
        protected.add(properties(dest))
        protected.update(f.name for f in dest.iterdir() if (f / "level.dat").exists())
        backup(dest)
    # Keep failed stages for inspection. Only publish after validation.
    stage = Path(tempfile.mkdtemp(prefix=".stage-", dir=LIVE))
    print(f"Staging in {stage}", flush=True)
    if update:
        for item in dest.rglob("*"):
            if item.is_symlink():
                raise ValueError(f"Refusing symlink: {item}")
        shutil.copytree(dest, stage, dirs_exist_ok=True,
                        ignore=lambda d, names: protected.intersection(names) if Path(d) == dest else set())
    subprocess.run(command(p, stage), cwd=stage, env=java.environment(binary), check=True)
    for item in stage.rglob("*"):
        if item.is_symlink():
            raise ValueError(f"Unexpected link: {item}")
    for key in protected:
        src, dst = child(dest, key), child(stage, key)
        if dst.exists() and (key in {"manager", "eula.txt"} or src.exists()):
            raise ValueError(f"Installer supplied protected path {key}. Review stage.")
        if key != "manager" and src.exists():
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
    snapshot = stage / "manager"
    snapshot.mkdir()
    shutil.copy2(profiles.DEFS / name / "profile.json", snapshot)
    if p.pack:
        shutil.copy2(p.pack, snapshot)
    if load(snapshot) != Profile(p.version, p.loader, p.release, p.minimum, p.maximum,
                                  p.port, p.java, snapshot / p.pack.name if p.pack else None):
        raise ValueError("Profile changed during installation")
    properties(stage, p.port)
    launch(p, stage, binary)
    if update:
        previous = BACKUPS / f"{name}-{stamp()}.previous"
        dest.rename(previous)
        try:
            stage.rename(dest)
        except BaseException:
            previous.rename(dest)
            raise
    else:
        stage.rename(dest)
    print(f"Installed {name}")
