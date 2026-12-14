"""Offline checks for a public CQU entry and private per-reader settings."""

from contextlib import ExitStack, redirect_stdout, redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS / "chrome-service"))
import manage

CQU = "https://lib.cqu.edu.cn/index"
ORIGIN = "https://lib.cqu.edu.cn"


class CquLibrary(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.root = base / "student profile"
        self.library = self.root / "library.json"
        stack.enter_context(patch.object(manage, "UNIT_DIR", base / "systemd"))
        stack.enter_context(patch.object(manage, "CONFIG", base / "untouched.toml"))
        stack.enter_context(patch.object(manage, "system", return_value=False))
        stack.enter_context(patch.object(manage.shutil, "which", return_value="/bin/mock"))
        stack.enter_context(patch.object(manage.subprocess, "check_output", return_value="22.16.0"))
        self.npm = stack.enter_context(patch.object(manage.subprocess, "run"))
        self.ready = stack.enter_context(patch.object(manage, "ready"))
        self.locate = stack.enter_context(patch.object(manage, "locate_library"))

    def cli(self, *args):
        stream = StringIO()
        previous = os.umask(0o077)
        try:
            argv = ["manage.py", *args, "--root", str(self.root), "--instance", "trial"]
            with patch.object(sys, "argv", argv), redirect_stdout(stream), redirect_stderr(stream):
                manage.main()
        finally:
            os.umask(previous)
        return stream.getvalue()

    def test_preset_writes_only_public_home_and_retains_settings_on_reinstall(self):
        self.cli("install", "--preset", "cqu")
        self.assertEqual(json.loads(self.library.read_bytes()), {"url": CQU})
        self.assertEqual(self.library.stat().st_mode & 0o777, 0o600)
        self.assertFalse(manage.CONFIG.exists())
        self.assertFalse(manage.Service().file.exists())
        self.assertNotIn("cqu.edu.cn", manage.Service("trial").file.read_text())
        self.cli("install", "--preset", "cqu")
        self.npm.assert_called_once()
        self.cli("uninstall")
        self.assertEqual(manage.read_library(self.root), CQU)
        self.cli("install")
        self.assertEqual(manage.read_library(self.root), CQU)

    def test_generic_install_explicit_change_and_clear(self):
        self.cli("install")
        self.assertFalse(self.library.exists())
        with self.assertRaisesRegex(ValueError, "configure-library"):
            self.cli("install", "--preset", "cqu")
        self.cli("configure-library", "--url", "https://example.edu/")
        original = self.library.read_bytes()
        with self.assertRaisesRegex(ValueError, "existing library"):
            self.cli("install", "--preset", "cqu")
        with self.assertRaisesRegex(ValueError, "Different library"):
            self.cli("locate-library", "--preset", "cqu")
        self.locate.assert_not_called()
        self.assertEqual(self.library.read_bytes(), original)
        self.cli("configure-library", "--preset", "cqu")
        self.assertEqual(manage.read_library(self.root), CQU)
        self.cli("configure-library", "--clear")
        self.assertFalse(self.library.exists())

    def test_after_switch_reject_old_service_and_only_return_matching_id(self):
        self.cli("install", "--preset", "cqu")
        for origin in ("https://other.example.edu", ORIGIN + ".invalid", ORIGIN + "@example.org"):
            self.locate.return_value = dict(state="located", origin=origin, pageId=4)
            with self.assertRaisesRegex(ValueError, "Unexpected library page"):
                self.cli("locate-library", "--preset", "cqu")
        match = dict(state="located", origin=ORIGIN, pageId=7)
        self.locate.return_value = dict(match, other="private")
        self.assertEqual(json.loads(self.cli("locate-library", "--preset", "cqu")), match)
        for wrong in (False, None, "7", -1):
            with self.assertRaises(ValueError):
                manage.check_location(dict(match, pageId=wrong), CQU)

    def test_startup_failure_reverts_only_new_settings(self):
        self.ready.side_effect = ValueError("startup failed")
        with self.assertRaisesRegex(ValueError, "startup failed"):
            self.cli("install", "--preset", "cqu")
        self.assertFalse(self.library.exists())
        manage.configure_library(self.root, CQU)
        with self.assertRaisesRegex(ValueError, "startup failed"):
            self.cli("install", "--preset", "cqu")
        self.assertEqual(manage.read_library(self.root), CQU)

    def test_settings_created_during_npm_are_not_overwritten(self):
        self.npm.side_effect = lambda *a, **kw: manage.configure_library(self.root, "https://other.edu")
        with self.assertRaises(FileExistsError):
            self.cli("install", "--preset", "cqu")
        self.assertEqual(manage.read_library(self.root), "https://other.edu")
        self.ready.assert_not_called()

    def test_preset_is_explicit_and_mutually_exclusive(self):
        for args in [("install", "--preset", "unknown"), ("install", "--url", CQU),
                     ("uninstall", "--preset", "cqu"), ("configure-library",),
                     ("configure-library", "--preset", "cqu", "--clear"),
                     ("configure-library", "--preset", "cqu", "--url", CQU)]:
            with self.subTest(args=args), self.assertRaises(SystemExit):
                self.cli(*args)
        self.assertFalse(self.root.exists())

    def test_guide_is_reachable_from_both_skill_entries(self):
        root = TOOLS.parent
        for path in ("SKILL.md", "skills/undermind-literature-review/SKILL.md"):
            entry = (root / path).read_text()
            self.assertIn("弘深搜索", entry)
            self.assertIn("references/cqu.md", entry)
        guide = (root / "references/cqu.md").read_text()
        for token in [CQU, "locate_library_page", "不改原台账、不上传", "验证码", "原标签"]:
            self.assertIn(token, guide)
