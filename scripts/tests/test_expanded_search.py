"""Offline contracts for added bibliographic indexes and optional Scholar alerts."""
import argparse
from datetime import date
from email.message import EmailMessage
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from discovery import discover
from ledger import read_state, write_state
from scholar import alert_event
from search_online import queries
from search_sources import DEFAULT_PROVIDERS, LANGUAGES, Query, download, parse, request_for, Unavailable

DOI = "10.5555/example"
DC = {"id": DOI, "type": "dois", "attributes": dict(doi=DOI, titles=[dict(title="A study")],
      types=dict(resourceTypeGeneral="Dissertation"), publicationYear=2021,
      creators=[dict(givenName="Ada", familyName="Example")], publisher="A repository")}
EU = dict(source="MED", id="123", title="A study", pubYear="2021", citedByCount=0, doi=DOI)
OA = {"header": {"dri:objIdentifier": {"$": "repo_01::abc"}},
      "metadata": {"oaf:entity": {"oaf:result": {
          "title": {"$": "A study"}, "creator": {"$": "Ada Example"},
          "pid": {"@classid": "doi", "$": DOI}}}}}


def result(q, value):
    return parse(q, json.dumps(value).encode())


class ExpandedSources(TestCase):
    def test_default_coverage_and_filters(self):
        self.assertEqual(set(DEFAULT_PROVIDERS), {"openalex", "crossref", "arxiv", "semantic-scholar",
                                                   "openaire", "europepmc", "datacite"})
        for name, lang in LANGUAGES.items():
            self.assertNotIn(name, DEFAULT_PROVIDERS)
            endpoint = urlsplit(request_for(Query(name, "movement")).full_url)
            self.assertEqual(endpoint.hostname, "api.openalex.org")
            self.assertEqual(parse_qs(endpoint.query)["filter"], ["language:" + lang])

    def test_datacite_text_filter_and_exact_doi(self):
        q = Query("datacite", "camera", 2, 5)
        params = parse_qs(urlsplit(request_for(q).full_url).query)
        self.assertIn("Dissertation", params["query"][0])
        self.assertEqual(params["page[number]"], ["2"])
        data = {"meta": dict(page=2, total=6), "data": [DC]}
        self.assertEqual(result(q, data)[0]["rank"], 6)
        with self.assertRaises(Unavailable):
            result(Query("datacite", "camera"), data)
        q = Query("datacite", DOI, limit=1, mode="doi")
        self.assertEqual(result(q, dict(data=DC))[0]["authors"], ["Ada Example"])
        with self.assertRaises(Unavailable):
            result(q, dict(data={**DC, "id": DOI + "b"}))
        with self.assertRaises(Unavailable):
            result(q, dict(data={**DC, "attributes": {**DC["attributes"], "types": {
                "resourceTypeGeneral": "Dataset"}}}))

    def test_openaire_singleton_and_version_conflict(self):
        q = Query("openaire", "camera")
        header = {"total": {"$": 1}, "page": {"$": 1}, "size": {"$": 10}}
        value = dict(response=dict(header=header, results=dict(result=OA)))
        self.assertEqual(result(q, value)[0]["doi"], DOI)
        value = json.loads(json.dumps(value))
        rec = value["response"]["results"]["result"]["metadata"]["oaf:entity"]["oaf:result"]
        rec["pid"] = [rec["pid"], {"@classid": "doi", "$": DOI+"2"}]
        converted = result(q, value)[0]
        self.assertNotIn("doi", converted)
        self.assertIn("articleId=", converted["url"])
        with self.assertRaises(Unavailable):
            result(q, dict(response=dict(header=header, results=None)))
        header["total"]["$"] = 0
        self.assertEqual(result(q, dict(response=dict(header=header, results=None))), [])

    def test_epmc_deadline_is_independent_of_other_sources(self):
        with patch("search_sources.pace"), patch("search_sources.build_opener") as build:
            opener = build.return_value.open
            response = opener.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"{}"
            for provider, expected in (("europepmc", 45), ("datacite", 20)):
                self.assertEqual(download(Query(provider, "dance")), b"{}")
                self.assertEqual(opener.call_args.kwargs["timeout"], expected)

    def test_epmc_rank_uses_bounded_prefix(self):
        q = Query("europepmc", "dance", 2, 2)
        self.assertIn("pageSize=4", request_for(q).full_url)
        page = dict(hitCount=3, resultList=dict(result=[EU, EU, EU]),
                    request=dict(queryString="dance", cursorMark="*", pageSize=4, resultType="lite"))
        self.assertEqual([x["rank"] for x in result(q, page)], [3])
        page["resultList"]["result"].pop()
        with self.assertRaises(Unavailable):
            result(q, page)
        with self.assertRaises(ValueError):
            queries(argparse.Namespace(limit=50, providers=["europepmc"], s2_order="relevance",
                                       query="dance", page=21), {})


class SupplementalDiscovery(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.alerts = self.root / "alerts"
        self.alerts.mkdir()
        self.plan = self.root / "review.json"
        self.ledger = self.root / "state.json"
        write_state(self.plan, dict(id="demo", selection="purposeful",
                                   questions=[dict(text="A question", queries=["movement"])]))
        self.args = argparse.Namespace(project=self.root, apply=True, local=True, providers=["crossref"],
                                       pages=1, run_id="test", limit=5, seeds=0, verify_dois=False,
                                       scholar_alerts=self.alerts)
        mock = patch("search_online.download", return_value=json.dumps({
            "status": "ok", "message": {"total-results": 0, "items": []}}))
        self.download = mock.start()
        self.addCleanup(mock.stop)

    def message(self, extra="", sender="scholaralerts-noreply@google.com"):
        m = EmailMessage()
        m["From"] = sender
        m["To"] = "recipient@example.org"
        m["Subject"] = "private-topic"
        m.set_content('<h3><a href="https://scholar.google.com/scholar_url?url=https%3A%2F%2Fdoi.org%2F'
                      '10.5555%2Fexample&amp;sig=private"><b>A</b> study</a></h3>' + extra +
                      '<a href="https://example.org/leave">unsubscribe</a>', subtype="html")
        path = self.alerts / "private-mail.eml"
        path.write_bytes(m.as_bytes())
        return path

    def test_alerts_are_local_private_and_separate_from_web_search(self):
        self.message()
        r = discover(self.args)
        self.assertEqual((r["scholar_search"], r["alert_files"]), ("unqueried", 1))
        snapshot = self.ledger.read_bytes()
        self.assertEqual(len(r["candidate_keys"]), 1)
        self.assertIn(b"Google Scholar Alerts", snapshot)
        self.assertNotIn(b"recipient", snapshot)
        self.assertNotIn(b"private", snapshot)
        self.assertNotIn(b"google.com", snapshot)
        self.assertNotIn(b"unsubscribe", snapshot)
        self.assertEqual(self.download.call_args.args[0].text, "movement")
        self.assertTrue(all(e["reused"] for e in discover(self.args)["events"]))
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.ledger.read_bytes(), snapshot)

    def test_malformed_or_partial_alert_does_not_break_search(self):
        self.message('<h3><a href="https://example.org/link?token=unsafe">skip</a></h3>')
        (self.alerts / "bad.eml").write_bytes(b"broken")
        r = discover(self.args)
        self.assertEqual((r["outcome"], len(r["incomplete_alerts"])), ("incomplete", 2))
        self.assertEqual(len(r["candidate_keys"]), 1)
        self.assertNotIn(b"unsafe", self.ledger.read_bytes())
        self.assertEqual(self.download.call_count, 1)

    def test_unexpected_sender_and_links_and_unauthorized_scope(self):
        p = self.message(sender="fake@example.org")
        with self.assertRaises(ValueError):
            alert_event(p, "x", date.today())
        alias = self.alerts / "alias.eml"
        alias.symlink_to(p)
        with self.assertRaises(ValueError):
            alert_event(alias, "x", date.today())
        self.args.apply = False
        with patch("discovery.alert_event") as load:
            self.assertEqual(discover(self.args)["outcome"], "preview")
            self.args.apply = True
            write_state(self.plan, dict(id="demo", selection="fixed"))
            with self.assertRaises(ValueError):
                discover(self.args)
            load.assert_not_called()
        self.assertFalse(self.ledger.exists())
        self.download.assert_not_called()

    def test_doi_fallback_replays_without_network(self):
        self.message()
        discover(self.args)
        state = read_state(self.ledger)
        next(iter(state["papers"].values()))["screening"] = "include"
        write_state(self.ledger, state)
        self.args.providers.append("datacite")
        self.args.verify_dois = True
        self.download.side_effect = [json.dumps({"meta": {"page": 1, "total": 0}, "data": []}),
                                     Unavailable("HTTP 404"), json.dumps({"data": DC})]
        r = discover(self.args)
        self.assertEqual(r["outcome"], "completed")
        self.assertEqual([e["source"] for e in r["events"] if e["mode"] == "doi"],
                         ["crossref", "datacite"])
        self.assertTrue(all(e["reused"] for e in discover(self.args)["events"]))
        self.assertEqual(len(read_state(self.ledger)["papers"]), 1)
