"""Exercise recall checks, citation tracing and fixed-scope reviews with offline fixtures."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "search_audit.py"
SEED = {"cite_key": "Sim20", "title": "Learning Moon Phases from Embossed Cards",
        "doi": "10.5555/synthetic.cards", "remote_pdf": True}
PRECURSOR = {"cite_key": "Elm17", "title": "Raised Lunar Charts in Classroom Exercises",
             "doi": "10.5555/synthetic.charts", "remote_pdf": False}
FOLLOWUP = {"cite_key": "Rio23", "title": "A Comparative Test of Lunar Relief Maps",
            "doi": "10.5555/synthetic.maps", "remote_pdf": None}


class SearchAudit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state.json"
        paper = dict(SEED)
        del paper["cite_key"]
        paper.update(rank=1, screening="include", evidence="fulltext", upload="none",
                     upload_rights="unknown", locator="Synthetic cards, table 1")
        self.state.write_text(json.dumps({
            "schema_version": 1, "workspace_id": "00000000-0000-4000-8000-000000000002",
            "source": "search:/synthetic-recall", "papers": {"Sim20": paper}}))
        self.original_paper = paper

    def cli(self, *args, ok=True):
        result = subprocess.run([sys.executable, SCRIPT, self.state, *args],
                                cwd=self.root, capture_output=True, text=True,
                                env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        if ok:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout) if result.stdout.strip() else None
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def event(self, key, method, query, hits, *, ok=True, **fields):
        entry = self.root / "event.json"
        entry.write_text(json.dumps({"id": key, "date": "2025-10-03", "method": method,
                                     "query": query, "hits": hits, **fields}, ensure_ascii=False))
        return self.cli("record", entry, ok=ok)

    def paper_state(self):
        return json.loads(self.state.read_text())["papers"]

    def test_fixed_list_skips_all_discovery_and_keeps_the_supplied_keys(self):
        self.cli("scope", "fixed-list")
        before = self.state.read_bytes()
        for kind in ("seed", "synonym", "references", "citations", "database"):
            with self.subTest(method=kind):
                fields = {"anchor": "Sim20"} if kind in ("references", "citations") else {}
                if kind == "database":
                    fields = {"provider": "Google Scholar"}
                self.event("out-of-scope", kind, "embossed teaching aids", [PRECURSOR],
                           ok=False, **fields)
                self.assertEqual(self.state.read_bytes(), before)
        self.cli("scope", "new-topic", ok=False)
        self.assertEqual(self.paper_state(), {"Sim20": self.original_paper})
        self.assertEqual(self.cli("status")["scope"], "fixed-list")

        # The general page importer also honors the fixed list; refreshing an
        # existing member must remain possible without losing its screening result.
        state = json.loads(self.state.read_text())
        page = self.root / "refresh.json"
        sync = [sys.executable, SCRIPT.with_name("ledger.py"), self.state, "sync",
                "--workspace", state["workspace_id"], "--source", state["source"], "--input", page]
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        page.write_text(json.dumps([dict(SEED, remote_pdf=False), PRECURSOR]))
        blocked = subprocess.run(sync, cwd=self.root, env=env, capture_output=True, text=True)
        self.assertNotEqual(blocked.returncode, 0)
        self.assertEqual(self.state.read_bytes(), before)
        page.write_text(json.dumps([dict(SEED, remote_pdf=False)]))
        subprocess.run(sync, cwd=self.root, env=env, capture_output=True, text=True, check=True)
        refreshed = self.paper_state()
        self.assertEqual(set(refreshed), {"Sim20"})
        self.assertFalse(refreshed["Sim20"]["remote_pdf"])
        self.assertEqual(refreshed["Sim20"]["screening"], "include")

    def test_new_topic_preserves_original_ranks_and_deduplicates_across_routes(self):
        self.cli("scope", "new-topic")
        alias = dict(SEED, cite_key="Sim20alt", doi="https://doi.org/10.5555/SYNTHETIC.CARDS", rank=32)
        self.event("benchmark", "seed", SEED["title"], [alias])
        self.event("relief", "synonym", "lunar relief charts and embossed maps", [dict(PRECURSOR, rank=3)])
        self.event("older", "references", "early classroom studies", [PRECURSOR], anchor="Sim20")
        self.event("later", "citations", "follow-up classroom studies", [FOLLOWUP], anchor="Sim20")
        first = self.cli("status")
        self.event("later", "citations", "follow-up classroom studies", [FOLLOWUP], anchor="Sim20")
        self.assertEqual(self.cli("status"), first)
        self.assertEqual(first["checks"]["seed"], "completed")
        self.assertEqual(first["checks"]["synonym"], "completed")
        self.assertEqual(first["baseline_keys"], ["Sim20"])
        for field, count in (("original", 1), ("supplementary", 2), ("unique_candidates", 3)):
            self.assertEqual(first["counts"][field], count)
        original = self.paper_state()["Sim20"]
        for field in ("rank", "doi", "screening", "evidence", "locator"):
            self.assertEqual(original[field], self.original_paper[field])
        self.assertNotIn("Sim20alt", self.paper_state())
        for key in ("Elm17", "Rio23"):
            self.assertEqual(self.paper_state()[key]["screening"], "candidate")
            self.assertNotIn("rank", self.paper_state()[key])
        events = first["events"]
        for name, method, matched in (("benchmark", "seed", "Sim20"), ("relief", "synonym", "Elm17"),
                                      ("older", "references", "Elm17"), ("later", "citations", "Rio23")):
            self.assertEqual(events[name]["method"], method)
            self.assertEqual(events[name]["hits"][0]["matched_key"], matched)
        self.assertEqual(events["older"]["anchor"], "Sim20")
        self.assertEqual(events["later"]["anchor"], "Sim20")

    def test_contradictory_metadata_can_be_resolved_without_partial_imports(self):
        self.cli("scope", "new-topic")
        suspect = dict(FOLLOWUP, doi=SEED["doi"])
        self.event("bad-doi", "synonym", "relief maps", [suspect, suspect])
        status = self.cli("status")
        hits = status["events"]["bad-doi"]["hits"]
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["action"], "needs_review")
        self.assertEqual(status["counts"]["needs_review"], 1)
        self.assertNotIn(FOLLOWUP["cite_key"], self.paper_state())
        before = self.state.read_bytes()
        self.event("inconsistent-page", "synonym", "lunar teaching",
                   [PRECURSOR, dict(PRECURSOR, doi=FOLLOWUP["doi"])], ok=False)
        self.assertEqual(self.state.read_bytes(), before)

    def test_multi_provider_doi_hits_preserve_rank_provenance_and_original_key(self):
        self.cli("scope", "new-topic")
        seed = {"title": SEED["title"], "doi": SEED["doi"], "rank": 8, "citation_count": 12}
        other = {"title": FOLLOWUP["title"], "doi": FOLLOWUP["doi"], "rank": 1}
        details = dict(year=2025, venue="Synthetic Society", abstract="We compare two tactile maps.")
        page = [seed, other, dict(other, **details)]
        event = self.event("scholar", "database", "lunar relief", page, provider="Google Scholar")
        local_key = event["hits"][1]["matched_key"]
        self.assertRegex(local_key, r"^Ext[a-z0-9]+$")
        self.assertEqual(event["hits"][0]["matched_key"], "Sim20")
        self.assertEqual(event["hits"][0]["rank"], 8)
        self.assertEqual(event["hits"][0]["citation_count"], 12)
        for field, value in details.items():
            self.assertEqual(event["hits"][1][field], value)
            self.assertNotIn(field, self.paper_state()[local_key])
        self.assertEqual(self.paper_state()["Sim20"], self.original_paper)
        self.assertIsNone(self.paper_state()[local_key]["remote_pdf"])
        self.assertNotIn("rank", self.paper_state()[local_key])
        self.assertEqual(self.event("scholar", "database", "lunar relief", page, provider="Google Scholar"), event)
        self.event("citing", "citations", "classroom studies",
                   [dict(other, doi="https://doi.org/" + FOLLOWUP["doi"].upper())],
                   provider="IEEE Xplore", anchor="Sim20")
        self.event("limited", "database", "classroom", [], provider="IEEE Xplore",
                   outcome="unavailable", note="Fixture: subscription unavailable")
        report = self.cli("status")
        self.assertEqual(report["counts"]["unique_candidates"], 2)
        self.assertEqual(report["events"]["citing"]["hits"][0]["matched_key"], local_key)
        self.assertEqual(report["providers"]["Google Scholar"],
                         dict(queries=1, unavailable=0, raw_hits=3, existing=1, added=1, needs_review=0))
        self.assertEqual(report["providers"]["IEEE Xplore"],
                         dict(queries=2, unavailable=1, raw_hits=1, existing=1, added=0, needs_review=0))

    def test_provider_links_conflicts_and_invalid_inputs(self):
        self.cli("scope", "new-topic")
        hit = {"title": SEED["title"], "url": "https://journals.example/relief#abstract"}
        event = self.event("suspect", "database", "moon", [hit], provider="Google Scholar")
        possible = event["hits"][0]
        self.assertEqual(possible["action"], "needs_review")
        self.cli("resolve", "suspect", possible["cite_key"], "--same-as", "Sim20", "--reason", "Same paper")
        self.assertEqual(self.cli("status")["providers"]["Google Scholar"]["existing"], 1)
        unique = dict(hit, title="A distinct paper", authors=["A"])
        key = self.event("catalog", "database", "astronomy", [unique], provider="Index A")["hits"][0]["cite_key"]
        second = dict(unique, url="https://JOURNALS.EXAMPLE/relief#data")
        self.assertEqual(self.event("again", "database", "lunar", [second], provider="Index B")["hits"][0]["matched_key"], key)
        suspect = self.event("conflict", "database", "relief", [dict(second, authors=["B"])], provider="Index C")
        self.assertEqual(suspect["hits"][0]["action"], "needs_review")
        before = self.state.read_bytes()
        for bad in ({"title": "Lost record"}, dict(unique, url="relative"),
                    dict(unique, doi="not-a-doi"), dict(unique, remote_pdf=True),
                    dict(unique, citation_count=-1), dict(unique, year=True), dict(unique, year=0),
                    dict(unique, abstract="  "), dict(unique, venue=[]), dict(unique, unrelated_field=17)):
            with self.subTest(bad=bad):
                self.event("bad", "database", "moon", [bad], provider="Google Scholar", ok=False)
        self.event("missing-provider", "database", "moon", [], ok=False)
        same_doi = {"title": FOLLOWUP["title"], "doi": FOLLOWUP["doi"]}
        self.event("authors-disagree", "database", "relief",
                   [same_doi, dict(same_doi, authors=["A"]), dict(same_doi, authors=["B"])],
                   provider="Index C", ok=False)
        self.assertEqual(self.state.read_bytes(), before)

    def test_unavailable_empty_and_ambiguous_results_remain_distinguishable(self):
        self.cli("scope", "new-topic")
        self.event("exact-empty", "seed", "early unindexed lunar charts", [])
        self.event("term-failed", "synonym", "haptic astronomy", [],
                   outcome="unavailable", note="Synthetic index unavailable")
        ambiguous = dict(title=SEED["title"], cite_key="MoonX", remote_pdf=False)
        self.event("possible-version", "synonym", "embossed lunar cards", [ambiguous])
        report = self.cli("status")
        self.assertEqual(report["events"]["exact-empty"]["outcome"], "completed")
        self.assertEqual(report["events"]["term-failed"]["outcome"], "unavailable")
        self.assertEqual(report["events"]["possible-version"]["hits"][0]["action"], "needs_review")
        self.assertNotIn("MoonX", self.paper_state())
        self.assertEqual(report["counts"]["supplementary"], 0)
        self.assertEqual(report["checks"]["references"], "not_run")
        self.assertEqual(report["checks"]["citations"], "not_run")

        self.cli("resolve", "possible-version", "MoonX", "--same-as", "Sim20",
                 "--reason", "Confirmed the same authors, venue and pagination in the synthetic fixture")
        resolved = self.cli("status")
        self.assertEqual(resolved["events"]["possible-version"]["hits"][0]["matched_key"], "Sim20")
        self.assertEqual(resolved["counts"]["supplementary"], 0)
        self.assertEqual(resolved["counts"]["needs_review"], 0)


if __name__ == "__main__":
    unittest.main()
