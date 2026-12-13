"""Build from a small, private-data-free fixture. No systemd or browser required."""

import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

TOOLS = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(TOOLS), str(TOOLS / "chrome-service")]
import build_chrome_service as release
import manage


class ClientEntries(unittest.TestCase):
    def test_config_generation_ignores_saved_settings_and_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / 'demo one'
            path = str(root / "connect")
            entry = dict(command=path, args=[])
            stdio = dict(entry, type="stdio")
            expected = {
                "claude": stdio,
                "pi": {"servers": {"chrome": entry}},
                "generic": {"mcpServers": {"chrome-devtools": entry}},
                "vscode": {"servers": {"chrome-devtools": stdio}},
            }
            config = Path(folder) / "config.toml"
            config.write_text('other = "private example"\n')
            with patch.object(manage, "CONFIG", config):
                for name, document in expected.items():
                    self.assertEqual(json.loads(manage.client_config(root, name)), document)
                self.assertEqual(manage.client_config(root, "codex"),
                                 '[mcp_servers.chrome-devtools]\ncommand = ' + json.dumps(path))
            self.assertEqual(config.read_text(), 'other = "private example"\n')
            self.assertFalse(root.exists())

    def test_named_service_uses_separate_user_unit_and_socket(self):
        default, test = manage.Service(), manage.Service("test-run")
        self.assertNotEqual(test.endpoint, default.endpoint)
        self.assertNotEqual(test.file, default.file)
        unit = manage.unit_text(Path("/tmp/demo"), "/bin/node", "/bin/chrome", test).decode()
        self.assertIn("RuntimeDirectory=" + test.name + "\n", unit)
        self.assertIn('"' + test.name + '"', unit)
        for value in ("..", "/tmp", "a/b", "a b", "a" * 25, "x\n", None):
            with self.assertRaises(ValueError):
                manage.Service(value)

    def test_receipt_for_different_instance_cannot_stop_a_unit(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "installed.json").write_text('{"instance":"other"}')
            with patch.object(manage, "system") as system:
                with self.assertRaisesRegex(ValueError, "Different installation"):
                    manage.uninstall(root, manage.Service())
                system.assert_not_called()


class ServiceArchive(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / release.SOURCE
        self.source.mkdir(parents=True)
        self.git("init", "-q")
        for name in release.DOCUMENTS:
            shutil.copyfile(TOOLS.parent / name, self.root / name)
        for name in release.FILES:
            shutil.copyfile(TOOLS / "chrome-service" / name, self.source / name)
        self.git("add", "tools", *release.DOCUMENTS)
        self.git("commit", "-qm", "service fixture")

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        subprocess.run(["git", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "commit.gpgsign=false", *args], cwd=self.root, env=env, check=True)

    def test_untracked_browser_state_cannot_enter_archive(self):
        for name in ("profile/Cookies", "workspace/private.txt", "installed.json", "library.json",
                     "connect", "client-configs/pi.json", "node_modules/demo/code.js"):
            path = self.source / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("local fixture only")
        commit, data = release.package(self.root)
        self.assertEqual(release.package(self.root), (commit, data))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            expected = {release.NAME + "/" + n for n in (*release.FILES, *release.DOCUMENTS)}
            self.assertEqual(set(archive.namelist()), expected)
            for name in archive.namelist():
                self.assertNotIn(b"local fixture only", archive.read(name))

    def test_tracked_runtime_receipt_and_uncommitted_source_are_rejected(self):
        (self.source / "README.md").write_text("local changes")
        with self.assertRaises(ValueError):
            release.package(self.root)
        self.git("restore", "tools")
        (self.source / "installed.json").write_text("{}")
        self.git("add", "-f", "tools/chrome-service/installed.json")
        self.git("commit", "-qm", "simulate a mistakenly tracked receipt")
        with self.assertRaises(ValueError):
            release.package(self.root)
