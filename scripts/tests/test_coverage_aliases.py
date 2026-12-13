"""Stable work counts across initial sync, supplementary searches and legacy ledgers."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]


class PaperCounts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state.json"
        self.workspace = "00000000-0000-4000-8000-000000000001"
        self.source = "keys:example"
        self.paper = dict(title="A controlled comparison of range sensors", remote_pdf=False,
                          doi="10.5555/range", authors=["W. Lee"])
        self.rows = [dict(self.paper, cite_key="Wu23"), dict(self.paper, cite_key="Wu23b",
                     doi="http://dx.doi.org/10.5555/RANGE", remote_pdf=True)]
        self.sync(self.rows)

    def cli(self, script, *args):
        output = subprocess.run([sys.executable, SCRIPTS / script, self.state, *args],
                                cwd=self.root, text=True, check=True, capture_output=True).stdout
        return json.loads(output) if output.strip() else None

    def sync(self, rows):
        page = self.root / "page.json"
        page.write_text(json.dumps(rows))
        self.cli("ledger.py", "sync", "--workspace", self.workspace, "--source", self.source, "--input", page)

    def update(self, key, decision, evidence):
        self.cli("ledger.py", "update", key, "--set", "screening=" + decision, "evidence=" + evidence)

    def test_existing_ledgers_count_an_included_paper_once_and_keep_both_records(self):
        self.update("Wu23", "include", "abstract")
        self.update("Wu23b", "include", "fulltext")
        original = self.state.read_bytes()
        status = self.cli("ledger.py", "status")
        self.assertEqual(status["total"], 2)
        self.assertEqual(status["paper_identity"]["aliases"], {"Wu23": ["Wu23", "Wu23b"]})
        included = status["included"]
        self.assertEqual((included["total"], included["record_count"]), (1, 2))
        self.assertEqual(included["fulltext_coverage"], {"numerator": 1, "denominator": 1, "percent": 100.0})
        self.assertEqual(included["gaps"]["fulltext_unread"], [])
        self.assertEqual(included["remote_pdf"], {"available": 1, "missing": 0, "unknown": 0})
        self.assertEqual(self.state.read_bytes(), original)

        self.cli("search_audit.py", "scope", "fixed-list")
        status = self.cli("search_audit.py", "status")
        self.assertEqual(set(status["fixed_keys"]), {"Wu23", "Wu23b"})
        self.assertEqual((status["counts"]["original"], status["counts"]["unique_candidates"]), (1, 1))
        self.update("Wu23b", "exclude", "fulltext")
        report = self.cli("ledger.py", "status")
        self.assertEqual(report["included"]["fulltext_coverage"]["numerator"], 0)
        self.assertEqual(report["paper_identity"]["needs_review"][0]["issue"], "conflicting_screening")
        self.update("Wu23b", "candidate", "fulltext")
        report = self.cli("ledger.py", "status")
        self.assertEqual(report["included"]["fulltext_coverage"]["numerator"], 0)
        self.assertEqual(report["paper_identity"]["needs_review"], [])

    def test_aliases_remain_traceable_in_version_and_experiment_reports(self):
        keys = [row["cite_key"] for row in self.rows]
        for key in keys:
            self.cli("ledger.py", "update", key, "--set", "screening=include", "evidence=fulltext",
                     "version=accepted", "locator=table 1")
        versions = subprocess.check_output([sys.executable, SCRIPTS / "version_report.py", self.state],
                                           cwd=self.root, text=True)
        self.assertIn("纳入 1 篇，已登记综述引用版本 1 篇", versions)
        source = dict(version_id="legacy", experiment_ref="test run", locator="table 1")
        trial = dict(claim_id="C", group_id="E", sample="2", conditions="room temperature", metric="mean",
                     baseline="no calibration", result="2 seconds", sources=[dict(source, cite_key=k) for k in keys])
        experiments = self.root / "comparisons.json"
        experiments.write_text(json.dumps(dict(claims={"C": "delay"}, groups={
            "E": dict(status="confirmed", identity="same sample")}, comparisons=[trial])))
        report = self.cli("experiment_evidence.py", experiments, "--format", "json")
        self.assertEqual(report["counts"], dict(papers=1, confirmed_groups=1, unresolved_groups=0))
        self.assertEqual(report["by_claim"]["C"]["counts"]["papers"], 1)
        self.assertEqual(report["by_claim"]["C"]["papers"], keys)
        self.assertEqual([s["cite_key"] for s in report["comparisons"][0]["sources"]], keys)

    def test_first_round_and_additional_hits_share_identity_rules(self):
        self.update("Wu23", "include", "fulltext")
        self.cli("search_audit.py", "scope", "new-topic")
        event = self.root / "event.json"
        event.write_text(json.dumps(dict(id="synonym1", method="synonym", date="2026-11-30",
                                        query="sensors", hits=[dict(self.paper, cite_key="Other")])))
        self.cli("search_audit.py", "record", event)
        report = self.cli("search_audit.py", "status")
        self.assertEqual(report["counts"]["supplementary"], 0)
        self.assertEqual(report["events"]["synonym1"]["hits"][0]["matched_key"], "Wu23")
        self.assertEqual(report["counts"]["needs_review"], 0)
        self.sync([dict(self.rows[1], authors=["K. Bell"])])
        self.assertEqual(self.cli("search_audit.py", "status")["counts"]["needs_review"], 1)
        self.sync([dict(self.rows[1], title="Another paper")])
        ambiguous = self.cli("ledger.py", "status")
        self.assertEqual(ambiguous["paper_identity"]["needs_review"][0]["issue"], "conflicting_bibliography")
        self.assertEqual(self.cli("search_audit.py", "status")["counts"]["unique_candidates"], 2)
        self.cli("ledger.py", "correct-doi", "Wu23b", "--from", self.paper["doi"], "--to", "10.5555/other",
                 "--reason", "出版页与题名和作者相符")
        self.assertEqual(self.cli("search_audit.py", "status")["counts"]["needs_review"], 0)
        saved = json.loads(self.state.read_text())["papers"]["Wu23b"]
        self.assertEqual(saved["doi"], "10.5555/other")
        self.assertEqual(saved["doi_corrections"][0]["from"], self.rows[1]["doi"])
