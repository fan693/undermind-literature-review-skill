"""The source and both packages carry the same terms, even for older readers."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from distribution import install, rollback
from releases import (MANIFEST, MARKETPLACE, MARKETPLACE_TEMPLATE, NAME, PLUGIN, PROJECT_DOCS,
                      ROOT, build, encode, hashes, pack, read_archive, verify)
from review import skill_files
from test_distribution import fixture


def project_documents():
    return {original: (ROOT / (packed if (ROOT / MANIFEST).is_file() else original)).read_bytes()
            for original, packed in PROJECT_DOCS.items()}


class ReleaseDocuments(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "source"
        self.repo.mkdir()
        self.git("init", "-q")
        self.docs = project_documents()
        files = fixture()
        files[PLUGIN] = encode(dict(name=NAME, version="2.2.2"))
        files[MARKETPLACE_TEMPLATE] = files.pop(MARKETPLACE)
        files["README.md"] = "\n".join(f"[read]({name})" for name in self.docs).encode()
        for name, data in {**files, **self.docs}.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self.commit()

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                        "-c", "commit.gpgsign=false", *args], cwd=self.repo, check=True, capture_output=True)

    def commit(self):
        self.git("add", "--all", "--", ".")
        self.git("commit", "-m", "synthetic source")

    def packages(self):
        out = self.root / "release"
        result = build(out, self.repo)
        return {name.split("-")[-1][:-4]: out / name for name in result["sha256"]}

    def test_both_archives_preserve_exact_documents_and_plugin_links(self):
        self.assertIn(b"Copyright (c) 2026 fan693", self.docs["LICENSE"])
        self.assertIn(b"MIT License", self.docs["LICENSE"])
        self.assertIn(b"Permission is hereby granted", self.docs["LICENSE"])
        self.assertEqual(json.loads((ROOT / "package.json").read_bytes())["license"], "MIT")
        packages = self.packages()
        self.assertEqual(set(packages), {"skill", "plugin"})
        for kind, archive in packages.items():
            files = read_archive(archive)
            for original, dest in PROJECT_DOCS.items():
                self.assertEqual(files[dest], self.docs[original])
                self.assertNotIn(original, files)
                if kind == "plugin":
                    self.assertIn(f"]({dest})".encode(), files["README.md"])
            parent = self.root / kind
            parent.mkdir()
            target = parent / NAME
            install(archive, target, apply=True)
            self.assertEqual(skill_files(self.repo), skill_files(target))

    def test_source_without_license_cannot_build(self):
        (self.repo / "LICENSE").unlink()
        self.commit()
        with self.assertRaisesRegex(ValueError, "LICENSE"):
            self.packages()
        self.assertFalse((self.root / "release").exists())

    def test_reserved_reference_cannot_shadow_source_license(self):
        (self.repo / PROJECT_DOCS["LICENSE"]).write_text("duplicate")
        self.commit()
        with self.assertRaisesRegex(ValueError, "保留"):
            self.packages()

    def test_missing_or_blank_terms_fail_even_with_matching_manifest(self):
        for kind, archive in self.packages().items():
            original = read_archive(archive)
            for key in PROJECT_DOCS.values():
                for value in (None, b"   \n"):
                    with self.subTest(kind=kind, key=key, value=value):
                        files = original.copy()
                        meta = json.loads(files.pop(MANIFEST))
                        if value is None:
                            del files[key]
                        else:
                            files[key] = value
                        files[MANIFEST] = encode({**meta, "files": hashes(files)})
                        with self.assertRaisesRegex(ValueError, "项目说明"):
                            verify(files)

    def test_license_change_breaks_manifest_digest(self):
        files = read_archive(self.packages()["skill"])
        files["references/LICENSE.md"] += b"changed"
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            verify(files)

    def test_legacy_manifests_without_documents_can_upgrade_and_roll_back(self):
        for kind, archive in self.packages().items():
            for version in ("2.2.0", "2.2.1"):
                with self.subTest(kind=kind, version=version):
                    parent = self.root / (kind + version)
                    parent.mkdir()
                    target = parent / NAME
                    old = fixture()
                    old[PLUGIN] = encode(dict(name=NAME, version=version))
                    filename, data = pack(old, kind, "b" * 40)
                    package = parent / filename
                    package.write_bytes(data)
                    initial = install(package, target, apply=True)
                    upgraded = install(archive, target, apply=True, expect=initial["after"]["digest"])
                    self.assertTrue((target / PROJECT_DOCS["LICENSE"]).is_file())
                    restored = rollback(target, Path(upgraded["backup"]), apply=True)
                    self.assertEqual(restored["after"], initial["after"])
                    self.assertFalse((target / PROJECT_DOCS["LICENSE"]).exists())
