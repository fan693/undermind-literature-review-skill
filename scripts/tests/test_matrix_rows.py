"""Check the one-row-per-paper matrix alongside repeated experimental comparisons."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


EXPORT = Path(__file__).resolve().parents[1] / "export_word.py"
PAPERS = """| 引文与原始键 | 书目信息 |
| --- | --- |
| [1] [Alpha20](#a) · 甲报告 | 甲 |
| [2] [Beta22](#b) · 乙报告 | 乙 |
"""
COMPARISONS = """| 实验组 | 原始报告与原文位置 |
| --- | --- |
| E1 | Alpha20 表 1、Beta22 表 2 |
| E1 | Alpha20 附录 A |
| E2 | Beta22 表 3 |
"""


class MatrixRows(unittest.TestCase):
    def test_word_export_counts_only_paper_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "draft.md").write_text(
                "# 双报告示例\n\n| 实验 | 原始报告 |\n| --- | --- |\n"
                "| E1 | 同组结果 {{cite:Alpha20,Beta22}} |\n"
                "| E2 | 另一项实验 {{cite:Beta22}} |\n", encoding="utf-8")
            (root / "refs.json").write_text(json.dumps({
                "Alpha20": "A. Example, First report, 2020.",
                "Beta22": "B. Example, Follow-up report, 2022.",
            }), encoding="utf-8")
            matrix = root / "matrix.md"
            combined = PAPERS + "\n" + COMPARISONS
            matrix.write_text(combined, encoding="utf-8")

            def run(flag):
                return subprocess.run(
                    [sys.executable, EXPORT, "draft.md", "refs.json", "matrix.md", flag, "review.docx"],
                    cwd=root, capture_output=True, text=True)

            for flag in ("-o", "--check-docx"):
                result = run(flag)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("2 条书目", result.stdout)
                self.assertIn("3 处引用", result.stdout)

            matrix.write_text(combined + "\n| 引用键 | 结果 |\n| --- | --- |\n| Beta22 | 实验二 |\n",
                              encoding="utf-8")
            result = run("-o")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Beta22 重复出现在表 1 数据行 2、表 3 数据行 1", result.stderr)

            matrix.write_text(combined.replace("| [2] [Beta22](#b) · 乙报告 | 乙 |\n", ""),
                              encoding="utf-8")
            result = run("--check-docx")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("缺少引用键行：Beta22", result.stderr)


if __name__ == "__main__":
    unittest.main()
