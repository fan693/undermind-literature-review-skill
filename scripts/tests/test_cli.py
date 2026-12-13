"""Compare new entry points with previous commands in independent processes."""

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import test_review

SCRIPTS = Path(__file__).resolve().parents[1]


class ReviewCommands(unittest.TestCase):
    def setUp(self):
        flow = test_review.ResearchFlow()
        self.addCleanup(flow.doCleanups)
        flow.setUp()
        flow.pass_audit()
        self.project = flow.project

    def command(self, *args, script="review.py", expected=0, bare=False, blocked=()):
        environment = os.environ.copy()
        if blocked:
            guard = self.project / "guard"
            guard.mkdir(exist_ok=True)
            (guard / "sitecustomize.py").write_text(
                "import sys\n"
                "class Guard:\n"
                "    def find_spec(self, fullname, *args):\n"
                f"        if fullname in {blocked!r}:\n"
                "            raise AssertionError('unexpected import ' + fullname)\n"
                "sys.meta_path.insert(0, Guard())\n")
            environment["PYTHONPATH"] = os.pathsep.join([str(guard), environment.get("PYTHONPATH", "")])
        cmd = [sys.executable, *(["-S"] if bare else []), SCRIPTS / script, *args]
        result = subprocess.run(cmd, cwd=self.project, capture_output=True, text=True, env=environment)
        self.assertEqual(result.returncode, expected, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def test_delegated_commands_preserve_old_arguments_results_and_exit_status(self):
        (self.project / "clean.md").write_text("比例{{cite:A}}")
        for command, script, args in (
            ("ledger", "ledger.py", ["state.json", "status"]),
            ("search", "search_audit.py", ["state.json", "status"]),
            ("versions", "version_report.py", ["state.json"]),
            ("experiments", "experiment_evidence.py", ["state.json", "experiments.json", "--format", "json"]),
            ("ieee", "render_ieee.py", ["clean.md", "references.json"]),
        ):
            with self.subTest(command=command):
                self.assertEqual(self.command(command, *args, bare=True), self.command(*args, script=script))
        self.command("match", "state.json", "--file", "missing.pdf", expected=1)
        word = ["clean.md", "references.json", "matrix.md"]
        self.command("word", *word, "-o", "out.docx")
        self.command(*word, "--check-docx", "out.docx", script="export_word.py")

    def test_status_and_version_without_site_packages(self):
        self.assertEqual(json.loads(self.command("status", ".", bare=True))["audit"], "pass")
        self.assertRegex(self.command("--version", bare=True), r"^\d+\.\d+\.\d+ ")
        self.command("dist", "--help", bare=True)
        result = json.loads(self.command("doctor", "--require", "publish", expected=1, bare=True))
        self.assertTrue({"docx", "openpyxl", "lxml"} <= set(result["missing"]))

    def test_check_without_exporters_or_project_node_modules(self):
        fake = self.project / "node_modules/marked"
        fake.mkdir(parents=True)
        (fake / "package.json").write_text('{"main":"broken.js"}')
        (fake / "broken.js").write_text("throw Error('do not load from a project directory')")
        before = (self.project / "state.json").read_bytes()
        report = self.command("check", ".", blocked=("docx", "openpyxl", "export_word", "publish_review"))
        self.assertEqual(json.loads(report)["audit"], "pass")
        self.assertEqual((self.project / "state.json").read_bytes(), before)

    def test_shared_word_does_not_require_excel(self):
        report = self.command("publish", ".", "shared", "--share", blocked=("openpyxl",))
        self.assertIsNone(json.loads(report)["workbook"])
        self.assertEqual([p.suffix for p in (self.project / "shared").iterdir()], [".docx"])
