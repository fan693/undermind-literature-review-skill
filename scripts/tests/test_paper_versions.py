"""Integration tests for version-aware resumes, using synthetic Chrome profiles and PDFs."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from reportlab.pdfgen.canvas import Canvas


SCRIPTS = Path(__file__).resolve().parents[1]
TITLE_A = "Comparing Paper and Electronic Notes in Delayed Recall"
TITLE_B = "Measuring Compass Drift during a Synthetic Walking Trial"
DOI_A = "10.5555/notes.2023.41"
DOI_B = "10.5555/compass.2024.62"


def paper(title, doi, decision="include"):
    return dict(title=title, doi=doi, remote_pdf=False, evidence="abstract",
                screening=decision, upload="none", upload_rights="unknown")


def make_pdf(path, title, doi=None, author="Ada North", references=()):
    doc = Canvas(str(path), pagesize=(612, 792))
    doc.setTitle(title)
    doc.setAuthor(author)
    for i, line in enumerate([title, author, f"DOI: {doi}" if doi else "",
                              "Abstract", "A controlled synthetic comparison."]):
        doc.drawString(40, 740 - 30 * i, line)
    doc.showPage()
    for i, line in enumerate(["Method and results", "Table 1. Three conditions.",
                              "Figure 2. Group comparisons.", "References", *references]):
        doc.drawString(40, 740 - 30 * i, line)
    doc.save()
    return path


class PaperVersionWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "文献"
        self.collection = self.root / "review"
        self.collection.mkdir()
        self.downloads = self.root / "Saved papers"
        self.downloads.mkdir()
        self.chrome = self.root / "browser"
        self.profile = self.chrome / "Profile 2"
        self.profile.mkdir(parents=True)
        (self.chrome / "Local State").write_text(json.dumps({"profile": {"last_used": "Profile 2"}}))
        (self.profile / "Preferences").write_text(json.dumps({
            "download": {"default_directory": str(self.downloads)}}))
        self.state = self.collection / "state.json"
        self.papers = {"Nor23": paper(TITLE_A, DOI_A), "Wes24": paper(TITLE_B, DOI_B)}
        self.save_papers()

    def save_papers(self):
        self.state.write_text(json.dumps({"schema_version": 1, "workspace_id": "test",
                               "source": "search:/synthetic", "papers": self.papers}))

    def cli(self, script, *args, ok=True):
        environment = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                           UNDERMIND_PDF_ROOT=str(self.library),
                           XDG_CONFIG_HOME=str(self.root / "xdg-config"),
                           XDG_DOWNLOAD_DIR=str(self.downloads))
        result = subprocess.run([sys.executable, str(SCRIPTS / script), self.state, *args],
                                cwd=self.root, env=environment, text=True, capture_output=True)
        if not ok:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            return None
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout) if result.stdout.strip() else None

    def ledger(self, *args, **kwargs):
        return self.cli("ledger.py", *args, **kwargs)

    def downloads_cli(self, *args):
        return self.cli("match_downloads.py", *args)

    def test_import_resumes_gaps_and_preserves_old_citation(self):
        original = make_pdf(self.collection / "old.pdf", TITLE_A)
        self.papers["Nor23"].update(local_pdf=original.name, version="Archive reading copy",
                                   locator="Archive section 2", evidence="fulltext")
        self.save_papers()
        baseline = self.state.read_bytes()
        old_view = self.ledger("versions", "Nor23")
        self.assertEqual(self.state.read_bytes(), baseline, "Read-only inspection modified an old ledger")
        old_id = old_view["cited_version"]
        self.assertIn(old_id, old_view["versions"])
        self.ledger("gap-add", "Nor23", "T1", "--kind", "table", "--label", "Table 1",
                    "--missing-in", old_id)
        self.ledger("gap-add", "Nor23", "F2", "--kind", "figure", "--label", "Figure 2")
        incoming = make_pdf(self.downloads / "42511.pdf", TITLE_A, DOI_A)
        digest = hashlib.sha256(incoming.read_bytes()).hexdigest()
        partial = self.downloads / "416.pdf.crdownload"
        shutil.copyfile(incoming, partial)

        baseline = self.state.read_bytes()
        scan = self.downloads_cli("--chrome-root", self.chrome)
        self.assertEqual(self.state.read_bytes(), baseline)
        matched = [r for r in scan["files"] if r.get("key") == "Nor23"]
        self.assertEqual([Path(r["file"]).name for r in matched], [incoming.name])
        self.assertEqual(list(self.collection.rglob("*.pdf")), [original])
        self.assertFalse(self.library.exists(), "A preview created the PDF library")
        applied = self.downloads_cli("--profile", self.profile, "--apply")
        result = next(r for r in applied["files"] if Path(r["file"]).name == incoming.name)
        new_id = result["version_id"]
        self.assertNotEqual(old_id, new_id)
        self.assertIn("T1", json.dumps(result["pending_gaps"]))
        self.assertIn("F2", json.dumps(result["pending_gaps"]))
        self.assertEqual(hashlib.sha256(incoming.read_bytes()).hexdigest(), digest)
        before_switch = self.ledger("versions", "Nor23")
        self.assertEqual(before_switch["cited_version"], old_id)
        self.assertEqual(len(before_switch["versions"]), 2)
        self.assertEqual(before_switch["versions"][old_id]["locator"], "Archive section 2")
        self.assertEqual(before_switch["versions"][new_id]["sha256"], digest)
        archive_path = Path(result["local_path"])
        self.assertTrue(archive_path.is_absolute())
        self.assertEqual(archive_path.parent.parent, self.library)
        self.assertEqual(before_switch["versions"][new_id]["local_path"], str(archive_path))
        self.assertEqual(archive_path.read_bytes(), incoming.read_bytes())

        renamed = self.downloads / "New name.PDF"
        incoming.rename(renamed)
        repeated = self.downloads_cli("--file", renamed, "--apply")["files"][0]
        self.assertEqual((repeated["status"], repeated["local_path"]), ("already_archived", str(archive_path)))
        self.assertEqual(len(self.ledger("versions", "Nor23")["versions"]), 2)
        self.assertEqual(sum(hashlib.sha256(f.read_bytes()).hexdigest() == digest
                             for f in self.library.rglob("*.pdf")), 1)
        self.assertEqual(list(self.collection.rglob("*.pdf")), [original])
        self.ledger("gap-resolve", "Nor23", "T1", "--version", "unknown", "--locator", "p. 2", ok=False)
        self.ledger("gap-resolve", "Nor23", "T1", "--version", new_id, ok=False)
        self.ledger("gap-resolve", "Nor23", "T1", "--version", new_id, "--locator", "p. 2, Table 1")
        self.ledger("version-select", "Nor23", new_id, "--locator", "p. 1, Abstract")
        self.ledger("version-select", "Nor23", old_id, "--locator", "Archive section 2")
        current = self.ledger("versions", "Nor23")
        self.assertEqual(current["cited_version"], old_id)
        gaps = current["figure_table_gaps"]
        self.assertEqual(gaps["T1"]["version_id"], new_id)
        self.assertEqual(gaps["T1"]["missing_in"], [old_id])
        self.assertEqual(gaps["T1"]["locator"], "p. 2, Table 1")
        self.assertNotEqual(gaps["T1"]["status"], gaps["F2"]["status"])
        saved = json.loads(self.state.read_text())["papers"]["Nor23"]
        self.assertEqual(saved["locator"], "Archive section 2")
        self.assertEqual(saved["upload"], "none")
        self.assertFalse(saved["remote_pdf"])

        before_report = self.state.read_bytes()
        report = subprocess.check_output(
            [sys.executable, SCRIPTS / "version_report.py", self.state], text=True,
            cwd=self.root, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        self.assertIn("1 项待核，1 项已有补证位置", report)
        self.assertIn("p. 2, Table 1", report)
        self.assertIn(new_id, report)
        self.assertEqual(self.state.read_bytes(), before_report)

    def test_conflicts_exclusions_and_ambiguous_titles_are_not_imported(self):
        self.papers["Twin23"] = paper(TITLE_A, "10.5555/twin.2023.8")
        excluded_title = "Effects of Short Rest on Synthetic Color Choices"
        self.papers["Out20"] = paper(excluded_title, "10.5555/out.2020.1", decision="exclude")
        self.save_papers()
        ambiguous = make_pdf(self.downloads / "4111.pdf", TITLE_A)
        conflict = make_pdf(self.downloads / "4112.pdf", TITLE_B, DOI_A)
        reference_only = make_pdf(self.downloads / "4113.pdf", "Another Unrelated Investigation",
                                  references=(f"North (2023), {TITLE_A}. DOI: {DOI_A}",))
        excluded = make_pdf(self.downloads / "4114.pdf", excluded_title, self.papers["Out20"]["doi"])
        for source in (ambiguous, conflict, reference_only, excluded):
            with self.subTest(file=source.name):
                self.downloads_cli("--file", source, "--apply")
                self.assertFalse(list(self.collection.rglob("*.pdf")))
                self.assertFalse(list(self.library.rglob("*.pdf")))
        for key in self.papers:
            self.assertFalse(self.ledger("versions", key)["versions"])
        resolved = self.downloads_cli("--file", ambiguous, "--key", "Twin23", "--apply")
        self.assertEqual(resolved["files"][0]["key"], "Twin23")
        self.assertEqual(len(self.ledger("versions", "Twin23")["versions"]), 1)
        self.assertFalse(self.ledger("versions", "Nor23")["versions"])

    def test_legacy_pdf_path_alone_is_inventory_not_a_citation(self):
        incoming = make_pdf(self.collection / "earlier-download.pdf", TITLE_A, DOI_A)
        self.papers["Nor23"].update(local_pdf=incoming.name, version="Publisher edition")
        self.save_papers()
        before = self.state.read_bytes()
        view = self.ledger("versions", "Nor23")
        self.assertEqual(len(view["versions"]), 1)
        self.assertIsNone(view["cited_version"])
        self.assertEqual(before, self.state.read_bytes())

    def test_existing_old_copy_and_simultaneous_imports_are_deduplicated(self):
        old = make_pdf(self.collection / "known.pdf", TITLE_A, DOI_A)
        self.papers["Nor23"].update(local_pdf=old.name, version="Known copy", evidence="fulltext")
        self.save_papers()
        download = shutil.copy2(old, self.downloads / "9001.pdf")
        imported = self.downloads_cli("--file", download, "--apply")["files"][0]
        record = self.ledger("versions", "Nor23")
        self.assertEqual(record["cited_version"], "legacy")
        self.assertEqual(list(record["versions"]), ["legacy"])
        self.assertEqual(record["versions"]["legacy"]["local_path"], imported["local_path"])
        self.assertEqual(download.read_bytes(), old.read_bytes())
        self.assertEqual(Path(imported["local_path"]).read_bytes(), old.read_bytes())
        self.assertEqual(list(self.collection.rglob("*.pdf")), [old])

        one = make_pdf(self.downloads / "9002.pdf", TITLE_B, DOI_B)
        other = shutil.copy2(one, self.downloads / "renamed.pdf")
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda path: self.downloads_cli("--file", path, "--apply"), (one, other)))
        files = [response["files"][0] for response in responses]
        self.assertEqual(sorted(item["status"] for item in files), ["already_archived", "imported"])
        self.assertEqual(files[0]["local_path"], files[1]["local_path"])
        self.assertEqual(len(self.ledger("versions", "Wes24")["versions"]), 1)
        self.assertEqual(len(list(self.library.rglob("*.pdf"))), 2)
        self.assertEqual(list(self.collection.rglob("*.pdf")), [old])

    def test_manual_arrival_does_not_implicitly_upgrade_evidence(self):
        incoming = make_pdf(self.downloads / "100009.pdf", TITLE_B, DOI_B, author="Sage West")
        self.downloads_cli("--file", incoming, "--apply")
        view = self.ledger("versions", "Wes24")
        self.assertEqual(len(view["versions"]), 1)
        self.assertIsNone(view["cited_version"])
        row = json.loads(self.state.read_text())["papers"]["Wes24"]
        self.assertEqual((row["evidence"], row["upload"], row["upload_rights"], row["remote_pdf"]),
                         ("abstract", "none", "unknown", False))
        self.assertEqual(self.ledger("status")["included"]["fulltext_coverage"]["numerator"], 0)


if __name__ == "__main__":
    unittest.main()
