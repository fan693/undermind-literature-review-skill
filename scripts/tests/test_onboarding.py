"""Fresh homes, versioned Node dependencies and old projects without a developer checkout."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import distribution
from releases import ROOT, marked_entry, node_root
from review import library_access


class Onboarding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.library = self.home / "new user" / "文献"
        self.modules = self.home / "node runtime"
        environment = patch.dict(os.environ, HOME=str(self.home), UNDERMIND_PDF_ROOT=str(self.library),
                                 UNDERMIND_NODE_ROOT=str(self.modules))
        environment.start()
        self.addCleanup(environment.stop)

    def review(self, *args):
        proc = subprocess.run([sys.executable, "-BS", SCRIPTS / "review.py", *args],
                              cwd=self.home, check=True, capture_output=True, text=True)
        return json.loads(proc.stdout)

    def test_fresh_doctor_does_not_create_missing_parents_and_init_succeeds(self):
        result = self.review("doctor")
        self.assertTrue(result["writable"])
        self.assertFalse(result["literature_root_exists"])
        self.assertEqual(result["writable_checked_at"], str(self.home))
        self.assertFalse(self.library.parent.exists())
        plan = self.review("init", "--question", "synthetic review")
        self.assertTrue(Path(plan["plan"]).is_file())
        self.assertTrue(self.review("doctor")["literature_root_exists"])

    def test_library_access_checks_permissions_and_non_directory_parents(self):
        with patch("review.os.access", return_value=False) as access:
            self.assertFalse(library_access(self.library)["writable"])
            access.assert_called_once_with(self.home, os.W_OK | os.X_OK)
        self.library.parent.write_bytes(b"example")
        self.assertFalse(library_access(self.library)["writable"])
        self.assertFalse(library_access(self.library.parent)["writable"])

    def test_ledger_only_status_from_unrelated_directory_is_read_only(self):
        self.library.mkdir(parents=True)
        ledger = self.library / "state.json"
        original = json.dumps(dict(schema_version=1, workspace_id="demo", source="demo", papers={})).encode()
        ledger.write_bytes(original)
        self.assertIn("state.json", self.review("status", self.library)["files"])
        self.assertEqual(ledger.read_bytes(), original)
        self.assertFalse((self.library / "review.json").exists())

    def test_runtime_preview_and_invalid_roots_never_invoke_npm(self):
        with patch("distribution.subprocess.run") as run:
            self.assertFalse(distribution.runtime()["applied"])
            self.assertFalse(self.modules.exists())
            for target in ("node", str(ROOT / "node-runtime")):
                with self.subTest(target=target), patch.dict(os.environ, UNDERMIND_NODE_ROOT=target):
                    with self.assertRaises(ValueError):
                        distribution.runtime(apply=True)
            self.modules.symlink_to(self.home)
            with self.assertRaises(ValueError):
                distribution.runtime(apply=True)
            run.assert_not_called()

    def test_runtime_never_cleans_an_existing_directory(self):
        self.modules.mkdir()
        private = self.modules / "keep.txt"
        private.write_text("synthetic")
        with patch("distribution.subprocess.run") as run, self.assertRaisesRegex(ValueError, "marked"):
            distribution.runtime(apply=True)
        run.assert_not_called()
        self.assertEqual(private.read_text(), "synthetic")

    def test_failed_npm_does_not_leave_partial_install(self):
        with patch("distribution.shutil.which", return_value="/mock"), \
                patch("distribution.subprocess.run") as run:
            run.return_value.returncode = 1
            with self.assertRaisesRegex(ValueError, "npm ci"):
                distribution.runtime(apply=True)
        self.assertFalse(self.modules.exists())
        self.assertFalse(any(self.home.glob(".review-node-*")))

    def test_node_setup_stages_only_lock_files_and_is_idempotent(self):
        version = json.loads((ROOT / "package.json").read_text())["dependencies"]["marked"]

        def install(args, *, cwd, stdout):
            self.assertIn("--ignore-scripts", args)
            self.assertNotEqual(cwd, self.modules)
            self.assertEqual({f.name for f in cwd.iterdir()}, {"package.json", "package-lock.json"})
            package = cwd / "node_modules/marked"
            (package / "lib").mkdir(parents=True)
            (package / "lib/marked.esm.js").write_text("// test")
            (package / "package.json").write_text(json.dumps(dict(name="marked", version=version)))
            return subprocess.CompletedProcess(args, 0)

        with patch("distribution.shutil.which", return_value="/mock"), \
                patch("distribution.subprocess.run", side_effect=install) as run:
            self.assertTrue(distribution.runtime(apply=True)["applied"])
            self.assertEqual(distribution.runtime(apply=True)["action"], "unchanged")
            run.assert_called_once()
        self.assertTrue(marked_entry(node_root()).is_file())
        (self.modules / "node_modules/marked/package.json").write_text('{"name":"marked","version":"0.0.0"}')
        with self.assertRaisesRegex(ValueError, "marked"):
            marked_entry(node_root())

    def test_default_runtime_is_under_home_and_uses_lock_identity(self):
        del os.environ["UNDERMIND_NODE_ROOT"]
        self.assertTrue(node_root().is_relative_to(self.home))
        with patch("releases.digest", return_value="f" * 64):
            self.assertEqual(node_root().name, "f" * 16)
