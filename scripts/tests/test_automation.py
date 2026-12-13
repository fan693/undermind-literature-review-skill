"""Synthetic offline plans, API responses, final manuscripts and release boundaries."""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import discovery
from ledger import write_state
from review import main, check, fingerprint
from search_sources import Query, SCHOLAR_ENV, Unavailable, parse, request_for


class Automation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "project"
        self.args = argparse.Namespace(project=self.project, local=True, apply=True, limit=2,
                                      providers=["crossref"], pages=1, run_id="example",
                                      seeds=2, verify_dois=False)
        self.cli("init", self.project, "--question", "Research question")
        self.file = self.project / "state.json"
        self.plan = self.project / "review.json"

    def cli(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(list(map(str, args))) or 0, 0)
        return json.loads(out.getvalue())

    def test_template_preserves_edits_and_other_formats(self):
        draft = self.project / "draft.md"
        self.assertIn("**Abstract**", draft.read_text(encoding="utf-8"))
        self.assertIn("{{claim:C1}}", draft.read_text(encoding="utf-8"))
        for purpose in ("rd", "chapter"):
            target = self.root / purpose
            self.cli("init", target, "--question", purpose, "--purpose", purpose)
            self.assertFalse((target / "draft.md").exists())
        target = self.root / "old"
        target.mkdir()
        (target / "draft.md").write_bytes(b"keep")
        self.cli("init", target, "--question", "Old")
        self.assertEqual((target / "draft.md").read_bytes(), b"keep")

    @patch("search_online.download")
    def test_preview_fixed_and_offline_never_call_provider(self, download):
        self.args.apply = False
        self.assertEqual(discovery.discover(self.args)["outcome"], "preview")
        self.assertFalse(self.file.exists())
        self.args.apply = True
        plan = json.loads(self.plan.read_bytes())
        for settings in ({"selection": "fixed"}, {"offline": True}):
            write_state(self.plan, {**plan, **settings})
            with self.assertRaisesRegex(ValueError, "不能扩检"):
                discovery.discover(self.args)
        self.assertFalse(self.file.exists())
        download.assert_not_called()

    @patch("search_online.download")
    def test_auto_search_reuses_completed_pages_and_handles_rate_limit(self, download):
        self.args.providers = ["semantic-scholar", "crossref"]
        article = dict(DOI="10.5555/example", title=["Study"])
        cross = {"status": "ok", "message": {"total-results": 1, "items": [article]}}
        download.side_effect = [Unavailable("HTTP 429"), json.dumps(cross), '{"total":0,"data":[]}']
        out = discovery.discover(self.args)
        self.assertEqual([e["mode"] for e in out["events"]], ["search", "search", "most-cited"])
        self.assertEqual(out["outcome"], "completed")
        self.assertEqual(len(out["candidate_keys"]), 1)
        self.assertEqual(out["events"][0]["outcome"], "unavailable")
        old = self.file.read_bytes()
        download.reset_mock()
        self.assertTrue(all(e["reused"] for e in discovery.discover(self.args)["events"]))
        download.assert_not_called()
        self.assertEqual(self.file.read_bytes(), old)
        state = json.loads(old)
        state["search_audit"]["scope"] = "fixed-list"
        write_state(self.file, state)
        with self.assertRaisesRegex(ValueError, "new-topic"):
            discovery.discover(self.args)
        download.assert_not_called()

    @patch("search_online.download")
    def test_retry_failure_is_not_reported_as_zero(self, download):
        download.side_effect = Unavailable("服务未完成请求")
        result = discovery.discover(self.args)
        self.assertEqual((result["outcome"], len(result["unavailable"])), ("incomplete", 1))
        self.assertEqual(download.call_count, 2)
        self.assertEqual(discovery.discover(self.args)["outcome"], "incomplete")
        self.assertEqual(download.call_count, 2)

    @patch("search_online.download")
    def test_revalidate_binding_after_io(self, download):
        def change(q):
            write_state(self.plan, dict(json.loads(self.plan.read_bytes()), selection="fixed"))
            return '{"status":"ok","message":{"total-results":0,"items":[]}}'
        download.side_effect = change
        with self.assertRaisesRegex(ValueError, "变化"):
            discovery.discover(self.args)
        self.assertEqual(json.loads(self.file.read_bytes())["search_audit"]["events"], {})

    def test_middle_initial_resolution_requires_same_identity(self):
        from search_audit import record, scope
        author = "Ada G. Example"
        initial = dict(title="Work", authors=[author], doi="10.5555/abc", year=2020, screening="include")
        for name, year, expected in (("Ada Example", 2020, "existing"), ("Amy Example", 2020, "needs_review"),
                                     ("Ada Example", 2022, "needs_review"), ("Ada H. Example", 2020, "needs_review")):
            state = {"papers": {"A": dict(initial)}}
            scope(state, "new-topic", False)
            hit = dict(title="Work", authors=[name], doi="10.5555/abc", year=year)
            event = record(state, dict(id="event", date="2026-01-10", method="database",
                                       query="Work", provider="Crossref", hits=[hit]))
            discovery.reconcile(state, event)
            self.assertEqual(event["hits"][0]["action"], expected)
            self.assertEqual(state["papers"]["A"], initial)
            if expected == "existing":
                self.assertIn("resolution", event["hits"][0])

    def test_anchors_only_after_screening(self):
        self.args.verify_dois = True
        self.args.providers.append("semantic-scholar")
        state = {"papers": {"A": {"screening": "include", "doi": "10.5555/ok"},
                            "B": {"screening": "candidate", "doi": "10.5555/notyet"}}}
        batch = discovery.jobs(json.loads(self.plan.read_bytes()), state, self.args)
        self.assertEqual([(q.mode, q.text) for q, _ in batch[2:]],
                         [(m, "10.5555/ok") for m in ("doi", "references", "citations")])

    def test_opt_in_scholar_connector_does_not_store_credentials(self):
        q = Query("scholar-api", "topic", 2, 5)
        with patch.dict(os.environ, {SCHOLAR_ENV: ""}):
            with self.assertRaises(Unavailable):
                request_for(q)
        with patch.dict(os.environ, {SCHOLAR_ENV: "fake-connector-key"}):
            self.assertIn("start=5", request_for(q).full_url)
        data = {"search_metadata": {"status": "Success"},
                "organic_results": [{"link": "https://example.org/a", "title": "Test",
                                     "serpapi_cite_link": "https://example.org/?token=private"}]}
        hits = parse(q, json.dumps(data))
        self.assertEqual(hits[0]["rank"], 6)
        self.assertNotIn("private", str(hits))
        data["organic_results"][0]["link"] = "https://example.org/?token=private"
        with self.assertRaises(Unavailable):
            parse(q, json.dumps(data))


class Publication(unittest.TestCase):
    def setUp(self):
        import test_review
        self.case = test_review.ResearchFlow()
        self.addCleanup(self.case.doCleanups)
        c = self.case
        c.setUp()
        c.plan.update(purpose="review", formal_review=dict(template="standard", min_references=1))
        c.save("review", c.plan)
        c.state["papers"]["A"].update(doi="10.5555/abc", year=2024, authors=["A. Chen"])
        c.save("state", c.state)
        self.entry = "A. Chen, Study, 2024. [DOI](https://doi.org/10.5555/abc)"
        c.save("references", {"A": self.entry})
        self.text = """# 误差分析

**摘要** 本文分析测量误差。

**关键词** 测量

**Measurement Error**

**Abstract** This review examines measurement errors.

**Keywords** measurement

## 引言

误差如何估计？

## 资料与分析框架

选择报告误差的研究。

## 条件差异

{{claim:C1}}。

## 争议与证据边界

研究的适用范围有限。

## 结论

不同测量方法需分开讨论。
"""
        self.draft = c.project / "draft.md"
        self.draft.write_text(self.text, encoding="utf-8")

    def sign(self):
        c = self.case
        c.save("review-audit", dict(reviewer="test", checked_claims=["C1"], digest=fingerprint(c.project),
                                    assessment=dict(methods="m", presentation="p", synthesis="s", gap="g", evidence="e"),
                                    decision="pass", unresolved=[]))

    def blockers(self):
        return check(self.case.project)[0]["formal_review"]["blockers"]

    def test_missing_components_and_unresolved_counts(self):
        self.assertFalse(self.blockers())
        for old, value, msg in (("**Measurement Error**", "", "英文题名"),
                                ("本文分析测量误差。", "本文引用 99 篇文献。", "数量"),
                                ("## 资料与分析框架", "## 测量方法的演变", "来源与方法"),
                                ("研究的适用范围有限。", "〈待填写〉", "模板提示")):
            self.draft.write_text(self.text.replace(old, value), encoding="utf-8")
            self.assertIn(msg, " ".join(self.blockers()))

    def test_only_body_and_table_citations_count(self):
        for location in ("## 条件差异", "**摘要**"):
            self.draft.write_text(self.text.replace("{{claim:C1}}。", "正文。").replace(
                location, location + " {{claim:C1}}"), encoding="utf-8")
            self.assertEqual(check(self.case.project)[0]["formal_review"]["unique_cited"], 0)

    def test_no_doi_duplicate_not_counted_and_ledger_preserved(self):
        c = self.case
        c.state["papers"]["A"].pop("doi")
        c.state["papers"]["B"] = dict(c.state["papers"]["A"])
        c.save("state", c.state)
        c.save("references", {"A": self.entry, "B": self.entry})
        c.claim["sources"].append(dict(c.source, cite_key="B"))
        c.save("synthesis", dict(claims=[c.claim]))
        c.experiments["comparisons"][0]["sources"].append(dict(c.source, cite_key="B", experiment_ref="偏好实验"))
        c.save("experiments", c.experiments)
        (c.project / "matrix.md").write_text(c.matrix + "\n| B | 动画 | 37.62% | 表 2 |", encoding="utf-8")
        before = (c.project / "state.json").read_bytes()
        r = check(c.project)[0]["formal_review"]
        self.assertEqual(r["unique_cited"], 1)
        self.assertIn("同题", " ".join(r["blockers"]))
        self.assertEqual(before, (c.project / "state.json").read_bytes())

    def test_conflicting_bibliographic_data(self):
        for old, value, reason in (("Study", "Unrelated", "题名"), ("Chen", "Smith", "作者"),
                                   ("2024", "2001", "年份"), ("/abc", "/other", "DOI")):
            self.case.save("references", {"A": self.entry.replace(old, value)})
            self.assertIn(reason, " ".join(self.blockers()))

    def test_gap_requires_explanation_and_interim_is_labelled(self):
        c = self.case
        q = dict(id="Q2", text="其他条件？", queries=["other"])
        c.plan["questions"].append(q)
        c.save("review", c.plan)
        self.sign()
        self.assertFalse(check(c.project)[0]["publishable"])
        copy = c.project / "preview.md"
        with redirect_stdout(io.StringIO()):
            main(["interim", str(c.project), str(copy)])
        self.assertIn("阶段稿", copy.read_text(encoding="utf-8"))
        q["evidence_gap"] = "样本没有覆盖其他条件。"
        c.save("review", c.plan)
        self.sign()
        self.assertTrue(check(c.project)[0]["publishable"])

    def test_library_learning_and_clean_share(self):
        c = self.case
        (c.project / "learning.md").write_text("导读", encoding="utf-8")
        self.sign()
        local, share = c.project / "local", c.project / "share"
        with redirect_stdout(io.StringIO()):
            main(["publish", str(c.project), str(local)])
            main(["publish", str(c.project), str(share), "--share"])
        self.assertIn("DO  - 10.5555/abc", (local / "references.ris").read_text(encoding="utf-8"))
        self.assertIn("Study", (local / "references.bib").read_text(encoding="utf-8"))
        self.assertTrue((local / "03_补充学习材料/learning.md").is_file())
        self.assertEqual(len(list(share.iterdir())), 1)
        for dest in (share, local):
            with ZipFile(next(dest.glob("*.docx"))) as z:
                self.assertEqual(b"Undermind: A" in z.read("word/document.xml"), dest == local)

    def test_sensitive_query_is_not_shared(self):
        from paper_identity import sensitive_url
        self.assertTrue(sensitive_url("https://example.org/?X-Amz-Signature=private"))
        self.assertFalse(sensitive_url("https://example.org/?article=abc"))
        c = self.case
        c.save("references", {"A": self.entry + " [test](https://example.org/?token=demo)"})
        self.sign()
        share = c.project / "share"
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
            from contextlib import redirect_stderr
            with redirect_stderr(io.StringIO()):
                main(["publish", str(c.project), str(share), "--share"])
        self.assertFalse(share.exists())
