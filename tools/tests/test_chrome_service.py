"""Offline checks for the optional desktop service. Never touch the user's browser."""

import importlib.util
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SERVICE = Path(__file__).resolve().parents[1] / "chrome-service"
sys.path.insert(0, str(SERVICE))
import manage

PARSER = any(importlib.util.find_spec(name) for name in ("tomllib", "tomli", "toml"))


@unittest.skipUnless(PARSER, "Automatic Codex integration requires a TOML parser")
class Configuration(unittest.TestCase):
    def test_only_the_command_changes_and_restore_preserves_other_edits(self):
        original = b'[mcp_servers.chrome-devtools]\ncommand = "/old"\ncwd = "/work"\n'
        extra = b'[mcp_servers.demo]\ncommand = "new"\n'
        updated, state = manage.configure(original, "/demo path/connect")
        self.assertEqual(updated, original.replace(b"/old", b"/demo path/connect"))
        self.assertEqual(manage.restore(updated + extra, state), original + extra)
        with self.assertRaises(ValueError):
            manage.restore(updated.replace(b"/demo", b"/different"), state)

    def test_new_stanza_is_reversible(self):
        raw = b'model = "demo"'
        updated, state = manage.configure(raw, "/example/connect")
        self.assertEqual(manage.restore(updated, state), raw)
        with self.assertRaises(ValueError):
            manage.restore(updated + b'tool_timeout_sec = 55\n', state)

    def test_custom_settings_are_not_overwritten(self):
        for option in (b'args = ["--autoConnect"]', b'enabled = false'):
            with self.assertRaises(ValueError):
                manage.configure(b'[mcp_servers.chrome-devtools]\ncommand = "old"\n' + option,
                                 "/demo/connect")


class DesktopService(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()

    def test_library_is_optional_private_and_reversible(self):
        root = self.folder
        url = "https://library.example.edu/index"
        self.assertIsNone(manage.read_library(root))
        manage.configure_library(root, url)
        self.assertEqual(manage.read_library(root), url)
        settings = root / "library.json"
        self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
        for bad in ("http://library.example.edu", url + "?ticket=secret", url + "#token",
                    "https://user@example.edu/", "https://example.edu/../login", "https://127.0.0.1"):
            with self.assertRaises(ValueError):
                manage.configure_library(root, bad)
            self.assertEqual(manage.read_library(root), url)
        manage.remove_files(root)
        self.assertEqual(manage.read_library(root), url)
        manage.configure_library(root, None)
        self.assertFalse(settings.exists())

    def test_library_settings_reject_symlinks_and_public_files(self):
        path = self.folder / "library.json"
        path.symlink_to(self.folder / "missing")
        with self.assertRaises(ValueError):
            manage.configure_library(self.folder, None)
        self.assertTrue(path.is_symlink())
        path.unlink()
        manage.configure_library(self.folder, "https://library.example.edu")
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            manage.read_library(self.folder)

    def test_no_debug_port_or_login_profile(self):
        source = (SERVICE / "bridge.mjs").read_text()
        for forbidden in ("--autoConnect", "--remote-debugging-port", "--no-sandbox", "--browserUrl"):
            self.assertNotIn(forbidden, source)
        self.assertIn("--userDataDir=", source)
        self.assertIn("--redact-network-headers", source)
        unit = manage.unit_text(self.folder, "/bin/node", "/bin/google-chrome").decode()
        self.assertIn("WantedBy=graphical-session.target", unit)
        self.assertIn("RuntimeDirectoryMode=0700", unit)
        self.assertIn("UMask=0077", unit)

    def test_symlinks_and_repositories_are_rejected(self):
        link = self.folder / "link"
        link.symlink_to(self.folder)
        with self.assertRaises(ValueError):
            manage.check_root(link)
        marker = self.folder / ".git"
        marker.mkdir()
        manage.check_root(self.folder / "data")
        (marker / "HEAD").write_text("ref: refs/heads/main")
        with self.assertRaises(ValueError):
            manage.check_root(self.folder / "data")
        nested = self.folder / "subdir"
        (nested / ".git").mkdir(parents=True)
        with self.assertRaises(ValueError):
            manage.check_root(nested / "data")

    def test_config_symlink_survives_an_atomic_edit(self):
        target = self.folder / "settings"
        target.write_bytes(b"original")
        link = self.folder / "config.toml"
        link.symlink_to(target)
        manage.atomic(link.resolve(), b"updated", expected=b"original")
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), b"updated")

    def test_guarded_replace_preserves_changes(self):
        file = self.folder / "config"
        file.write_bytes(b"user edit")
        with self.assertRaises(ValueError):
            manage.atomic(file, b"replacement", expected=b"old content")
        self.assertEqual(file.read_bytes(), b"user edit")

    def test_failed_start_rolls_back_and_keeps_profile(self):
        root = self.folder / "service"
        profile = root / "profile"
        root.mkdir(mode=0o700)
        profile.mkdir(mode=0o700)
        marker = profile / "fixture"
        marker.write_bytes(b"preserve")
        unit = self.folder / manage.Service().unit
        with patch.object(manage, "UNIT_DIR", self.folder), \
                patch.object(manage, "system", return_value=False), \
                patch.object(manage.shutil, "which", return_value="/usr/bin/mock"), \
                patch.object(manage.subprocess, "check_output", return_value="22.16.0"), \
                patch.object(manage.subprocess, "run"), \
                patch.object(manage, "ready", side_effect=ValueError("timeout")):
            with self.assertRaisesRegex(ValueError, "timeout"):
                manage.install(root, False)
        self.assertFalse(unit.exists())
        self.assertEqual(list(root.iterdir()), [profile])
        self.assertEqual(marker.read_bytes(), b"preserve")

    @unittest.skipUnless(shutil.which("node"), "Node.js required")
    def test_client_protocol(self):
        subprocess.run(["node", "--test", str(SERVICE / "test_bridge.mjs")],
                       check=True, timeout=10, stdout=subprocess.DEVNULL)
