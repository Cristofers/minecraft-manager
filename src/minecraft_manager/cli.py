import argparse
import os
import subprocess
import sys
import tarfile
import tempfile
from zipfile import BadZipFile

from . import installer, profiles, server, shared
from .backup import backup
from .config import DEFS, LIVE, REPO, ROOT, child


def sync() -> None:
    subprocess.run(["git", "-C", str(REPO), "pull", "--ff-only"], check=True)


def ensure_stopped() -> None:
    if server.running():
        server.stop()
    server.stopped()


def update_server() -> None:
    name = profiles.active()
    installer.update_profile(name)
    restart = server.running()
    if restart:
        server.stop()
    server.stopped()
    previous = installer.apply(name, update=True)
    if restart:
        try:
            server.start()
        except BaseException:
            # A failed start may still have spawned a process.
            ensure_stopped()
            dest = child(LIVE, name)
            failed = LIVE / f".stage-{previous.name}.failed"
            dest.rename(failed)
            previous.rename(dest)
            raise


# Private worker status distinguishes handled failures from interpreter errors.
UPDATE_ABORTED = 4


def update_worker() -> int:
    try:
        update_server()
        return 0
    except Exception as error:
        print(f"mc: update failed: {error}", file=sys.stderr)
        ensure_stopped()
        return UPDATE_ABORTED


def update(lock_fd: int) -> None:
    # Parent owns the manager lock. Pass it through so even a parent exit
    # cannot unlock the checkout while the fresh interpreter is publishing.
    try:
        sync()
        with tempfile.TemporaryDirectory() as cache:
            result = subprocess.run(
                [sys.executable, "-E", "-s", "-B", "-X", f"pycache_prefix={cache}",
                 "-c", "from minecraft_manager.cli import update_worker; raise SystemExit(update_worker())"],
                cwd=REPO / "src", pass_fds=(lock_fd,) if os.name == "posix" else ())
            if result.returncode != UPDATE_ABORTED:
                result.check_returncode()
    except BaseException as error:
        # Includes Git and interpreter failures before normal shutdown.
        try:
            ensure_stopped()
        except Exception as stop_error:
            raise ValueError(f"Update failed ({error}). Cannot confirm shutdown: {stop_error}") from error
        raise
    if result.returncode == UPDATE_ABORTED:
        raise ValueError("Update aborted. Server stopped. See error above.")


def dispatch(cmd: str, name: str | None) -> list[str] | None:
    if cmd == "sync":
        sync()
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
        elif cmd == "apply-properties":
            settings = shared.read()
            names = [name] if name is not None else sorted(
                d.name for d in LIVE.iterdir()
                if not d.name.startswith(".") and (d / "manager").is_dir())
            if not names:
                print("No installed profiles")
            for key in names:
                folder, _ = profiles.installed(key)
                shared.apply(folder, key, settings)
        elif cmd == "backup":
            backup(profiles.installed(profiles.active())[0])


def main() -> int:
    parser = argparse.ArgumentParser(prog="mc")
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in "start stop restart status console logs profiles profile install sync update backup".split():
        action = sub.add_parser(cmd)
        if cmd in ("profile", "install"):
            action.add_argument("name")
    sub.add_parser("apply-properties").add_argument("name", nargs="?", metavar="PROFILE")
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
            if args.command == "update":
                update(lock.fileno())
                return 0
            interactive = dispatch(args.command, getattr(args, "name", None))
        if interactive:
            return subprocess.call(interactive)
        return 0
    except (OSError, ValueError, KeyError, BadZipFile, tarfile.TarError, subprocess.SubprocessError) as exc:
        print(f"mc: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
