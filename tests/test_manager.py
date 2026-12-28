import io
import json
import shutil
import subprocess
import tarfile
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from minecraft_manager import backup, cli, config, installer, java, profiles, server, shared


class ManagerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name).resolve()
        self.defs, self.live, self.bak = root / "defs", root / "live", root / "backups"
        self.folder = self.defs / "sample"
        self.folder.mkdir(parents=True)
        self.live.mkdir()
        self.bak.mkdir()
        self.source = root / "shared.properties.txt"
        self.source.write_text("white-list=false\n")
        for module, key, path in [
            (shared, "SOURCE", self.source), (cli, "LIVE", self.live),
            (profiles, "DEFS", self.defs), (profiles, "ACTIVE", root / "active"),
            (profiles, "LIVE", self.live), (installer, "LIVE", self.live),
            (installer, "BACKUPS", self.bak), (backup, "BACKUPS", self.bak)
        ]:
            self.enterContext(patch.object(module, key, path))
        self.data = dict(type="vanilla", minecraftVersion="26.4", port=25565,
                         memory={"min": "2G", "max": "4G"})
        self.p = self.write()

    def write(self, **extra):
        (self.folder / "profile.json").write_text(json.dumps(self.data | extra))
        return profiles.definition("sample")

    @patch.object(server, "stopped")
    def test_apply_properties(self, stopped):
        self.source.write_text(" # comment\n\n! ignored\n motd = a=b\nwhite-list=false\n")
        for name in ("one", "two"):
            folder = self.live / name
            shutil.copytree(self.folder, folder / "manager")
            (folder / "server.jar").touch()
        (self.live / ".stage-test/manager").mkdir(parents=True)
        first = self.live / "one/server.properties"
        second = self.live / "two/server.properties"
        prefix = b"# keep\r\nlevel-name=custom\r\nserver-port=1234\r\nother=x=y\r\n"
        first.write_bytes(prefix + b"motd = old")
        first.chmod(0o640)
        mode = first.stat().st_mode
        cli.dispatch("apply-properties", "one")
        stopped.assert_called_once()
        self.assertFalse(second.exists())
        self.assertEqual(first.read_bytes(), prefix + b"motd=a=b\r\nwhite-list=false\r\n")
        self.assertEqual(first.stat().st_mode, mode)
        cli.dispatch("apply-properties", None)
        self.assertEqual(second.read_text(), "motd=a=b\nwhite-list=false\n")
        with patch.object(shared, "write_atomic") as write:
            cli.dispatch("apply-properties", None)
            write.assert_not_called()

    def test_failed_properties_replace(self):
        path = self.live / "server.properties"
        path.write_bytes(b"white-list=true")
        with patch.object(shared.os, "replace", side_effect=OSError("failed")):
            with self.assertRaises(OSError):
                shared.apply(self.live, "sample", shared.read())
        self.assertEqual(path.read_bytes(), b"white-list=true")
        self.assertEqual(list(self.live.iterdir()), [path])

    def test_invalid_shared(self):
        for bad in ("missing", "=empty", "bad key=x", "a:1", "a=2", "x=bad\\",
                    "level-name=other", "server-port=42"):
            with self.subTest(bad=bad):
                self.source.write_text("a=1\n" + bad)
                with self.assertRaises(ValueError):
                    installer.apply("sample")
                self.assertFalse(list(self.live.iterdir()))

    def test_invalid(self):
        for extra in [dict(memory={"min": "5G", "max": "4G"}), dict(port=True),
                      dict(port=65536), dict(javaVersion=20), dict(minecraftVersion="../bad"),
                      dict(modpack="bad")]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.write(**extra)
        for name in ["..", "../sample", "/tmp", "a\\b", "-o"]:
            with self.assertRaises(ValueError):
                profiles.definition(name)

    def test_modpack(self):
        del self.data["minecraftVersion"]
        self.data.update(type="modpack", modpack="local.mrpack")
        with self.assertRaises(ValueError):
            self.write(modpack="../local.mrpack")
        pack = self.folder / "local.mrpack"
        with ZipFile(pack, "w") as z:
            z.writestr("modrinth.index.json", json.dumps(
                dict(game="minecraft", dependencies={"minecraft": "1.21.1", "neoforge": "21.1.2"})))
        p = self.write()
        self.assertEqual((p.version, p.loader, p.release), ("1.21.1", "neoforge", "21.1.2"))
        self.assertEqual(installer.command(p, self.live),
                         ["mrpack-install", str(pack), "--server-dir", str(self.live),
                          "--server-file", "server.jar"])
        (self.live / "server.jar").touch()
        (self.live / "user_jvm_args.txt").touch()
        self.assertEqual(installer.launch(p, self.live, Path("java"))[1], "@user_jvm_args.txt")
        self.assertEqual(replace(p, loader="quilt-loader").jar, "mc.jar")

    def test_vanilla(self):
        self.assertEqual(installer.command(self.p, self.live),
                         ["mrpack-install", "server", "vanilla", "--minecraft-version", "26.4",
                          "--server-dir", str(self.live), "--server-file", "server.jar"])

    @patch.object(java, "urlopen")
    def test_metadata(self, request):
        request.side_effect = [
            io.BytesIO(b'{"versions":[{"id":"26.4","url":"https://example.org/meta"}]}'),
            io.BytesIO(b'{"javaVersion":{"majorVersion":25}}'),
        ]
        self.assertEqual(java.required("26.4"), 25)
        self.assertEqual(request.call_count, 2)

    @patch.object(subprocess, "run")
    def test_screen(self, run):
        for listing, expected in [("No Sockets found in /run/screen/S-minecraft.", False),
                                  ("  123.minecraft (Detached)", True),
                                  ("  123.minecraft-test (Attached)", False)]:
            run.return_value = subprocess.CompletedProcess([], int(listing.startswith("No")), listing, "")
            self.assertEqual(server.running(), expected)
        run.return_value = subprocess.CompletedProcess([], 1, "", "Permission denied")
        with self.assertRaises(ValueError):
            server.running()

    @patch.object(java, "required", return_value=21)
    @patch.object(java, "discover", return_value={25: Path("jdk25")})
    def test_java(self, *_):
        with self.assertRaisesRegex(ValueError, "Java 21 required"):
            java.choose(self.p)
        self.assertEqual(java.choose(self.write(javaVersion=25)), Path("jdk25"))
        with self.assertRaises(ValueError):
            java.choose(self.write(javaVersion=17))
        with self.assertRaises(ValueError):
            java.choose(replace(self.p, java=25, loader="neoforge"))

    @patch.object(java, "choose", return_value=Path("java"))
    @patch.object(subprocess, "run")
    def test_update(self, run, _):
        def install(args, cwd, **kwargs):
            (cwd / "server.jar").write_text("new")
        run.side_effect = install
        installer.apply("sample")
        profiles.select("sample")
        self.assertEqual(profiles.active(), "sample")
        with self.assertRaises(ValueError):
            installer.apply("sample")
        dest, _ = profiles.installed("sample")
        props = dest / "server.properties"
        self.assertIn("white-list=false", props.read_text())
        props.write_text("white-list=true\nmotd=keep\nserver-port=25565\n")
        (dest / "world").mkdir()
        (dest / "world/level.dat").write_text("world")
        (dest / "packstate.json").write_text("state")
        self.write(port=25566)
        self.assertEqual(profiles.installed("sample")[1].port, 25565)
        run.side_effect = subprocess.CalledProcessError(1, ["installer"])
        with self.assertRaises(subprocess.CalledProcessError):
            installer.apply("sample", True)
        self.assertEqual(profiles.installed("sample")[1].port, 25565)
        self.assertTrue(list(self.bak.glob("*.tar.gz")))
        run.side_effect = install
        installer.apply("sample", True)
        self.assertEqual(profiles.installed("sample")[1].port, 25566)
        self.assertEqual(props.read_text(), "white-list=false\nmotd=keep\nserver-port=25566\n")
        self.assertEqual((dest / "world/level.dat").read_text(), "world")
        self.assertEqual((dest / "packstate.json").read_text(), "state")

    @patch.object(server, "running", return_value=True)
    def test_busy(self, _):
        for cmd in ["install", "profile", "backup", "start", "apply-properties"]:
            with self.assertRaisesRegex(ValueError, "Stop"):
                cli.dispatch(cmd, "sample")

    @patch.object(server, "running", return_value=True)
    @patch.object(server.time, "sleep")
    @patch.object(server.time, "monotonic", side_effect=[0, 61])
    @patch.object(subprocess, "run")
    def test_timeout(self, run, *_):
        with self.assertRaisesRegex(ValueError, "60 seconds"):
            server.stop()
        self.assertEqual([call.args[0][-1] for call in run.call_args_list],
                         ["save-all flush\r", "stop\r"])

    def test_lock_contention(self):
        locks = Mock(LOCK_EX=2, LOCK_NB=4)
        with patch.dict(sys.modules, {"fcntl": locks, "pwd": Mock()}), \
                patch.object(cli, "ROOT", self.live.parent), \
                patch.object(cli.os, "geteuid", return_value=1001, create=True), \
                patch.object(sys, "argv", ["mc", "update"]), patch.object(cli, "sync") as sync:
            sys.modules["pwd"].getpwuid.return_value.pw_name = "minecraft"
            locks.flock.side_effect = BlockingIOError
            self.assertEqual(cli.main(), 3)
            sync.assert_not_called()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        upstream = base / "upstream"
        upstream.mkdir()
        self.repo = base / "checkout"
        self.enterContext(patch.object(cli, "REPO", self.repo))
        self.enterContext(patch.object(server, "stopped"))
        self.running = self.enterContext(patch.object(server, "running", return_value=False))
        self.stop = self.enterContext(patch.object(server, "stop"))

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.org",
                            "-c", "commit.gpgsign=false", *args], cwd=upstream,
                           capture_output=True, check=True)

        git("init")
        src = upstream / "src/minecraft_manager"
        shutil.copytree(Path(cli.__file__).parent, src, ignore=shutil.ignore_patterns("__pycache__"))
        profile = upstream / "profiles/sample"
        profile.mkdir(parents=True)
        definition = profile / "profile.json"
        data = dict(type="vanilla", minecraftVersion="1.21", port=25565,
                    memory={"min": "1G", "max": "2G"})
        definition.write_text(json.dumps(data))
        (upstream / "shared.properties.txt").write_text("white-list=false\n")
        git("add", "src", "profiles", "shared.properties.txt")
        git("commit", "-m", "initial")
        git("clone", str(upstream), str(self.repo))
        self.dest = self.repo / "servers/sample"
        shutil.copytree(self.repo / "profiles/sample", self.dest / "manager")
        (self.repo / "active-profile.txt").write_text("sample")
        (self.repo / "backups").mkdir()
        (self.dest / "server.jar").write_text("old")
        (self.dest / "world/playerdata").mkdir(parents=True)
        (self.dest / "world/playerdata/user.dat").write_text("player")
        (self.dest / "eula.txt").write_text("eula=false")
        self.session = self.repo / "running"
        self.session.touch()
        self.lock = self.enterContext((self.repo / ".manager.lock").open("a"))
        definition.write_text(json.dumps(data | dict(port=25566)))
        # Only the pulled revision has these stand-ins for external services.
        (src / "server.py").write_text("""
from .config import ROOT
session = ROOT / 'running'
def running():
    return session.exists()
def stop():
    session.unlink()
def stopped():
    assert not running()
def start():
    session.touch()
    if (ROOT / 'fail-start').exists():
        raise ValueError('startup failed')
""")
        with (src / "installer.py").open("a") as stream:
            stream.write("""
from .config import ROOT
java.choose = lambda p: Path('java')
def simulate(args, cwd, **kwargs):
    assert not (ROOT / 'running').exists()
    assert list(BACKUPS.glob('*.tar.gz'))
    if (ROOT / 'fail-install').exists():
        raise ValueError('installer failed')
    (cwd / 'server.jar').write_text('new')
subprocess.run = simulate
original_launch = launch
def launch(p, folder, binary):
    if folder == LIVE / 'sample' and (ROOT / 'fail-validation').exists():
        raise ValueError('published launcher invalid')
    return original_launch(p, folder, binary)
""")
        git("add", "src", "profiles")
        git("commit", "-m", "update")

    def test_sync_only(self):
        cli.dispatch("sync", None)
        self.assertTrue(self.session.exists())
        self.assertEqual(config.load(self.repo / "profiles/sample").port, 25566)
        self.assertEqual(config.load(self.dest / "manager").port, 25565)
        self.assertFalse(list((self.repo / "backups").iterdir()))

    def test_running(self):
        cli.update(self.lock.fileno())
        self.assertTrue(self.session.exists())
        self.assertEqual(config.load(self.dest / "manager").port, 25566)
        self.assertEqual((self.dest / "server.jar").read_text(), "new")
        self.assertEqual((self.dest / "world/playerdata/user.dat").read_text(), "player")
        self.assertEqual((self.dest / "eula.txt").read_text(), "eula=false")
        self.assertTrue(list((self.repo / "backups").glob("*.previous")))

    def test_stopped(self):
        self.session.unlink()
        cli.update(self.lock.fileno())
        self.assertFalse(self.session.exists())

    def check_failure(self, marker):
        (self.repo / marker).touch()
        with self.assertRaisesRegex(ValueError, "aborted"):
            cli.update(self.lock.fileno())
        self.assertFalse(self.session.exists())
        self.assertEqual((self.dest / "server.jar").read_text(), "old")
        self.assertEqual(config.load(self.dest / "manager").port, 25565)
        with tarfile.open(next((self.repo / "backups").glob("*.tar.gz"))) as archive:
            self.assertEqual(archive.extractfile("sample/server.jar").read(), b"old")

    def test_invalid_definition(self):
        cli.sync()
        (self.repo / "profiles/sample/profile.json").write_text("{}")
        with self.assertRaisesRegex(ValueError, "aborted"):
            cli.update(self.lock.fileno())
        self.assertFalse(self.session.exists())
        self.assertFalse(list((self.repo / "backups").iterdir()))
        self.assertEqual((self.dest / "server.jar").read_text(), "old")

    def test_backup_failure(self):
        (self.repo / "backups").rename(self.repo / "unavailable")
        with self.assertRaisesRegex(ValueError, "aborted"):
            cli.update(self.lock.fileno())
        self.assertFalse(self.session.exists())
        self.assertEqual((self.dest / "server.jar").read_text(), "old")
        self.assertFalse(list((self.repo / "servers").glob(".stage-*")))

    def test_restart_failure(self):
        self.check_failure("fail-start")

    def test_validation_failure(self):
        self.check_failure("fail-validation")

    def test_installer_failure(self):
        self.check_failure("fail-install")

    def test_sync_failure(self):
        self.running.return_value = True
        with patch.object(cli, "sync", side_effect=OSError("pull failed")):
            with self.assertRaisesRegex(OSError, "pull failed"):
                cli.update(self.lock.fileno())
        self.stop.assert_called_once()
        self.assertFalse(list((self.repo / "backups").iterdir()))
