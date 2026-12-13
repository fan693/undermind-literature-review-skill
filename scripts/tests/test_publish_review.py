"""Exercise delivery through the shared publisher, including a relocated copy."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from openpyxl import load_workbook
from reportlab.pdfgen.canvas import Canvas

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from pdf_archive import file_digest, read_pdf_info
from publish_review import publish


class Delivery(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "稿件"
        self.source.mkdir()
        self.destination = self.root / "交付"
        self.manuscript = self.root / "clean.md"
        self.manuscript.write_text("# 测量误差\n\n误差为 2 mm{{cite:Li20}}。", encoding="utf-8")
        (self.source / "draft.md").write_text("# 测量误差\n\n{{claim:C1}}。", encoding="utf-8")
        (self.source / "matrix.md").write_text(
            "| 引用键 | 条件 | 主要发现 | 原文位置 |\n|---|---|---|---|\n| Li20 | 室内 | 2 mm | 表 1 |\n",
            encoding="utf-8")
        self.write("references.json", {"Li20": "A. Li, Example, 2020."})
        self.write("review.json", dict(schema_version=2, purpose="chapter", id="study",
                                       selection="purposeful", question="误差如何测量？", scope="测量",
                                       inclusion="室内", exclusion="室外",
                                       questions=[dict(id="Q1", text="误差多大？", queries=["error"])]))
        self.paper = self.root / "作者版.pdf"
        pdf = Canvas(str(self.paper))
        pdf.drawString(30, 700, "Measurements: 2 mm")
        pdf.save()
        meta = dict(title="=1+2", screening="include", evidence="fulltext", upload="none",
                    upload_rights="unknown", remote_pdf=True, source_url="https://example.org/paper",
                    locator="表 1", version="正式版", local_pdf=str(self.paper), reason="室内测量")
        excluded = dict(meta, title="另一篇", screening="exclude", reason="不同样本")
        self.state = dict(schema_version=1, workspace_id="workspace", source="keys:test",
                          papers={"Li20": meta, "X": excluded})
        self.write("state.json", self.state)
        self.write("search_results.json", [
            dict(cite_key="Li20", title="=1+2", rank=1, year=2020, relevance=0.27, remote_pdf=True)])
        self.write("experiments.json", {
            "claims": {"C1": "误差"},
            "groups": {"E1": {"status": "confirmed", "identity": "独立测量"}},
            "comparisons": [dict(claim_id="C1", group_id="E1", sample="10 次", conditions="室内",
                                 metric="误差", baseline="无对照", result="2 mm",
                                 sources=[dict(cite_key="Li20", version_id="legacy",
                                               experiment_ref="室内测量", locator="表 1")])]})

    def write(self, name, data):
        (self.source / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def review(self, *args):
        result = subprocess.run([sys.executable, SCRIPTS / "review.py", *args], cwd=self.root,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_formal_publication_keeps_markdown_and_word_in_sync(self):
        plan = json.loads((self.source / "review.json").read_text(encoding="utf-8"))
        self.state["papers"]["Li20"].update(title="Example", year=2020, authors=["A. Li"])
        self.write("state.json", self.state)
        plan.update(purpose="review", formal_review=dict(template="standard", min_references=1))
        self.write("review.json", plan)
        source = dict(cite_key="Li20", version_id="legacy", basis="fulltext", role="support",
                      locator="表 1", page=1, excerpt="Measurements: 2 mm", values=["2 mm"])
        self.write("synthesis.json", {"claims": [dict(id="C1", question_id="Q1", text="误差为 2 mm",
                                                     limits="室内", sources=[source])]})
        draft = """# 测量误差

**摘要**　条件不同，误差的解释也不同。

**关键词**　测量

**Measurement Error**

**Abstract** Measurement conditions affect interpretation.

**Keywords** Measurement

## 1 问题的提出

测量条件如何影响结果？

## 2 文献来源与分析方法

选择室内测量研究。

## 3 测量条件

{{claim:C1}}。

## 4 研究评述与展望

室外结果尚待核查。

## 5 结语

现有观察限于室内。
"""
        path = self.source / "draft.md"
        path.write_text(draft.replace("**摘要**　条件不同，误差的解释也不同。", "**摘要**")
                        .replace("现有观察限于室内。", ""), encoding="utf-8")
        self.assertEqual(self.review("check", self.source)["formal_review"]["blockers"], ["中文摘要", "结论"])
        path.write_text(draft, encoding="utf-8")
        report = self.review("check", self.source)
        self.assertEqual(report["formal_review"]["blockers"], [])
        self.write("review-audit.json", dict(reviewer="test", decision="pass", checked_claims=["C1"],
                                             digest=report["digest"], unresolved=[],
                                             assessment=dict(synthesis="ok", evidence="ok", gap="ok",
                                                             methods="室内选文", presentation="双语核验")))
        result = self.review("publish", self.source, self.destination)
        text = Path(result["markdown"]).read_text(encoding="utf-8")
        self.assertIn("误差为 2 mm[1]。", text)
        self.assertIn("## 参考文献\n\n[1] A. Li, Example, 2020.", text)
        self.assertNotIn("Li20", text)
        self.assertNotIn("{{", text)
        with ZipFile(result["word"]) as docx:
            self.assertIn(b"ReviewReference", docx.read("word/document.xml"))
        self.assertEqual(self.review("check", self.destination / "Research")["digest"], report["digest"])
        shared = self.review("publish", self.source, self.root / "share", "--share")
        self.assertIsNone(shared["markdown"])
        with ZipFile(shared["zip"]) as bundle:
            self.assertEqual(bundle.namelist(), ["share/01_文献综述.docx"])

    def test_share_exports_only_finished_documents_and_keeps_local_archive(self):
        self.state["papers"]["Li20"].update(upload_rights="local_only", note="PRIVATE NOTE")
        self.write("state.json", self.state)
        source = dict(cite_key="Li20", version_id="legacy", basis="fulltext", role="support",
                      locator="表 1", page=1, excerpt="Measurements: 2 mm", values=["2 mm"])
        self.write("synthesis.json", {"claims": [dict(id="C1", question_id="Q1", text="误差为 2 mm",
                                                     limits="室内", sources=[source])]})
        report = self.review("check", self.source)
        self.write("review-audit.json", dict(reviewer="test", decision="pass", checked_claims=["C1"],
                                             digest=report["digest"], unresolved=[],
                                             assessment=dict(synthesis="ok", evidence="ok", gap="ok")))
        before = (self.source / "state.json").read_bytes()
        local = self.review("publish", self.source, self.destination)
        self.assertEqual(local["papers"], 1)
        self.assertTrue(any("local_only" in message for message in local["warnings"]))
        shared = self.review("publish", self.source, self.root / "share", "--share")
        self.assertIsNone(shared["workbook"])
        self.assertEqual(shared["papers"], 0)
        with ZipFile(shared["zip"]) as bundle:
            self.assertEqual(bundle.namelist(), ["share/01_文献综述.docx"])
        self.assertEqual(list((self.root / "share").iterdir()), [Path(shared["word"])])
        self.assertEqual(before, (self.source / "state.json").read_bytes())
        self.assertEqual(self.review("check", self.destination / "Research")["audit"], "pass")

    def test_relocatable_archive_with_screening_and_experiment_records(self):
        self.write(".private.json", {"omit": True})
        self.write("state.json.lock", {})
        source = dict(cite_key="Li20", version_id="legacy", basis="fulltext", role="support",
                      locator="表 1", page=1, excerpt="Measurements: 2 mm", values=["2 mm"])
        self.write("synthesis.json", {"claims": [dict(id="C1", question_id="Q1", text="误差为 2 mm",
                                                     limits="室内", sources=[source])]})
        checked = self.review("check", self.source)
        self.write("review-audit.json", dict(reviewer="test reviewer", decision="pass",
                                             digest=checked["digest"], checked_claims=["C1"],
                                             assessment=dict(synthesis="单位一致", evidence="已核表 1",
                                                             gap="限于室内"), unresolved=[]))
        original = (self.source / "state.json").read_bytes()
        result = self.review("publish", self.source, self.destination)
        self.assertEqual(result["papers"], 1)
        self.assertIsNone(result["pdf"])
        self.assertEqual(result["warnings"], [])
        self.assertEqual((self.source / "state.json").read_bytes(), original)
        expected = file_digest(self.paper)
        self.paper.unlink()
        with ZipFile(result["zip"]) as package:
            self.assertIsNone(package.testzip())
            self.assertFalse(any("/." in name or ".lock" in name for name in package.namelist()))
            package.extractall(self.root / "解压")
        copy = self.root / "解压" / self.destination.name
        project = copy / "Research"
        self.assertEqual(self.review("check", project)["audit"], "pass")
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        local = state["papers"]["Li20"]["local_pdf"]
        self.assertTrue(local.startswith("../Papers/"))
        self.assertEqual(file_digest(project / local), expected)
        self.assertFalse(state["papers"]["X"]["local_pdf"])
        self.assertNotIn("另一篇", (copy / "Papers" / "论文索引.md").read_text(encoding="utf-8"))
        for name in ("draft.md", "review-audit.json", "synthesis.json"):
            self.assertEqual((project / name).read_bytes(), (self.source / name).read_bytes())
        self.assertEqual((project / "manuscript.md").read_bytes(), self.manuscript.read_bytes())
        subprocess.run([sys.executable, SCRIPTS / "export_word.py", "manuscript.md", "references.json",
                        "matrix.md", "--strict-text", "--check-docx", next(copy.glob("*.docx"))],
                       cwd=project, check=True, capture_output=True)
        book = load_workbook(next(copy.glob("*.xlsx")))
        self.assertEqual(book["核心文献证据"]["E2"].hyperlink.target, "https://example.org/paper")
        self.assertEqual(book["实验对照"]["J2"].value, "2 mm")
        screen = book["原始排名与筛选"]
        self.assertEqual(screen["C2"].data_type, "s")
        self.assertEqual(screen["C2"].value, "=1+2")
        self.assertEqual(screen["E2"].value, 0.27)
        self.assertEqual(screen["G3"].value, "排除")
        book.close()
        with self.assertRaises(FileExistsError):
            publish(self.source, self.destination, self.manuscript)
        shutil.rmtree(self.destination)
        with self.assertRaises(FileExistsError):
            publish(self.source, self.destination, self.manuscript)

    def test_local_reference_link_is_rejected_for_sharing(self):
        from publish_review import check_share_links

        self.write("references.json", {"Li20": "A. Li, [Example](../Papers/file.pdf), 2020."})
        result = publish(self.source, self.destination, self.manuscript)
        with self.assertRaisesRegex(ValueError, "本地路径"):
            check_share_links(Path(result["word"]))

    def test_office_probe_falls_back_and_reports_unusable_tools(self):
        from unittest.mock import patch
        from pdf_archive import office_command

        failed = subprocess.CompletedProcess([], 1, stderr=b"missing library")
        success = subprocess.CompletedProcess([], 0, stdout=b"LibreOffice")
        with patch("pdf_archive.shutil.which", side_effect=lambda tool: "/example/" + tool), \
                patch("pdf_archive.subprocess.run", side_effect=[failed, success, failed, failed]):
            self.assertEqual(office_command(), "/example/libreoffice")
            with self.assertRaisesRegex(ValueError, "missing library"):
                office_command()

    def test_invalid_source_leaves_no_partial_package(self):
        self.manuscript.write_text("{{cite:Unknown}}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unknown"):
            publish(self.source, self.destination, self.manuscript)
        self.assertFalse(self.destination.exists())
        self.assertFalse(self.destination.with_suffix(".zip").exists())
        self.assertFalse(list(self.root.glob(".publish-*")))

    def test_secondary_edition_and_missing_comparisons(self):
        paper = self.state["papers"]["Li20"]
        paper["cited_version"] = "online"
        paper["versions"] = {
            "online": dict(label="期刊", format="html", local_path="", source_url=paper["source_url"]),
            "other": dict(label="作者稿", format="pdf", local_path=str(self.paper),
                          sha256=file_digest(self.paper))}
        paper["local_pdf"] = ""
        self.write("state.json", self.state)
        (self.source / "experiments.json").unlink()
        result = publish(self.source, self.destination, self.manuscript)
        self.assertTrue(any("未登记" in text for text in result["warnings"]))
        record = json.loads((self.destination / "Research/state.json").read_text())["papers"]["Li20"]
        self.assertFalse(record["local_pdf"])
        self.assertTrue(record["versions"]["other"]["local_path"].startswith("../Papers/"))
        paper["versions"]["other"]["sha256"] = "0" * 64
        self.write("state.json", self.state)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            publish(self.source, self.root / "另一份", self.manuscript)

    @unittest.skipUnless(shutil.which("soffice") or shutil.which("libreoffice"), "需要 LibreOffice")
    def test_optional_pdf_has_pages_and_no_lock_files(self):
        result = publish(self.source, self.destination, self.manuscript, pdf=True)
        read_pdf_info(Path(result["pdf"]))
        with ZipFile(result["zip"]) as archive:
            self.assertFalse(any("/." in name for name in archive.namelist()))
            self.assertEqual(sum(name.endswith(".pdf") for name in archive.namelist()), 2)


if __name__ == "__main__":
    unittest.main()
