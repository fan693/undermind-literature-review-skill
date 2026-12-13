"""Cross-project alias conflicts, recovery and file identity in the local index."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from catalogue import find, sync


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def paper(**updates):
    return {**dict(title="Dance and Framing", authors=["R. Wang"], doi="10.5555/DANCE",
                   screening="include", evidence="fulltext", version="会议版",
                   locator="表 2", note="偏好率 37.62%"), **updates}


class Catalogue(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.db = self.base / "local catalogue.sqlite"

    def project(self, workspace, **papers):
        directory = self.base / workspace
        directory.mkdir(exist_ok=True)
        write(directory / "state.json", dict(schema_version=1, workspace_id=workspace,
                                             source="keys:同名项目", papers=papers))
        return directory

    def test_cross_workspace_aliases_and_conflicts(self):
        first = self.project("a", A=paper())
        second = self.project("b", A=paper(doi="https://doi.org/10.5555/dance", note="第二课题"))
        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(sync, [first, second], [self.db, self.db]))
        self.assertEqual([entry["indexed"] for entry in results], [1, 1])
        hits = find(self.db, "doi:10.5555/dance")
        self.assertEqual(len(hits), 1)
        self.assertFalse(hits[0]["needs_review"])
        self.assertEqual([r["workspace_id"] for r in hits[0]["records"]], ["a", "b"])
        self.assertEqual(find(self.db, "第二课题"), hits)
        sync(self.project("c", A=paper(authors=["Different Author"])), self.db)
        hits = find(self.db, "10.5555/dance")
        self.assertEqual(len(hits), 3)
        self.assertTrue(all(x["needs_review"] for x in hits))
        self.assertEqual(len(find(self.db, "第二课题")), 1)

    def test_incremental_refresh_and_rollback(self):
        original = self.project("a", A=paper(), B=paper(doi=None))
        other = self.project("b", A=paper(doi=None, note="另一课题"))
        sync(original, self.db)
        sync(other, self.db)
        self.assertEqual(sync(original, self.db)["changed"], 0)
        invalid = self.project("a", A=paper(note="新结果"), B=paper(title=" "))
        with self.assertRaises(ValueError):
            sync(invalid, self.db)
        self.assertEqual(len(find(self.db, "37.62%")), 2)
        self.assertEqual(find(self.db, "新结果"), [])
        update = self.project("a", A=paper(note="新结果"), B=paper(screening="exclude"))
        stats = sync(update, self.db)
        self.assertEqual((stats["changed"], stats["retired"]), (1, 1))
        self.assertEqual(find(self.db, "37.62%"), [])
        self.assertEqual(len(find(self.db, "另一课题")), 1)
        self.assertEqual(len(find(self.db, "新结果")), 1)
        sync(self.project("a", A=paper(), B=paper(doi=None)), self.db)
        self.assertEqual(len(find(self.db, "37.62%")), 2)

    def test_initializing_an_indexed_ledger_only_retires_its_own_legacy_identity(self):
        original = self.project("a", A=paper(), B=paper(doi=None, note="旧记录"))
        sync(original, self.db)
        other = self.base / "independent"
        other.mkdir()
        write(other / "state.json", dict(schema_version=1, workspace_id="a", source="keys:同名项目",
                                         papers={"A": paper()}))
        write(other / "review.json", dict(id="second"))
        self.assertEqual(sync(other, self.db)["retired"], 0)
        self.assertEqual(len(find(self.db, "旧记录")), 1)
        write(original / "review.json", dict(id="first"))
        self.project("a", A=paper())
        self.assertEqual(sync(original, self.db)["retired"], 2)
        self.assertEqual(sync(original, self.db)["retired"], 0)
        self.assertEqual(find(self.db, "旧记录"), [])
        records = find(self.db, "10.5555/dance")[0]["records"]
        self.assertCountEqual([record["project_id"] for record in records], ["first", "second"])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM review_records WHERE active = 0").fetchone()[0], 2)

    def test_filter_unlocated_records_and_recheck_local_hash(self):
        project = self.project("a", A=paper(local_pdf="file.pdf"), B=paper(screening="candidate"),
                               C=paper(evidence="metadata"), D=paper(locator=""),
                               E=paper(doi=None, evidence="abstract", locator="摘要"))
        local = project / "file.pdf"
        local.write_bytes(b"%PDF-1.4\n%%EOF")
        before = (project / "state.json").read_bytes()
        digest = hashlib.sha256(local.read_bytes()).hexdigest()
        self.assertEqual(sync(project, self.db)["indexed"], 2)
        self.assertEqual((project / "state.json").read_bytes(), before)
        self.assertEqual(find(self.db, "摘要")[0]["records"][0]["evidence"][0]["basis"], "abstract")

        def lookup():
            return find(self.db, digest)[0]["records"][0]["versions"]["legacy"]

        self.assertEqual(lookup()["local_path"], str(local))
        self.assertEqual(lookup()["file_status"], "verified")
        local.write_bytes(b"%PDF-1.4\nchanged\n%%EOF")
        self.assertEqual(lookup()["file_status"], "changed")
        local.unlink()
        self.assertEqual(lookup()["file_status"], "missing")
        self.assertEqual(find(self.db, "%' OR TRUE --"), [])

    def test_read_only_lookup_does_not_create_a_database(self):
        with self.assertRaises(sqlite3.OperationalError):
            find(self.db, "topic")
        self.assertFalse(self.db.exists())

    def test_retrieve_claim_context_and_reject_invalid_source_revision(self):
        project = self.project("a", A=paper(), B=paper(doi=None, title="Motion"))
        write(project / "review.json", dict(id="one", question="怎样拍摄舞者？"))
        source = dict(cite_key="A", version_id="legacy", locator="表 2", basis="fulltext", role="support")
        claim = dict(id="C1", text="关联准确度有提升", question_id="Q1", limits="只核过单组", sources=[source])
        relation = {"from": "A", "to": "B", "kind": "contrast", "note": "场景对照"}
        data = dict(claims=[claim], relations=[relation])
        write(project / "synthesis.json", data)
        sync(project, self.db)
        record = find(self.db, "关联准确度")[0]["records"][0]
        self.assertEqual(record["project_id"], "one")
        self.assertEqual(record["claims"], [claim])
        self.assertEqual(record["relations"], [relation])
        self.assertEqual(record["evidence"][-1], dict(source, claim_id="C1"))
        self.assertEqual(len(find(self.db, "场景对照")), 2)
        source["version_id"] = "unknown"
        write(project / "synthesis.json", data)
        with self.assertRaises(ValueError):
            sync(project, self.db)
        self.assertEqual(find(self.db, "关联准确度")[0]["records"][0], record)
        source.update(version_id="legacy", values=["2.0%"], excerpt="提升 2.0%")
        claim["text"] = "关联准确度提升 2.0%"
        write(project / "synthesis.json", data)
        with self.assertRaisesRegex(ValueError, "实验对照"):
            sync(project, self.db)
        self.assertEqual(find(self.db, "关联准确度")[0]["records"][0], record)


if __name__ == "__main__":
    unittest.main()
