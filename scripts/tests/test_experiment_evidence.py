"""Synthetic experiment groups and overlapping reports, exercised through the CLI."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "experiment_evidence.py"


def source(key, edition, experiment, locator):
    return dict(cite_key=key, version_id=edition, experiment_ref=experiment, locator=locator)


def comparison(claim, group, sample, metric, result, *sources):
    return dict(claim_id=claim, group_id=group, sample=sample, conditions="双盲，干预一周",
                metric=metric, baseline="随机分配的常规训练组", result=result, sources=list(sources))


class ExperimentEvidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "state.json"
        self.inputs = self.root / "experiments.json"
        legacy = dict(screening="include", evidence="fulltext", version="档案版", locator="第3页")
        editions = {key: dict(label=label, format="html", local_path="", sha256="",
                              source_url=f"https://example.invalid/{key}", locator=locator,
                              upload_rights="unknown", rights_basis="")
                    for key, label, locator in [("main", "正式版", "第5页表2"),
                                                ("appendix", "补充材料", "附表S8")]}
        papers = {"Lin20": legacy,
                  "Xu22": dict(screening="include", evidence="fulltext",
                               versions=editions, cited_version="main"),
                  "He24": legacy.copy(),
                  "Extra": dict(legacy, screening="exclude")}
        self.state.write_text(json.dumps(dict(schema_version=1, workspace_id="synthetic",
                                              source="synthetic", papers=papers)), encoding="utf-8")
        original = source("Lin20", "legacy", "队列A", "第3页图1")
        extension = source("Xu22", "main", "试验I", "第5页表2")
        appendix = source("Xu22", "appendix", "试验I", "附表S8")
        self.evidence = {
            "claims": {"speed": "干预是否改变速度", "error": "干预是否改变误差"},
            "groups": {
                "A": dict(status="confirmed", identity="两篇均报告同一招募批次及相同24名参与者"),
                "B": dict(status="confirmed", identity="试验II单独招募，参与者与试验I不重叠"),
                "U": dict(status="unresolved", identity="同院样本，未报告入组月份，可能与A重叠"),
            },
            "comparisons": [
                comparison("speed", "A", "24人", "平均速度 m/s", "干预组快0.2 m/s", original, extension),
                comparison("speed", "A", "24人", "中位速度 m/s", "中位速度差为零", appendix),
                comparison("speed", "A", "24人", "平均速度 m/s", "补充材料勘误，干预组慢0.2 m/s", appendix),
                comparison("error", "A", "24人", "单周误差率", "干预组误差率高3个百分点", original),
                comparison("speed", "B", "另招18人", "平均速度 m/s", "干预组慢0.1 m/s",
                           source("Xu22", "main", "试验II", "第6页表3")),
                comparison("speed", "U", "12人", "平均速度 m/s", "两组差异未报告",
                           source("He24", "legacy", "随访群组", "第4页结果段")),
            ],
        }

    def check_cli(self, raw=None, args=(), valid=True):
        if raw is None:
            raw = json.dumps(self.evidence, ensure_ascii=False)
        self.inputs.write_text(raw, encoding="utf-8")
        before = {p: p.read_bytes() for p in (self.state, self.inputs)}
        result = subprocess.run([sys.executable, SCRIPT, self.state, self.inputs, *args],
                                cwd=self.root, capture_output=True, text=True)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        if valid:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertTrue(result.stderr.strip())
            self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def test_counts_unique_groups_for_each_claim_and_overall(self):
        report = json.loads(self.check_cli(args=("--format", "json")))
        self.assertEqual(report["counts"], dict(papers=3, confirmed_groups=2, unresolved_groups=1))
        speed, error = (report["by_claim"][key] for key in ("speed", "error"))
        self.assertCountEqual(speed["papers"], ["Lin20", "Xu22", "He24"])
        self.assertCountEqual(speed["confirmed_groups"], ["A", "B"])
        self.assertEqual(speed["unresolved_groups"], ["U"])
        self.assertEqual(error["confirmed_groups"], ["A"])
        self.assertEqual(error["unresolved_groups"], [])
        self.assertEqual(error["papers"], ["Lin20"])
        self.assertEqual(len(report["comparisons"]), len(self.evidence["comparisons"]))

    def test_markdown_preserves_conflicts_and_each_actual_edition_and_locator(self):
        rendered = self.check_cli()
        for name, label in self.evidence["claims"].items():
            self.assertIn(label, rendered, name)
        for row in self.evidence["comparisons"]:
            for field in ("sample", "conditions", "metric", "baseline", "result"):
                self.assertIn(row[field], rendered)
            for item in row["sources"]:
                for value in item.values():
                    self.assertIn(value, rendered)
        for group in self.evidence["groups"].values():
            self.assertIn(group["identity"], rendered)

    def test_missing_comparison_details_and_invalid_references_fail(self):
        row = self.evidence["comparisons"][0]
        for field in ("sample", "conditions", "metric", "baseline", "result"):
            with self.subTest(field=field):
                previous = row.pop(field)
                self.check_cli(valid=False)
                row[field] = previous
        item = row["sources"][0]
        for record, field, value in [(row, "claim_id", "MISSING"), (row, "group_id", "MISSING"),
                                     (item, "cite_key", "MISSING"), (item, "cite_key", "Extra"),
                                     (item, "version_id", "MISSING"), (item, "locator", " "),
                                     (item, "experiment_ref", "")]:
            with self.subTest(field=field, value=value):
                previous = record[field]
                record[field] = value
                self.check_cli(valid=False)
                record[field] = previous

    def test_rejects_duplicate_ids_and_double_allocation_across_editions(self):
        encoded = json.dumps(self.evidence)
        self.check_cli(raw=encoded.replace('"speed":', '"speed": "shadowed", "speed":', 1),
                       valid=False)
        self.evidence["comparisons"][1]["group_id"] = "B"
        self.check_cli(valid=False)

    def test_abstract_and_verified_excerpt_keep_their_evidence_limits(self):
        ledger = json.loads(self.state.read_text(encoding="utf-8"))
        paper = ledger["papers"]["Lin20"]
        paper["local_pdf"] = "download.pdf"
        (self.root / paper["local_pdf"]).write_bytes(b"%PDF-1.4\n% synthetic download\n")
        row = self.evidence["comparisons"][0]
        item = row["sources"][0]
        row["sources"] = [item]
        self.evidence["comparisons"] = [row]
        self.evidence["groups"] = {"A": dict(status="confirmed", identity="明确的单个参与者批次")}
        for level in ("metadata", "none"):
            with self.subTest(level=level):
                paper["evidence"] = level
                self.state.write_text(json.dumps(ledger), encoding="utf-8")
                self.check_cli(valid=False)
                item["basis"] = "excerpt"
                self.assertIn("已核片段", self.check_cli())
                del item["basis"]
        item["locator"] = "作者摘要，结果句"
        paper.update(evidence="abstract", locator=item["locator"])
        self.state.write_text(json.dumps(ledger), encoding="utf-8")
        self.assertIn("据摘要", self.check_cli())
        paper["evidence"] = "fulltext"
        self.state.write_text(json.dumps(ledger), encoding="utf-8")
        item["basis"] = "abstract"
        self.assertIn("据摘要", self.check_cli())


if __name__ == "__main__":
    unittest.main()
