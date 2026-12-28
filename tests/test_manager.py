import io
import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from minecraft_manager import backup, cli, config, installer, java, profiles, server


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
        for module, key, path in [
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
        self.assertEqual((dest / "world/level.dat").read_text(), "world")
        self.assertEqual((dest / "packstate.json").read_text(), "state")

    @patch.object(server, "running", return_value=True)
    def test_busy(self, _):
        for cmd in ["install", "profile", "backup", "update", "start"]:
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
