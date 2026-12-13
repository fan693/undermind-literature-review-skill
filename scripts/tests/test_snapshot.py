"""Regression checks for ranked imports and transactional screening."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[1]
FIRST = dict(cite_key="Key1", title="Ground cameras", remote_pdf=False, rank=1, year=2024, relevance=1.2)
SECOND = dict(cite_key="Key2", title="Camera settings", remote_pdf=None, rank=2, year=None, relevance=0)
INCLUDE = dict(cite_key="Key1", screening="include", reason="Reports ground camera data")
EXCLUDE = dict(cite_key="Key2", screening="exclude", reason="Aerial footage only")


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state.json"
        self.input = self.state.with_name("input.json")
        self.sync([FIRST, SECOND], "--snapshot")

    def cli(self, *args, ok=True, script="ledger.py"):
        result = subprocess.run([sys.executable, "-B", SCRIPTS / script, self.state, *args],
                                capture_output=True, text=True)
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout) if result.stdout else None
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)

    def sync(self, rows, *options, ok=True):
        self.input.write_text(json.dumps(rows))
        self.cli("sync", "--input", self.input, "--workspace", "00000000-0000-4000-8000-000000000001",
                 "--source", "search:/ground", *options, ok=ok)

    def screen(self, rows, *options, ok=True):
        self.input.write_text(json.dumps(rows))
        return self.cli("screen", self.input, *options, ok=ok)

    def test_single_update_uses_the_same_history_and_rolls_back(self):
        self.screen([INCLUDE])
        initial = self.state.read_bytes()
        for args in (["screening=exclude", "reason=updated", "note=lost"],
                     ["reason=updated"], ["screening=exclude", "--revise"],
                     ["reason= ", "--revise"]):
            self.cli("update", "Key1", "--set", *args, ok=False)
            self.assertEqual(self.state.read_bytes(), initial)
        args = ["update", "Key1", "--set", "screening=exclude", "reason=updated", "--revise"]
        self.cli(*args)
        after = self.state.read_bytes()
        self.cli(*args)
        self.assertEqual(after, self.state.read_bytes())
        paper = json.loads(after)["papers"]["Key1"]
        self.assertEqual(paper["screening_history"], [{"screening": "include", "reason": INCLUDE["reason"]}])
        self.assertEqual(paper["reason"], "updated")

    def test_legacy_decision_can_be_completed_without_losing_the_original(self):
        self.cli("update", "Key1", "--set", "screening=include")
        self.cli("update", "Key1", "--set", "reason=first reason")
        self.cli("update", "Key1", "--set", "screening=exclude", ok=False)
        paper = json.loads(self.state.read_text())["papers"]["Key1"]
        self.assertEqual((paper["screening"], paper["reason"]), ("include", "first reason"))

    def test_duplicate_json_does_not_overwrite_ledger(self):
        before = self.state.read_bytes()
        self.input.write_text('[{"cite_key":"Key1","screening":"include","reason":"old","reason":"new"}]')
        self.cli("screen", self.input, ok=False)
        self.assertEqual(self.state.read_bytes(), before)

    def test_refresh_and_snapshot_replay_keep_frozen_ranking_and_decision(self):
        self.cli("scope", "new-topic", script="search_audit.py")
        self.screen([INCLUDE])
        self.sync([dict(FIRST, remote_pdf=True, rank=8, relevance=0.8, year=2025)])
        before = self.state.read_bytes()
        self.sync([FIRST, SECOND], "--snapshot")
        self.assertEqual(before, self.state.read_bytes())
        papers = json.loads(before)["papers"]
        self.assertTrue(papers["Key1"]["remote_pdf"])
        self.assertEqual(papers["Key1"]["screening"], "include")
        for field in ("rank", "year", "relevance"):
            self.assertEqual(papers["Key1"][field], FIRST[field])
        self.assertEqual(papers["Key2"]["relevance"], 0)

    def test_snapshot_validation_rolls_back_entire_page(self):
        before = self.state.read_bytes()
        for invalid in (dict(year=True), dict(year=0), dict(year="2024"), dict(relevance=False),
                        dict(relevance="1.2"), dict(relevance=float("nan")), dict(relevance=float("inf"))):
            with self.subTest(invalid=invalid):
                self.sync([dict(FIRST, cite_key="New"), dict(SECOND, **invalid)], "--snapshot", ok=False)
                self.assertEqual(self.state.read_bytes(), before)

    def test_screen_conflicts_rollback_and_explicit_revision_is_idempotent(self):
        self.assertEqual(self.screen([INCLUDE]), {"changed": 1, "unchanged": 0})
        before = self.state.read_bytes()
        revised = dict(INCLUDE, screening="candidate", reason="Check platform in full text")
        for invalid in (EXCLUDE, dict(INCLUDE, cite_key="Missing"), dict(INCLUDE, reason="  "),
                        dict(INCLUDE, screening="maybe"), dict(INCLUDE, upload="verified"),
                        dict(INCLUDE, reason="Different reason"), revised):
            with self.subTest(invalid=invalid):
                self.screen([EXCLUDE, invalid], ok=False)
                self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.screen([revised, EXCLUDE], "--revise"), {"changed": 2, "unchanged": 0})
        committed = self.state.read_bytes()
        self.assertEqual(self.screen([revised, EXCLUDE]), {"changed": 0, "unchanged": 2})
        self.assertEqual(self.state.read_bytes(), committed)
        record = json.loads(committed)["papers"]["Key1"]
        self.assertEqual(record["screening"], "candidate")
        self.assertEqual(record["screening_history"], [{"screening": "include", "reason": INCLUDE["reason"]}])


if __name__ == "__main__":
    unittest.main()
