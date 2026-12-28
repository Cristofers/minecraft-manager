import argparse
import os
import subprocess
import sys
import tarfile
from zipfile import BadZipFile

from . import installer, profiles, server
from .backup import backup
from .config import DEFS, LIVE, REPO, ROOT, child


def dispatch(cmd: str, name: str | None) -> list[str] | None:
    if cmd == "sync":
        subprocess.run(["git", "-C", str(REPO), "pull", "--ff-only"], check=True)
    elif cmd == "profiles":
        current = profiles.active() if profiles.ACTIVE.exists() else None
        names = {d.name for base in (DEFS, LIVE) for d in base.iterdir()
                 if d.is_dir() and not d.name.startswith(".")}
        for key in sorted(names):
            state = "installed" if child(LIVE, key).exists() else "available"
            print("*" if current == key else " ", key, state)
    elif cmd == "status":
        print("Session:", "running" if server.running() else "stopped")
        if not profiles.ACTIVE.exists():
            print("No active profile")
            return
        current = profiles.active()
        _, p = profiles.installed(current)
        print(f"Active: {current} | Minecraft {p.version} | {p.loader} {p.release}")
    elif cmd == "console":
        if not server.running():
            raise ValueError("No running session")
        return ["screen", "-r", server.SESSION]
    elif cmd == "logs":
        folder, _ = profiles.installed(profiles.active())
        return ["tail", "-n", "100", "-F", str(child(child(folder, "logs"), "latest.log"))]
    elif cmd == "start":
        server.start()
    elif cmd == "stop":
        server.stop()
    elif cmd == "restart":
        server.stop()
        server.start()
    else:
        server.stopped()
        if cmd == "profile":
            profiles.select(name)
        elif cmd == "install":
            installer.apply(name)
        elif cmd == "update":
            installer.apply(profiles.active(), update=True)
        elif cmd == "backup":
            backup(profiles.installed(profiles.active())[0])


def main() -> int:
    parser = argparse.ArgumentParser(prog="mc")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in "start stop restart status console logs profiles profile install sync update backup".split():
        action = sub.add_parser(cmd)
        if cmd in ("profile", "install"):
            action.add_argument("name")
    args = parser.parse_args()
    try:
        import fcntl
        import pwd
        if os.geteuid() == 0 or pwd.getpwuid(os.geteuid()).pw_name != "minecraft":
            raise ValueError("Run as minecraft using the setup.sh wrapper")
        os.environ["LC_ALL"] = "C"
        with (ROOT / ".manager.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print("Another operation is in progress", file=sys.stderr)
                return 3
            interactive = dispatch(args.command, getattr(args, "name", None))
        if interactive:
            return subprocess.call(interactive)
        return 0
    except (OSError, ValueError, KeyError, BadZipFile, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(f"mc: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
