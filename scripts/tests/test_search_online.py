"""Offline API contracts, Google Scholar handoff, ledger boundaries and old releases."""
from contextlib import redirect_stdout, redirect_stderr
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review
import search_audit
from search_sources import MAX_RESPONSE, NoRedirect, Query, Unavailable, download, parse, request_for
from releases import NAME, ONLINE, PLUGIN, encode, pack
from test_distribution import fixture


def payload(value):
    return json.dumps(value).encode()


TITLE = "Tracking a moving subject"
DOI = "10.5555/fixture-01"
CROSSREF = {"DOI": DOI, "title": ["Tracking a <i>moving</i> subject"], "author": [
    {"given": "Ada", "family": "Example"}], "issued": {"date-parts": [[2020, 2]]},
    "is-referenced-by-count": 0, "container-title": ["Fixture Journal"]}
WORK = {"id": "https://openalex.org/W1234", "doi": "https://doi.org/" + DOI,
        "title": TITLE, "publication_year": 2020, "authorships": [
            {"author": {"display_name": "Ada Example"}}], "cited_by_count": 12}
S2 = {"paperId": "c" * 40, "title": "A second study", "authors": [{"name": "Lee Example"}],
      "citationCount": 13, "abstract": "Synthetic abstract"}
FEED = b'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:o="http://a9.com/-/spec/opensearch/1.1/"
 xmlns:a="http://arxiv.org/schemas/atom"><o:totalResults>1</o:totalResults><o:startIndex>0</o:startIndex>
 <entry><id>http://arxiv.org/abs/2401.00123v2</id><title>Tracking a moving subject</title>
 <author><name>Ada Example</name></author><published>2020-01-23</published>
 <summary>Example summary</summary><a:doi>10.5555/fixture-01</a:doi></entry></feed>'''
RIS = "TY  - JOUR\nTI  - " + TITLE + "\nAU  - Example, Ada\nPY  - 2020\nDO  - " + DOI + "\nER  - \n"


def reply(q):
    if q.source == "crossref":
        body = CROSSREF if q.mode == "doi" else {"items": [CROSSREF], "total-results": 21}
        return payload({"status": "ok", "message": body})
    if q.source == "openalex":
        return payload({"meta": {"count": 21, "page": q.page, "per_page": q.limit}, "results": [WORK]})
    if q.source == "datacite":
        return payload({"meta": {"page": q.page, "total": 0}, "data": []})
    if q.source == "openaire":
        header = {"page": {"$": q.page}, "size": {"$": q.limit}, "total": {"$": 0}}
        return payload({"response": {"header": header, "results": None}})
    if q.source == "europepmc":
        return payload(dict(request=dict(queryString=q.text, cursorMark="*", resultType="lite",
                                         pageSize=q.offset+q.limit), hitCount=0, resultList=dict(result=[])))
    if q.source == "arxiv":
        return FEED
    if q.mode in ("references", "citations"):
        edge = "citedPaper" if q.mode == "references" else "citingPaper"
        return payload({"offset": q.offset, "data": [{edge: S2}]})
    return payload({"offset": q.offset, "total": 40, "data": [S2]})


class Search(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state.json"
        self.ris = self.root / "export.ris"
        self.ris.write_text(RIS, encoding="utf-8-sig")
        state = {"schema_version": 1, "workspace_id": "fixture", "source": "synthetic",
                 "papers": {"Key": {"title": TITLE, "doi": DOI, "remote_pdf": True,
                                     "rank": 7, "screening": "include", "authors": ["Ada Example"]}}}
        search_audit.scope(state, "new-topic", False)
        self.state.write_bytes(payload(state))
        mock = patch("search_online.download", side_effect=reply)
        self.download = mock.start()
        self.addCleanup(mock.stop)

    def cli(self, *args, state=None, code=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            try:
                actual = review.main(["search", str(state or self.state), *map(str, args)]) or 0
            except SystemExit as exc:
                actual = exc.code
        self.assertEqual(actual, code, err.getvalue())
        return json.loads(out.getvalue()) if out.getvalue() else None

    def test_preview_and_cross_source_identity_do_not_touch_first_round(self):
        original = self.state.read_bytes()
        self.cli("fetch", "--query", "tracking")
        self.assertEqual(original, self.state.read_bytes())
        args = ("fetch", "--query", "tracking", "--apply")
        first = self.cli(*args)
        self.assertTrue(first["applied"])
        s = self.cli("status")
        self.assertEqual(s["baseline_keys"], ["Key"])
        self.assertEqual(s["counts"]["supplementary"], 1)
        self.assertEqual(s["counts"]["needs_review"], 1)  # arXiv preprint
        self.assertEqual(s["providers"]["Crossref"]["existing"], 1)
        self.assertEqual(s["providers"]["OpenAlex"]["existing"], 1)
        self.assertEqual(json.loads(original)["papers"]["Key"], json.loads(self.state.read_bytes())["papers"]["Key"])
        before = self.state.read_bytes()
        self.download.reset_mock()
        second = self.cli(*args)
        self.assertTrue(all(r["reused"] for r in second["results"]))
        self.assertFalse(second["applied"])
        self.download.assert_not_called()
        self.assertEqual(self.state.read_bytes(), before)

    def test_partial_and_retry_preserve_provenance_without_replaying_good_source(self):
        self.download.side_effect = [Unavailable("HTTP 429"), reply(Query("crossref", "topic"))]
        args = ("fetch", "--query", "topic", "--providers", "openalex", "crossref", "--apply")
        self.cli(*args, code=2)
        self.cli(*args, code=2)
        self.assertEqual(self.download.call_count, 2)
        self.download.side_effect = reply
        self.cli("fetch", "--query", "topic", "--providers", "openalex", "--run-id", "later", "--apply")
        s = self.cli("status")
        self.assertEqual(s["providers"]["OpenAlex"]["queries"], 2)
        self.assertEqual(s["providers"]["OpenAlex"]["unavailable"], 1)
        self.assertEqual(s["providers"]["Crossref"]["queries"], 1)
        self.assertEqual(s["checks"]["database"], "partial")

    def test_conflicting_duplicates_do_not_stop_the_next_source(self):
        self.download.side_effect = [
            payload({"results": [WORK, {**WORK, "title": "unrelated"}],
                     "meta": {"page": 1, "per_page": 10, "count": 2}}),
            reply(Query("crossref", "example"))]
        result = self.cli("fetch", "--query", "x", "--providers", "openalex", "crossref",
                          "--apply", code=2)
        self.assertEqual(result["results"][0]["event"]["outcome"], "unavailable")
        self.assertEqual(result["results"][1]["event"]["hits"][0]["matched_key"], "Key")

    def test_only_a_real_empty_response_counts_as_completed(self):
        self.download.side_effect = [b"{}", payload({"data": [], "total": 0})]
        a = self.cli("fetch", "--query", "test", "--providers", "openalex", "semantic-scholar",
                     "--apply", code=2)
        self.assertEqual([r["event"]["outcome"] for r in a["results"]], ["unavailable", "completed"])

    def test_paging_and_explicit_standalone_export(self):
        standalone = self.cli("fetch", "--query", "地面 摄影", "--providers", "crossref",
                              "--page", 3, "--limit", 7, state="-")
        event = standalone["results"][0]["event"]
        self.assertEqual(event["hits"][0]["rank"], 15)
        self.assertNotIn("fingerprint", event)
        f = self.root / "saved.json"
        f.write_bytes(payload(event))
        saved = self.cli("record", f)
        self.assertEqual(saved["hits"][0]["matched_key"], "Key")
        self.cli("fetch", "--query", "x", "--apply", state="-", code=1)

    def test_fixed_unknown_and_invalid_scopes_never_make_requests(self):
        for bad in [("--limit", 0), ("--page", -1), ("--limit", 51), ("--providers", "arxiv", "arxiv")]:
            self.cli("fetch", "--query", "x", *bad, code=1)
        self.cli("fetch", "--references", "missing", code=1)
        self.cli("fetch", "--doi", "broken", code=1)
        self.cli("scope", "fixed-list")
        original = self.state.read_bytes()
        self.cli("fetch", "--query", "x", "--apply", code=1)
        self.cli("scholar", "--query", "x", "--ris", self.ris, "--apply", code=1)
        self.assertEqual(original, self.state.read_bytes())
        self.download.assert_not_called()

    def test_scope_is_rechecked_after_network_io(self):
        def during_io(q):
            self.cli("scope", "fixed-list")
            return reply(q)
        self.download.side_effect = during_io
        self.cli("fetch", "--query", "x", "--apply", code=1)
        self.assertEqual(self.cli("status")["events"], {})

    def test_reference_edges_and_exact_doi_use_the_correct_anchor(self):
        for edge in ("citations", "references"):
            result = self.cli("fetch", "--" + edge, "Key", "--apply")
            event = result["results"][0]["event"]
            self.assertEqual((event["method"], event["anchor"], event["hits"][0]["title"]),
                             (edge, "Key", S2["title"]))
        event = self.cli("fetch", "--doi", "https://doi.org/" + DOI.upper())["results"][0]["event"]
        self.assertEqual(event["hits"][0]["citation_count"], 0)
        self.assertEqual(event["hits"][0]["matched_key"], "Key")
        self.cli("fetch", "--doi", DOI + "other", code=2)

    def test_google_link_is_pending_and_import_is_idempotent(self):
        base = ("scholar", "--query", '"a + b" 构图', "--page", 2)
        before = self.state.read_bytes()
        pending = self.cli(*base)
        self.assertEqual(pending["outcome"], "pending")
        self.assertEqual(parse_qs(urlsplit(pending["url"]).query), {"q": [base[2]], "start": ["10"]})
        self.cli(*base, "--apply", code=1)
        self.assertEqual(self.state.read_bytes(), before)
        args = (*base, "--ris", self.ris, "--rank", 14, "--apply")
        event = self.cli(*args)["results"][0]["event"]
        self.assertEqual(event["provider"], "Google Scholar")
        self.assertEqual(event["hits"][0]["rank"], 14)
        self.assertEqual(event["hits"][0]["matched_key"], "Key")
        self.assertFalse(self.cli(*args)["applied"])
        self.assertNotIn(str(self.root), self.state.read_text())
        self.download.assert_not_called()

    def test_missing_identifier_and_private_links_require_manual_resolution(self):
        self.ris.write_text("TY  - CONF\nT1  - Another title\nER  -\n")
        args = ("scholar", "--query", "example", "--ris", self.ris)
        self.cli(*args, code=1)
        for bad in ("https://a:b@example.org/", "https://example.org/?token=private", "javascript:example"):
            self.cli(*args, "--url", bad, code=1)
        self.cli(*args, "--url", "https://example.org/record/2")
        self.ris.write_text(RIS)
        self.cli(*args, "--doi", DOI + "other", code=1)
        self.ris.write_text(RIS + "TY  - CONF\n")
        self.cli(*args, code=1)

    def test_unavailable_and_true_zero_are_distinct(self):
        args = ("scholar", "--query", "x", "--apply")
        self.cli(*args, "--unavailable", "login", code=2)
        self.cli(*args, "--unavailable", "different reason", code=1)
        self.cli(*args, "--no-hits", "--run-id", "checked")
        report = self.cli("status")["providers"]["Google Scholar"]
        self.assertEqual((report["queries"], report["unavailable"], report["raw_hits"]), (2, 1, 0))
        self.download.assert_not_called()


class Sources(unittest.TestCase):
    def test_limited_credentials_and_no_redirects(self):
        with patch.dict(os.environ, OPENALEX_API_KEY="alex-test", S2_API_KEY="s2-test"):
            for source in ("openalex", "semantic-scholar", "arxiv", "crossref"):
                req = request_for(Query(source, "x & y"))
                self.assertTrue(req.full_url.startswith("https://"))
                self.assertEqual("alex-test" in req.full_url, source == "openalex")
                self.assertEqual("s2-test" in str(req.headers), source == "semantic-scholar")
                self.assertNotIn("s2-test", req.full_url)
                self.assertIsNone(NoRedirect().redirect_request(req, None, 302, "", {}, "https://example.org"))

    def test_rate_limit_message_and_cache_never_contain_credentials(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_CACHE_HOME=tmp,
                OPENALEX_API_KEY="synthetic-private-value"), patch("search_sources.build_opener") as build:
            build.return_value.open.side_effect = HTTPError("https://example.org/?key=synthetic-private-value",
                429, "synthetic-private-value", {"Retry-After": "60"}, BytesIO(b"private-body"))
            with self.assertRaisesRegex(Unavailable, "HTTP 429") as raised:
                download(Query("openalex", "unpublished topic"))
            self.assertNotIn("private", str(raised.exception))
            with self.assertRaisesRegex(Unavailable, "限流"):
                download(Query("openalex", "something else"))
            self.assertEqual(build.return_value.open.call_count, 1)
            self.assertTrue(float(next(Path(tmp).rglob("*.lock")).read_text()) > 0)

    def test_oversized_response_and_network_failure_are_sanitized(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, XDG_CACHE_HOME=tmp), \
                patch("search_sources.build_opener") as build:
            response = build.return_value.open.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"x" * (MAX_RESPONSE + 1)
            with self.assertRaisesRegex(Unavailable, "过大"):
                download(Query("crossref", "test"))
            build.return_value.open.side_effect = OSError("sensitive")
            with self.assertRaises(Unavailable) as raised:
                download(Query("arxiv", "test"))
            self.assertNotIn("sensitive", str(raised.exception))

    def test_reject_malformed_pages_and_xml_entities(self):
        for source, data in [("arxiv", b"<!DOCTYPE x><feed/>"), ("arxiv", b"<feed/>"),
                             ("arxiv", FEED.replace(b"2401.00123v2", b"error")),
                             ("semantic-scholar", b'{"error":"blocked"}'),
                             ("openalex", b'{"results":[]}'), ("crossref", b"not-json")]:
            with self.assertRaises(Unavailable):
                parse(Query(source, "text"), data)
        with self.assertRaises(Unavailable):
            parse(Query("arxiv", "x", 2), FEED)
        hit = parse(Query("arxiv", "x"), FEED)[0]
        self.assertNotIn("doi", hit)
        self.assertEqual(hit["url"], "https://arxiv.org/abs/2401.00123v2")

    def test_most_cited_and_relevance_are_separate_queries(self):
        q = Query("semantic-scholar", "abc", 2, 1, "most-cited")
        url = request_for(q).full_url
        self.assertIn("/search/bulk?", url)
        self.assertEqual(parse_qs(urlsplit(url).query)["sort"], ["citationCount:desc"])
        data = payload({"total": 2, "data": [S2, dict(S2, title="next result")]})
        hit = parse(q, data)[0]
        self.assertEqual((hit["title"], hit["rank"]), ("next result", 2))
        self.assertNotIn("/bulk", request_for(Query(q.source, q.text)).full_url)

    def test_v23_requires_new_modules_and_still_accepts_v22(self):
        files = fixture()
        pack(files, "skill", "4" * 40)
        files[PLUGIN] = encode(dict(name=NAME, version="2.3.0"))
        from releases import PROJECT_DOCS
        files.update({key: b"fixture" for key in PROJECT_DOCS.values()})
        with self.assertRaisesRegex(ValueError, "在线检索模块"):
            pack(files, "skill", "4" * 40)
        files.update({key: b"# synthetic" for key in ONLINE})
        pack(files, "skill", "4" * 40)
