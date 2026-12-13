"""Exercise the links between a project plan, source measurements and editorial review."""

from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from reportlab.pdfgen.canvas import Canvas

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

from ledger import write_state
from review import check, fingerprint, status
from synthesis import compile_draft, contains, validate_sources


class ResearchFlow(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.project = Path(work.name)
        pdf = Canvas(str(self.project / "source.pdf"))
        pdf.drawString(30, 750, "Ground truth: 37.62% +/- 2.83%")
        pdf.save()
        self.state = dict(schema_version=1, workspace_id="W", source="keys:test", papers={
            "A": dict(title="Study", screening="include", evidence="fulltext", reason="符合",
                      local_pdf="source.pdf", version="作者稿", locator="表 2", remote_pdf=False,
                      upload_rights="unknown", upload="none")})
        self.plan = dict(schema_version=2, id="review1", question="如何选择？", scope="舞蹈",
                         purpose="chapter", selection="purposeful", inclusion="同曲", exclusion="非舞蹈",
                         questions=[dict(id="Q1", text="哪个更好？", queries=["dance"])])
        self.source = dict(cite_key="A", version_id="legacy", role="support", basis="fulltext", page=1,
                           locator="表 2", excerpt="37.62% +/- 2.83%", values=["37.62%"])
        self.claim = dict(id="C1", question_id="Q1", text="获选比例为 37.62%", limits="动画",
                          sources=[self.source])
        self.experiments = dict(claims={"C1": "偏好"}, groups={"E": dict(status="confirmed", identity="队列一")},
                                comparisons=[dict(claim_id="C1", group_id="E", sample="20 人", conditions="匿名",
                                                  metric="获选率", baseline="原版", result="37.62%",
                                                  sources=[dict(self.source, experiment_ref="偏好实验")])])
        self.matrix = "| 引用键 | 方法 | 发现 | 原文位置 |\n|---|---|---|---|\n| A | 动画 | 37.62% | 表 2 |"
        (self.project / "matrix.md").write_text(self.matrix, encoding="utf-8")
        (self.project / "draft.md").write_text("# 综述\n\n{{claim:C1}}。", encoding="utf-8")
        self.save("references", {"A": "A. Chen, Study."})
        self.save("state", self.state)
        self.save("review", self.plan)
        self.save("synthesis", {"claims": [self.claim]})
        self.save("experiments", self.experiments)

    def save(self, name, value):
        write_state(self.project / (name + ".json"), value)

    def pass_audit(self):
        self.save("review-audit", dict(digest=fingerprint(self.project), decision="pass", reviewer="test",
                                       checked_claims=["C1"], assessment=dict(synthesis="ok", gap="ok",
                                                                            evidence="ok"), unresolved=[]))

    def test_init_formal_defaults_and_explicit_scope(self):
        def start(name, *args):
            cmd = [sys.executable, SCRIPTS / "review.py", "init", self.project / name, "--question", "问题", *args]
            return subprocess.run(cmd, text=True, capture_output=True)

        for name, args, expected in (
            ("default", [], ("review", "standard", 40)),
            ("fixed", ["--selection", "fixed"], ("review", "standard", 0)),
            ("custom", ["--template", "custom", "--min-references", "12"], ("review", "custom", 12)),
            ("chapter", ["--purpose", "chapter"], ("chapter", None, None)),
            ("rd", ["--purpose", "rd"], ("rd", None, None)),
        ):
            result = start(name, *args)
            self.assertEqual(result.returncode, 0, result.stderr)
            plan = json.loads(Path(json.loads(result.stdout)["plan"]).read_text(encoding="utf-8"))
            spec = plan.get("formal_review", {})
            self.assertEqual((plan["purpose"], spec.get("template"), spec.get("min_references")), expected)
        self.assertNotEqual(start("negative", "--min-references", "-1").returncode, 0)
        self.assertFalse((self.project / "negative").exists())
        self.assertNotEqual(start("mixed", "--purpose", "rd", "--template", "standard").returncode, 0)

    def test_formal_review_counts_only_distinct_cited_identities(self):
        from review_checks import formal_check
        from types import SimpleNamespace
        manuscript = SimpleNamespace(keys=["A", "A2", "B"], body=[])
        identities = {"A": "A", "A2": "A", "B": "B", "unused": "unused"}
        spec = {"template": "custom", "min_references": 3}
        report = formal_check(spec, manuscript, identities)
        self.assertEqual(report["unique_cited"], 2)
        self.assertEqual(len(report["blockers"]), 1)
        spec["min_references"] = 2
        self.assertFalse(formal_check(spec, manuscript, identities)["blockers"])

    def test_formal_review_blocks_shortfall_even_with_signed_audit(self):
        self.plan.update(purpose="review", formal_review={"template": "standard", "min_references": 40})
        self.save("review", self.plan)
        self.pass_audit()
        self.assertEqual(status(self.project)["audit"], "revise")
        self.assertEqual(check(self.project)[0]["audit"], "revise")
        audit = json.loads((self.project / "review-audit.json").read_text(encoding="utf-8"))
        audit["assessment"].update(methods="目的性选文", presentation="已核对文体")
        self.save("review-audit", audit)
        report, _ = check(self.project)
        self.assertEqual(report["audit"], "pass")
        self.assertIn("英文摘要", report["formal_review"]["blockers"])
        self.assertIn("来源与方法", report["formal_review"]["blockers"])
        for flags in ([], ["--share"]):
            result = subprocess.run([sys.executable, SCRIPTS / "review.py", "publish", self.project,
                                     self.project / "交付", *flags], text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("实引 1 篇，至少需要 40 篇", result.stderr)
            self.assertFalse((self.project / "交付").exists())
        self.plan["formal_review"]["min_references"] = True
        self.save("review", self.plan)
        with self.assertRaisesRegex(ValueError, "非负整数"):
            check(self.project)

    def test_formal_review_legacy_review_is_unchanged(self):
        self.plan.update(purpose="review")
        self.save("review", self.plan)
        self.pass_audit()
        before = (self.project / "review.json").read_bytes()
        report, _ = check(self.project)
        self.assertEqual(report["audit"], "pass")
        self.assertNotIn("formal_review", report)
        self.assertEqual(before, (self.project / "review.json").read_bytes())

    def test_v20_audit_remains_valid_without_upgrading_the_input(self):
        # Golden digest generated from this exact fixture with adc59c0 (V2.0.0).
        self.state["papers"]["A"].pop("local_pdf")
        self.source.pop("page")
        self.save("state", self.state)
        self.save("synthesis", {"claims": [self.claim]})
        digest = "7f9125b34fb8e3dfed702fb4559b6617f68f07e5694ad1fb0b2e700ab20ca667"
        self.save("review-audit", dict(digest=digest, decision="pass", reviewer="v2.0 fixture",
                                       checked_claims=["C1"], assessment=dict(synthesis="ok", gap="ok",
                                                                            evidence="ok"), unresolved=[]))
        before = {p: p.read_bytes() for p in self.project.iterdir()}
        self.assertEqual(status(self.project)["audit"], "pass")
        report, _ = check(self.project)
        self.assertEqual((report["digest"], report["audit"]), (digest, "pass"))
        self.assertEqual(before, {p: p.read_bytes() for p in self.project.iterdir()})

    def test_legacy_status_does_not_require_or_invent_upload_details(self):
        for name in ("remote_pdf", "upload", "upload_rights"):
            self.state["papers"]["A"].pop(name)
        self.save("state", self.state)
        before = (self.project / "state.json").read_bytes()
        summary = status(self.project)["included"]
        self.assertEqual(summary["remote_pdf"]["unknown"], 1)
        self.assertEqual(summary["upload_rights"]["unknown"], 1)
        self.assertEqual((self.project / "state.json").read_bytes(), before)

    def test_status_rejects_incomplete_or_wrong_audit_without_rewriting(self):
        for field, value in [("reviewer", ""), ("checked_claims", ["C2"]), ("assessment", {}),
                             ("checked_claims", ["C1", "C1"])]:
            self.pass_audit()
            path = self.project / "review-audit.json"
            audit = json.loads(path.read_text())
            self.save("review-audit", {**audit, field: value})
            before = path.read_bytes()
            with self.subTest(field=field, value=value):
                self.assertTrue(status(self.project)["pending"])
                with self.assertRaises(ValueError):
                    check(self.project)
                self.assertEqual(path.read_bytes(), before)
        self.pass_audit()
        self.assertEqual(status(self.project)["pending"], [])

    def test_handwritten_citations_rejected_before_audit(self):
        for text in ("见[8]，{{claim:C1}}", "|结果|\n|---|\n|[7] {{claim:C1}}|"):
            (self.project / "draft.md").write_text(text)
            with self.assertRaisesRegex(ValueError, "手写引文"):
                check(self.project)

    def test_systematic_requires_documented_completed_queries(self):
        import search_audit
        self.plan["selection"] = "systematic"
        self.save("review", self.plan)
        for mode in ("fixed-list", "new-topic"):
            search_audit.scope(self.state, mode, True)
            self.save("state", self.state)
            self.pass_audit()
            with self.assertRaisesRegex(ValueError, "系统综述"):
                check(self.project)
        event = dict(method="database", date="2026-01-01", provider="test", hits=[])
        search_audit.record(self.state, dict(event, id="A", query="other"))
        search_audit.record(self.state, dict(event, id="B", query="dance", outcome="unavailable", note="offline"))
        self.save("state", self.state)
        with self.assertRaisesRegex(ValueError, "dance"):
            check(self.project)
        search_audit.record(self.state, dict(event, id="C", query="dance"))
        self.save("state", self.state)
        self.pass_audit()
        self.assertEqual(check(self.project)[0]["audit"], "pass")
        self.plan["questions"][0]["queries"].append("second query")
        self.save("review", self.plan)
        with self.assertRaisesRegex(ValueError, "second query"):
            check(self.project)
        self.plan["selection"] = "fixed"
        self.plan["questions"][0]["queries"] = []
        search_audit.scope(self.state, "fixed-list", False)
        self.save("state", self.state)
        self.save("review", self.plan)
        self.assertEqual(check(self.project)[0]["claims"], ["C1"])

    def test_duplicate_keys_block_check_and_leave_index_unchanged(self):
        import catalogue
        database = self.project / "library.sqlite"
        catalogue.sync(self.project, database)
        previous = catalogue.find(database, "Study")
        for name, key in [("synthesis", "claims"), ("experiments", "comparisons"),
                          ("review", "id"), ("state", "papers")]:
            path = self.project / (name + ".json")
            original = path.read_text()
            path.write_text('{"' + key + '":null,' + original[1:])
            with self.subTest(name=name):
                with self.assertRaisesRegex(ValueError, name + r".json.*重复键"):
                    check(self.project)
                with self.assertRaisesRegex(ValueError, name + r".json.*重复键"):
                    catalogue.sync(self.project, database)
                self.assertEqual(catalogue.find(database, "Study"), previous)
            path.write_text("\ufeff" + original)
        self.assertEqual(catalogue.sync(self.project, database)["changed"], 0)
        self.assertEqual(check(self.project)[0]["claims"], ["C1"])

    def test_changed_registered_pdf_even_when_manual_review_is_required(self):
        import catalogue
        from paper_versions import hydrate
        paper = self.state["papers"]["A"]
        hydrate(paper, self.project, hash_legacy=True)
        self.source.pop("page")
        self.source["manual_reason"] = "scan"
        self.save("synthesis", {"claims": [self.claim]})
        self.save("state", self.state)
        self.pass_audit()
        pdf = self.project / "source.pdf"
        moved = self.project / "elsewhere.pdf"
        pdf.rename(moved)
        paper["local_pdf"] = paper["versions"]["legacy"]["local_path"] = moved.name
        self.save("state", self.state)
        self.assertEqual(check(self.project)[0]["audit"], "pass")
        moved.write_bytes(moved.read_bytes() + b"\n% changed\n")
        self.assertEqual(status(self.project)["audit"], "stale")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            check(self.project)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            catalogue.sync(self.project, self.project / "index.db")

    def test_switch_edition_keeps_prior_reading_without_transferring_it(self):
        import catalogue
        import paper_versions
        from ledger import included_status, update_paper
        paper = self.state["papers"]["A"]
        second = paper_versions.register_version(paper, self.project, label="online", format="html",
                                                 source_url="https://example.invalid/abstract")
        paper_versions.select_version(paper, second, "Abstract")
        self.assertEqual(paper["evidence"], "none")
        self.assertEqual(included_status({"A": paper}, self.project)["fulltext_coverage"]["numerator"], 1)
        self.claim.update(text="据摘要，有差异", sources=[dict(role="support", cite_key="A", version_id=second,
                                                              locator="Abstract", basis="fulltext")])
        with self.assertRaisesRegex(ValueError, "核读范围"):
            validate_sources(self.state, {"claims": [self.claim]}, self.project)
        update_paper(self.state, "A", ["evidence=abstract"], self.project)
        self.claim["sources"][0]["basis"] = "abstract"
        validate_sources(self.state, {"claims": [self.claim]}, self.project)
        paper_versions.select_version(paper, "legacy", "表 2")
        self.assertEqual(paper["evidence"], "fulltext")
        paper_versions.select_version(paper, second, "Abstract")
        self.assertEqual(paper["evidence"], "abstract")
        self.save("state", self.state)
        self.save("synthesis", {"claims": [self.claim]})
        records = list(catalogue.project_records(self.project, self.state))
        self.assertEqual(records[0]["evidence"][0]["basis"], "abstract")
        self.assertEqual(records[0]["evidence"][1]["version_id"], "legacy")
        self.assertEqual(records[0]["evidence"][1]["basis"], "fulltext")

    def test_wrong_measurement_cannot_be_hidden_by_consistent_metadata(self):
        for value in ("97.62%", "7.62%"):
            with self.subTest(value=value):
                claim = deepcopy(self.claim)
                claim["text"] = "获选比例为 " + value
                claim["sources"][0].update(excerpt=value, values=[value])
                with self.assertRaisesRegex(ValueError, "找不到指定原文"):
                    validate_sources(self.state, {"claims": [claim]}, self.project)
        self.claim["text"] = "获选比例为 97.62%"
        with self.assertRaisesRegex(ValueError, "数值"):
            validate_sources(self.state, {"claims": [self.claim]}, self.project)

    def test_pdf_version_follows_bytes_and_preserves_table_boundaries(self):
        self.assertTrue(contains("1.671 0.0899 0.310", "0.0899"))
        self.assertTrue(contains("34.5 %", "34.5%"))
        self.assertFalse(contains("1.671 0.0899 0.310", "10.0899"))
        prior = fingerprint(self.project)
        pdf = self.project / "source.pdf"
        new = self.project / "moved.pdf"
        pdf.rename(new)
        self.state["papers"]["A"]["local_pdf"] = new.name
        self.save("state", self.state)
        self.assertEqual(fingerprint(self.project), prior)
        new.write_bytes(new.read_bytes() + b"\n% revision\n")
        self.assertNotEqual(fingerprint(self.project), prior)

    def test_wrong_version_and_abstract_limit(self):
        self.source["version_id"] = "other"
        with self.assertRaisesRegex(ValueError, "版本"):
            validate_sources(self.state, {"claims": [self.claim]}, self.project)
        self.source.update(version_id="legacy", basis="abstract")
        with self.assertRaisesRegex(ValueError, "摘要"):
            validate_sources(self.state, {"claims": [self.claim]}, self.project)

    def test_wrong_matrix_or_comparison(self):
        (self.project / "matrix.md").write_text(self.matrix.replace("37.62%", "97.62%"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "矩阵"):
            check(self.project)
        (self.project / "matrix.md").write_text(self.matrix, encoding="utf-8")
        self.experiments["comparisons"][0]["result"] = "97.62%"
        self.save("experiments", self.experiments)
        with self.assertRaisesRegex(ValueError, "实验对照"):
            check(self.project)

    def test_stale_audit_and_incomplete_review(self):
        report, clean = check(self.project)
        self.assertIn("37.62%{{cite:A}}", clean)
        self.assertEqual(report["audit"], "missing")
        self.save("review-audit", dict(digest=report["digest"], decision="pass", reviewer="独立审读",
                                       checked_claims=["C1"], assessment=dict(synthesis="比较", gap="受限",
                                                                            evidence="已核"), unresolved=[]))
        self.assertEqual(check(self.project)[0]["audit"], "pass")
        self.plan["scope"] = "新范围"
        self.save("review", self.plan)
        self.assertEqual(check(self.project)[0]["audit"], "stale")
        self.assertTrue(any("审后" in x for x in status(self.project)["pending"]))
        output = self.project / "交付"
        result = subprocess.run([sys.executable, SCRIPTS / "review.py", "publish", self.project, output],
                                text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("stale", result.stderr)
        self.assertFalse(output.exists())

    def test_plan_coverage_and_scope(self):
        self.plan["questions"].append(dict(id="Q2", text="未解决", queries=["live"]))
        self.save("review", self.plan)
        self.assertEqual(check(self.project)[0]["unanswered"], ["Q2"])
        self.plan["selection"] = "systematic"
        self.save("review", self.plan)
        with self.assertRaisesRegex(ValueError, "系统综述"):
            check(self.project)
        with self.assertRaisesRegex(ValueError, "未登记"):
            compile_draft("{{claim:Q3}}", {"C1": self.claim})
        with self.assertRaisesRegex(ValueError, "数值"):
            compile_draft("{{claim:C1}}，另有 90%", {"C1": self.claim})

    def test_init_uses_same_root_and_is_non_destructive(self):
        root = self.project / "文献"
        cmd = [sys.executable, SCRIPTS / "review.py", "init", "--question", "交接时机"]
        env = {**os.environ, "UNDERMIND_PDF_ROOT": str(root)}
        plan = Path(json.loads(subprocess.check_output(cmd, env=env))["plan"])
        self.assertEqual(plan.parents[2], root)
        before = plan.read_bytes()
        self.assertNotEqual(subprocess.run(cmd, env=env, capture_output=True).returncode, 0)
        self.assertEqual(plan.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
