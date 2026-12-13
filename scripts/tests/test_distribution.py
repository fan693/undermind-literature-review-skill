"""Release fixtures never read a user's installed skills or write to Git-managed copies."""

import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import warnings
from zipfile import ZipFile, ZipInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from distribution import install, rollback, snapshot
from releases import (MANIFEST, MARKETPLACE, MARKETPLACE_TEMPLATE, NAME, PLUGIN, PLUGIN_FILES,
                      REQUIRED, ROOT, build, directory, encode, pack, read_archive, verify,
                      verify_marketplace)


def fixture():
    files = {key: (ROOT / key).read_bytes() for key in REQUIRED}
    files.update(dict.fromkeys(PLUGIN_FILES, b"{}"))
    files[PLUGIN] = encode({"name": NAME, "version": "2.2.0"})
    files[MARKETPLACE] = encode({"name": "test", "plugins": [
        {"name": NAME, "source": {"source": "local", "path": "./"}}]})
    return files


class Distribution(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root / NAME
        self.archive = self.create_package()

    def create_package(self, kind="skill", commit="a" * 40):
        filename, data = pack(fixture(), kind, commit)
        path = self.root / (commit[0] + filename)
        path.write_bytes(data)
        return path

    def legacy(self):
        (self.target / "scripts").mkdir(parents=True)
        (self.target / "SKILL.md").write_text(f"---\nname: {NAME}\n---\n")
        (self.target / "scripts/ledger.py").write_bytes(b"# original\n")
        return directory(self.target)

    def test_clean_commit_reproducible_two_layouts_no_research(self):
        root = self.root / "repo"
        root.mkdir()

        def git(*args):
            subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                            "-c", "commit.gpgsign=false", *args], cwd=root, check=True, capture_output=True)

        git("init")
        source = {**fixture(), "Research/state.json": b"private", "report.pdf": b"private", ".env": b"private"}
        source[MARKETPLACE_TEMPLATE] = source.pop(MARKETPLACE)
        for name, data in source.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        git("add", "--", *source)
        git("commit", "-m", "fixture")
        first = build(self.root / "one", root)
        self.assertEqual(first, build(self.root / "two", root))
        self.assertEqual(first, build(self.root / "one", root))
        outputs = {}
        for name in first["sha256"]:
            path = self.root / "one" / name
            self.assertEqual(path.read_bytes(), (self.root / "two" / name).read_bytes())
            files = read_archive(path)
            meta = verify(files)
            self.assertEqual(meta["commit"], first["commit"])
            del files[MANIFEST]
            outputs[meta["kind"]] = files
        self.assertEqual(set(outputs["skill"]), REQUIRED)
        self.assertEqual(outputs["plugin"], fixture())
        self.assertNotIn(MARKETPLACE_TEMPLATE, outputs["plugin"])
        self.assertFalse((root / MARKETPLACE).exists())
        self.assertEqual(outputs["skill"], {k: v for k, v in outputs["plugin"].items() if k not in PLUGIN_FILES})
        (root / "SKILL.md").write_text("dirty")
        with self.assertRaises(ValueError):
            build(self.root / "dirty", root)

    def test_marketplace_rejects_private_files_and_runtime_caches(self):
        install(self.create_package("plugin"), self.target, apply=True)
        self.assertEqual(verify_marketplace(self.target)["kind"], "plugin")
        for key in (".git", ".env", "Research", "Papers", ".venv", "node_modules", "scripts/__pycache__"):
            marker = self.target / key
            if key == ".env":
                marker.write_text("synthetic")
            else:
                marker.mkdir()
            with self.subTest(key=key), self.assertRaises(ValueError):
                verify_marketplace(self.target)
            self.assertTrue(marker.exists())
            if marker.is_file():
                marker.unlink()
            else:
                marker.rmdir()

    def test_marketplace_rejects_skill_and_sources_outside_the_package(self):
        install(self.archive, self.target, apply=True)
        with self.assertRaisesRegex(ValueError, "插件包"):
            verify_marketplace(self.target)
        files = fixture()
        files[MARKETPLACE] = encode({"plugins": [{"name": NAME, "source": {"source": "local", "path": "../"}}]})
        filename, data = pack(files, "plugin", "a" * 40)
        path = self.root / filename
        path.write_bytes(data)
        other = self.root / "other"
        other.mkdir()
        install(path, other / NAME, apply=True)
        with self.assertRaisesRegex(ValueError, "当前分发目录"):
            verify_marketplace(other / NAME)

    def test_clean_plugin_checks_itself_without_creating_bytecode(self):
        install(self.create_package("plugin"), self.target, apply=True)
        before = sorted(self.target.rglob("*"))
        env = os.environ.copy()
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        subprocess.run([sys.executable, "-S", self.target / "scripts/review.py", "dist", "verify",
                        self.target, "--marketplace"], env=env, check=True, capture_output=True)
        self.assertEqual(sorted(self.target.rglob("*")), before)

    def test_legacy_preview_upgrade_idempotency_and_exact_restore(self):
        original = self.legacy()
        preview = install(self.archive, self.target)
        self.assertEqual(directory(self.target), original)
        self.assertFalse(preview["applied"])
        self.assertEqual(preview["action"], "upgrade")
        before = preview["before"]["digest"]
        for invalid in (None, "stale"):
            with self.assertRaises(ValueError):
                install(self.archive, self.target, apply=True, expect=invalid)
        done = install(self.archive, self.target, apply=True, expect=before)
        self.assertEqual(install(self.archive, self.target, apply=True)["action"], "unchanged")
        backup = Path(done["backup"])
        self.assertFalse(rollback(self.target, backup)["applied"])
        self.assertEqual(snapshot(self.target), done["after"])
        self.assertTrue(rollback(self.target, backup, apply=True)["applied"])
        self.assertEqual(original, directory(self.target))
        with self.assertRaises(ValueError):
            rollback(self.target, backup, apply=True)

    def test_plugin_fresh_install_and_versioned_rollback(self):
        original = self.create_package("plugin")
        self.assertEqual(install(original, self.target)["action"], "install")
        self.assertFalse(self.target.exists())
        first = install(original, self.target, apply=True)
        with self.assertRaises(ValueError):
            install(self.archive, self.target, expect=first["after"]["digest"], apply=True)
        second = install(self.create_package("plugin", "b" * 40), self.target,
                         expect=first["after"]["digest"], apply=True)
        self.assertEqual(second["after"]["commit"], "b" * 40)
        rollback(self.target, Path(second["backup"]), apply=True)
        self.assertEqual(snapshot(self.target), first["after"])

    def test_rollback_refuses_changes_to_backup_or_installation(self):
        self.legacy()
        result = install(self.archive, self.target, apply=True, expect=snapshot(self.target)["digest"])
        backup = Path(result["backup"])
        for root in (backup / "previous", self.target):
            with self.subTest(root=root):
                path = root / "SKILL.md"
                before = path.read_bytes()
                path.write_bytes(b"local changes")
                with self.assertRaises(ValueError):
                    rollback(self.target, backup, apply=True)
                self.assertEqual(path.read_bytes(), b"local changes")
                path.write_bytes(before)

    def test_unexpected_files_git_and_symlinks_keep_original(self):
        self.legacy()
        for name in ("state.json", "Research", "node_modules", ".git", "scripts/link.py"):
            path = self.target / name
            if name == "scripts/link.py":
                path.symlink_to(self.target / "SKILL.md")
            elif name == "state.json":
                path.write_bytes(b"data")
            else:
                path.mkdir()
            with self.subTest(name=name), self.assertRaises(ValueError):
                install(self.archive, self.target)
            self.assertTrue(path.exists())
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink()
        self.assertEqual((self.target / "scripts/ledger.py").read_bytes(), b"# original\n")

    def test_empty_ancestor_git_directory_allows_upgrade_and_rollback(self):
        (self.root / ".git").mkdir()
        self.target = self.root / ".codex" / "skills" / NAME
        original = self.legacy()
        plan = install(self.archive, self.target)
        done = install(self.archive, self.target, apply=True, expect=plan["before"]["digest"])
        rollback(self.target, Path(done["backup"]), apply=True)
        self.assertEqual(directory(self.target), original)
        self.assertEqual(list((self.root / ".git").iterdir()), [])

    def test_incomplete_or_linked_ancestor_git_marker_blocks_install(self):
        marker = self.root / ".git"
        marker.mkdir()
        (marker / "config").write_text("[core]\n")
        with self.assertRaisesRegex(ValueError, "Git"):
            install(self.archive, self.target)
        marker.rename(self.root / "incomplete")
        marker.symlink_to(self.root / "missing")
        with self.assertRaisesRegex(ValueError, "Git"):
            install(self.archive, self.target)
        self.assertFalse(self.target.exists())

    def test_empty_marker_does_not_hide_tracked_outer_repository(self):
        self.target = self.root / "nested" / NAME
        self.legacy()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "--", "nested"], cwd=self.root, check=True)
        (self.target.parent / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "Git"):
            install(self.archive, self.target, apply=True, expect=snapshot(self.target)["digest"])

    def test_git_tracked_copy_in_another_repository_is_protected(self):
        self.legacy()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "--", NAME], cwd=self.root, check=True)
        with self.assertRaisesRegex(ValueError, "Git"):
            install(self.archive, self.target, apply=True, expect=snapshot(self.target)["digest"])

    def test_failed_activation_restores_old_directory(self):
        old = self.legacy()
        rename = Path.rename

        def fail_activation(path, dest):
            if path.name == "next":
                raise OSError("simulated failure")
            return rename(path, dest)

        with patch.object(Path, "rename", fail_activation), self.assertRaises(OSError):
            install(self.archive, self.target, apply=True, expect=snapshot(self.target)["digest"])
        self.assertEqual(old, directory(self.target))

    def test_reject_invalid_archive_entries_or_contents_before_install(self):
        files = read_archive(self.archive)
        for mode in ("content", "duplicate", "traversal", "symlink", "missing", "duplicate_key"):
            with self.subTest(mode=mode):
                path = self.root / "bad.zip"
                with ZipFile(path, "w") as archive:
                    for key, content in files.items():
                        info = ZipInfo(f"{NAME}/{key}")
                        if key == MANIFEST and mode == "duplicate_key":
                            content = b'{"schema":1,' + content[1:]
                        if key == "SKILL.md":
                            if mode == "missing":
                                continue
                            if mode == "symlink":
                                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                            if mode == "content":
                                content = b"tampered"
                        archive.writestr(info, content)
                    if mode == "traversal":
                        archive.writestr(f"{NAME}/../state.json", b"unsafe")
                    if mode == "duplicate":
                        with warnings.catch_warnings():
                            warnings.simplefilter("ignore", UserWarning)
                            archive.writestr(f"{NAME}/SKILL.md", files["SKILL.md"])
                with self.assertRaises(ValueError):
                    install(path, self.target, apply=True)
                self.assertFalse(self.target.exists())
                self.assertFalse((self.root / "state.json").exists())
