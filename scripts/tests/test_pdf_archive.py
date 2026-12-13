"""Exercise the shared PDF library using temporary projects and real synthetic PDFs."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.utils import ImageReader
from PIL import Image


SCRIPTS = Path(__file__).resolve().parents[1]


class PdfArchiveWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "共享卷" / "文献"
        self.env = dict(os.environ, UNDERMIND_PDF_ROOT=str(self.library), PYTHONDONTWRITEBYTECODE="1")

    def ledger_file(self, name, title, workspace="first", source="search:/节律与感知"):
        path = self.root / name / "state.json"
        path.parent.mkdir()
        record = dict(title=title, screening="include", evidence="abstract", upload="none",
                      upload_rights="unknown", remote_pdf=False, doi="10.5555/example.20")
        path.write_text(json.dumps(dict(schema_version=1, workspace_id=workspace, source=source,
                                        papers={"Li20": record})), encoding="utf-8")
        return path

    def cli(self, script, state, *args):
        result = subprocess.run([sys.executable, SCRIPTS / script, state, *args], env=self.env,
                                cwd=self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_late_binding_keeps_original_project_and_archive(self):
        question = "多来源测试"
        where = ["--workspace", "00000000-0000-4000-8000-000000000001", "--source", "keys:demo"]
        first = json.loads(self.cli("review.py", "init", "--question", question))
        project = Path(first["project"])
        plan = (project / "review.json").read_bytes()
        state = project / "state.json"
        page = self.root / "page.json"
        page.write_text(json.dumps([dict(cite_key="A", title="Demo", remote_pdf=False)]))
        self.cli("ledger.py", state, "sync", "--input", page, *where)
        self.assertEqual(Path(self.cli("ledger.py", state, "pdf-dir")), project.parent)
        pdf = self.root / "file.pdf"
        doc = Canvas(str(pdf))
        doc.drawString(36, 700, "Synthetic")
        doc.save()
        record = json.loads(self.cli("ledger.py", state, "version-add", "A", "--file", pdf, "--label", "v1"))
        self.assertEqual(Path(record["local_path"]).parent, project.parent)
        before = state.read_bytes()
        resumed = json.loads(self.cli("review.py", "init", "--question", question, *where))
        self.assertEqual(resumed["project"], str(project))
        self.assertEqual((project / "review.json").read_bytes(), plan)
        self.assertEqual(state.read_bytes(), before)
        self.assertEqual(list(self.library.rglob("review.json")), [project / "review.json"])
        other = json.loads(self.cli("review.py", "init", "--question", "另一个问题", *where))
        self.assertNotEqual(first["project"], other["project"])
        self.assertEqual(Path(self.cli("ledger.py", state, "pdf-dir")), project.parent)
        self.assertEqual((project / "review.json").read_bytes(), plan)

    def test_bind_before_sync_and_ignore_delivery_copies(self):
        import shutil
        where = ["--workspace", "00000000-0000-4000-8000-000000000001", "--source", "keys:demo"]
        first = json.loads(self.cli("review.py", "init", "--question", "early"))
        plan = Path(first["plan"])
        project_id = json.loads(plan.read_text())["id"]
        bound = json.loads(self.cli("review.py", "init", "--question", "early", *where))
        self.assertEqual(bound["project"], first["project"])
        self.assertEqual(json.loads(plan.read_text())["id"], project_id)
        bundle = self.library / "delivery"
        (bundle / "Papers").mkdir(parents=True)
        (bundle / "Research").mkdir()
        shutil.copyfile(plan, bundle / "Research/review.json")
        (bundle / "Research/manuscript.md").write_text("copy")
        again = json.loads(self.cli("review.py", "init", "--question", "early", *where))
        self.assertEqual(again["project"], first["project"])

    def test_ambiguous_resume_and_wrong_workspace_never_overwrite(self):
        where = ["--workspace", "00000000-0000-4000-8000-000000000001", "--source", "keys:demo"]
        a = self.library / "a" / "Research"
        b = self.library / "b" / "Research"
        for path in [a, b]:
            self.cli("review.py", "init", path, "--question", "same", *where)
        page = self.root / "page.json"
        page.write_text("[]")
        for command in (["ledger.py", a / "state.json", "sync", "--input", page, *where[:-1], "keys:other"],
                        ["review.py", "init", "--question", "same", *where]):
            result = subprocess.run([sys.executable, SCRIPTS / command[0], *command[1:]],
                                    capture_output=True, text=True, env=self.env)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((a / "state.json").exists())
        self.assertEqual(len(list(self.library.rglob("review.json"))), 2)

    def test_both_imports_reject_incomplete_pdf_and_accept_image_only_pages(self):
        state = self.ledger_file("review", "示例扫描论文")
        original = state.read_bytes()
        file = self.root / "download.pdf"
        direct = ("ledger.py", state, "version-add", "Li20", "--file", file, "--label", "扫描件")
        chrome = ("match_downloads.py", state, "--file", file, "--key", "Li20", "--apply")
        for payload in (b"%PDF-1.7", b"%PDF-1.7\n%%EOF\n"):
            file.write_bytes(payload)
            for script, *args in (direct, chrome):
                with self.subTest(script=script, payload=payload):
                    run = subprocess.run([sys.executable, SCRIPTS / script, *args], env=self.env,
                                         cwd=self.root, capture_output=True)
                    self.assertNotEqual(run.returncode, 0)
                    self.assertEqual(state.read_bytes(), original)
                    self.assertFalse(self.library.exists())

        pdf = Canvas(str(file))
        pdf.drawImage(ImageReader(Image.new("RGB", (40, 60), "white")), 0, 0)
        pdf.save()
        result = json.loads(self.cli(*direct))
        self.assertEqual(Path(result["local_path"]).read_bytes(), file.read_bytes())
        self.assertEqual(json.loads(self.cli(*chrome))["files"][0]["status"], "already_archived")

    def test_status_detects_an_old_interrupted_download(self):
        state = self.ledger_file("review", "示例论文")
        damaged = state.parent / "old.pdf"
        damaged.write_bytes(b"%PDF-1.7")
        saved = json.loads(state.read_text())
        saved["papers"]["Li20"]["local_pdf"] = damaged.name
        state.write_text(json.dumps(saved))
        original = state.read_bytes()
        summary = json.loads(self.cli("ledger.py", state, "status"))["included"]
        self.assertEqual(summary["local_pdf"]["unavailable"], 1)
        self.assertIn("Li20", summary["gaps"]["local_pdf_absent"])
        self.assertEqual(state.read_bytes(), original)
        self.assertTrue(damaged.is_file())

    def test_same_file_via_chrome_and_direct_download_then_new_edition(self):
        title = "参与者对模拟节律的重复测量"
        state = self.ledger_file("review", title)
        target_dir = Path(self.cli("ledger.py", state, "pdf-dir"))
        self.assertEqual(target_dir.parent, self.library)
        self.assertIn("节律与感知", target_dir.name)
        paths = []
        for edition in ("accepted", "published"):
            path = self.root / f"{edition}.pdf"
            pdf = Canvas(str(path))
            pdf.setTitle(title)
            pdf.drawString(40, 740, "Synthetic measurement study")
            pdf.drawString(40, 710, "DOI: 10.5555/example.20")
            pdf.drawString(40, 680, edition)
            pdf.save()
            paths.append(path)
        originals = [p.read_bytes() for p in paths]

        self.cli("ledger.py", state, "version-add", "Li20", "--file", paths[0], "--label", "接受稿")
        manual = self.root / "0000001.pdf"
        shutil.copyfile(paths[0], manual)
        first = json.loads(self.cli("match_downloads.py", state, "--file", manual, "--apply"))["files"][0]
        self.assertEqual(first["status"], "already_archived")
        newer = json.loads(self.cli("match_downloads.py", state, "--file", paths[1], "--apply"))["files"][0]
        self.assertEqual(newer["status"], "imported")
        self.cli("ledger.py", state, "version-add", "Li20", "--file", paths[1], "--label", "出版稿")

        versions = json.loads(self.cli("ledger.py", state, "versions", "Li20"))["versions"]
        archived = [Path(v["local_path"]) for v in versions.values()]
        self.assertEqual(len(archived), 2)
        self.assertEqual(set(archived), set(target_dir.glob("*.pdf")))
        self.assertEqual({f.read_bytes() for f in archived}, set(originals))
        for f in archived:
            self.assertTrue(f.is_absolute())
            self.assertIn(title, f.name)
            self.assertIn("Li20", f.name)
        self.assertEqual([p.read_bytes() for p in paths], originals)
        self.assertEqual(manual.read_bytes(), originals[0])

    def test_pdf_dir_defaults_to_bigdata_literature_in_users_home(self):
        state = self.ledger_file("review", "示例论文")
        fake_home = self.root / "模拟用户目录"
        env = self.env.copy()
        del env["UNDERMIND_PDF_ROOT"]
        code = """
from pathlib import Path
import sys
from unittest.mock import patch
home, scripts, ledger = sys.argv[1:]
sys.path.insert(0, scripts)
with patch.object(Path, "home", return_value=Path(home)):
    import ledger as cli
    sys.argv = ["ledger.py", ledger, "pdf-dir"]
    cli.main()
"""
        result = subprocess.run([sys.executable, "-c", code, fake_home, SCRIPTS, state],
                                env=env, cwd=self.root, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(Path(result.stdout.strip()).parent, fake_home / "bigdata" / "文献")

    def test_topic_identity_and_long_unicode_title(self):
        title = "实测样本与对照的比较" * 160 + "/../附录"
        first = self.ledger_file("one", title)
        same = self.ledger_file("two", title)
        other = self.ledger_file("three", title, workspace="another")
        folder = Path(self.cli("ledger.py", first, "pdf-dir"))
        file = self.root / "long-title.pdf"
        pdf = Canvas(str(file))
        pdf.drawString(40, 740, "Synthetic file with long title in the ledger")
        pdf.save()
        self.cli("ledger.py", first, "version-add", "Li20", "--file", file, "--label", "正式版")
        self.assertEqual(folder, Path(self.cli("ledger.py", same, "pdf-dir")))
        self.assertNotEqual(folder, Path(self.cli("ledger.py", other, "pdf-dir")))
        versions = json.loads(self.cli("ledger.py", first, "versions", "Li20"))["versions"]
        archived = Path(next(iter(versions.values()))["local_path"])
        self.assertEqual(archived.parent, folder)
        self.assertIn("实测样本", archived.name)
        self.assertLessEqual(len(os.fsencode(archived.name)), os.pathconf(folder, "PC_NAME_MAX"))
        self.assertEqual(archived.read_bytes(), file.read_bytes())


if __name__ == "__main__":
    unittest.main()
