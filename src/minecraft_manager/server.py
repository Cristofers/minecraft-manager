import re
import socket
import subprocess
import time

from . import java, profiles
from .config import ROOT
from .installer import launch, properties

SESSION = "minecraft"
PROCESS_LOCK = ROOT / ".minecraft-process.lock"


def running() -> bool:
    result = subprocess.run(["screen", "-ls"], capture_output=True, text=True)
    listing = result.stdout + result.stderr
    matches = re.findall(r"^\s*\d+\.minecraft\s+(.+)$", listing, re.M)
    if len(matches) > 1 or any("Dead" in line for line in matches):
        raise ValueError("Ambiguous or stale minecraft sessions. Inspect screen -ls")
    if result.returncode and "No Sockets found" not in listing:
        raise ValueError(f"Screen lookup failed: {listing.strip()}")
    return bool(matches)


def stopped() -> None:
    if running():
        raise ValueError("Stop the minecraft session first")
    import fcntl
    with PROCESS_LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Minecraft process still holds its lock. Inspect Screen before retrying.")


def start() -> None:
    stopped()
    folder, p = profiles.installed(profiles.active())
    properties(folder)
    binary = java.choose(p)
    args = launch(p, folder, binary)
    with socket.socket() as sock:
        sock.bind(("", p.port))
    subprocess.run(["screen", "-dmS", SESSION, "flock", "-n", str(PROCESS_LOCK), *args], cwd=folder,
                   env=java.environment(binary), check=True)
    time.sleep(1)
    if not running():
        raise ValueError("Server exited. Check mc logs and review eula.txt")
    print("Minecraft session started")


def stop() -> None:
    if not running():
        print("Already stopped")
        return
    for message in ("save-all flush", "stop"):
        subprocess.run(["screen", "-S", SESSION, "-p", "0", "-X", "stuff", message + "\r"],
                       check=True)
        if message != "stop":
            time.sleep(5)
            if not running():
                return
    deadline = time.monotonic() + 60
    while running():
        if time.monotonic() >= deadline:
            raise ValueError("Still running after 60 seconds. Inspect mc console")
        time.sleep(1)
    print("Minecraft stopped")
