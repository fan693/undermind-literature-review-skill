"""Exercise full-text checks through the public Word exporter."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from docx import Document


EXPORT = Path(__file__).resolve().parents[1] / "export_word.py"
DRAFT = """# 群舞与构图

选取 **11 篇**研究。

3. 检查位置 {{cite:A}}
4. 复核身份

> 交接判断仍待验证。

| 情境 | 结果 |
| --- | --- |
| 运动 | 37.62% {{cite:A}} |
| 静止 | 15.00%<br>待复核 |

最后一段没有引文。
"""


class WordText(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.draft = self.root / "draft.md"
        self.draft.write_text(DRAFT, encoding="utf-8")
        (self.root / "refs.json").write_text('{"A":"Author, *Title*, 2020."}', encoding="utf-8")
        (self.root / "matrix.md").write_text("| 引用键 |\n|---|\n| A |\n", encoding="utf-8")
        self.output = self.root / "review.docx"
        self.export("--profile", "academic", "--strict-text", "-o")

    def export(self, *args, error=None):
        result = subprocess.run(
            [sys.executable, EXPORT, self.draft, "refs.json", "matrix.md", *args, self.output],
            cwd=self.root, capture_output=True, text=True,
        )
        if error:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(error, result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_checks_uncited_paragraphs_and_cell_text(self):
        for original, altered, location in (
            ("群舞与构图", "构图", "正文第 1 个非空段落"),
            ("11 篇", "411 篇", "正文第 2 个非空段落"),
            ("37.62%", "97.62%", "表 1 第 2 行第 2 列"),
            ("15.00%", "50.00%", "表 1 第 3 行第 2 列"),
            ("最后一段没有引文。", "", "正文第 6 个非空段落"),
        ):
            with self.subTest(original=original):
                self.draft.write_text(DRAFT.replace(original, altered), encoding="utf-8")
                self.export("--strict-text", "--check-docx", error=location)
        # Older drafts can still request citation-only verification.
        self.export("--check-docx")

    def test_academic_layout_and_page_breaks(self):
        doc = Document(self.output)
        self.assertEqual(doc.sections[0].header.paragraphs[0].text, "群舞与构图")
        heading = next(p for p in doc.paragraphs if p.text == "参考文献")
        self.assertTrue(heading.paragraph_format.page_break_before)
        doc.paragraphs[1].insert_paragraph_before().add_run().add_break()
        doc.tables[0].cell(2, 1).paragraphs[0].runs[0].bold = True
        doc.save(self.output)
        self.export("--strict-text", "--check-docx")


if __name__ == "__main__":
    unittest.main()
