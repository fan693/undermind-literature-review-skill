"""Transactional, local index of located evidence across review projects."""

from collections import defaultdict
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from ledger import nonempty_text, read_state
from review_io import check_binding, read_json
from paper_identity import doi_id, paper_identities, text_id, valid_doi
from paper_versions import edition_evidence, inventory, local_file
from pdf_archive import check_pdf_structure, file_digest


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def search_terms(value):
    """Index values, not JSON field names. Keep Chinese phrases searchable."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return " ".join(search_terms(item) for item in value)
    return text_id(str(value)) if value is not None else ""


def project_records(project, state):
    claims, relations = defaultdict(list), defaultdict(list)
    synthesis_path = project / "synthesis.json"
    if synthesis_path.exists():
        from synthesis import check_comparisons, validate_sources

        synthesis = read_json(synthesis_path)
        checked = validate_sources(state, synthesis, project)
        comparisons = project / "experiments.json"
        check_comparisons(state, project, checked, read_json(comparisons) if comparisons.exists() else None)
        for claim in checked.values():
            for key in dict.fromkeys(source["cite_key"] for source in claim["sources"]):
                claims[key].append(claim)
        for relation in synthesis.get("relations", []):
            for key in (relation["from"], relation["to"]):
                relations[key].append(relation)

    for key, paper in state["papers"].items():
        if paper.get("screening") != "include":
            continue
        view = inventory(paper, project, hash_legacy=True)
        selected = view["cited_version"]
        versions = view["versions"]
        if selected and selected not in versions:
            raise ValueError(f"{key} 的主引版本 {selected} 不存在")
        evidence = []
        # Keep located readings of earlier editions when switching to an unread version.
        for identifier in sorted(versions, key=lambda v: v != selected):
            locator = versions[identifier].get("locator", "")
            level = edition_evidence(paper, view, identifier)
            if level in ("fulltext", "abstract") and locator and locator.strip():
                evidence.append({"version_id": identifier, "basis": level, "locator": locator,
                                 "note": paper.get("note", "") if identifier == selected else ""})
        for claim in claims[key]:
            for source in claim["sources"]:
                if source["cite_key"] == key:
                    evidence.append({**source, "claim_id": claim["id"]})
        if not evidence:
            continue
        for version in versions.values():
            if version.get("local_path"):
                version["local_path"] = str(local_file(project, version["local_path"]).resolve())
        yield {"cite_key": key, "title": nonempty_text(paper.get("title"), f"{key}.title"),
               "authors": paper.get("authors"), "doi": paper.get("doi"), "url": paper.get("url"),
               **view, "evidence": evidence, "claims": claims[key], "relations": relations[key]}


def prepare_database(db):
    # One active revision per project and native key. Earlier revisions keep
    # their own project metadata and remain available for an offline audit.
    db.execute("""CREATE TABLE IF NOT EXISTS review_records (
        project TEXT NOT NULL, cite_key TEXT NOT NULL, revision TEXT NOT NULL,
        active INTEGER NOT NULL, doi TEXT NOT NULL, terms TEXT NOT NULL,
        payload TEXT NOT NULL, PRIMARY KEY (project, cite_key, revision)
    )""")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS review_active_key
                  ON review_records(project, cite_key) WHERE active = 1""")
    db.execute("""CREATE INDEX IF NOT EXISTS review_active_doi
                  ON review_records(doi) WHERE active = 1""")


def sync(project: Path, database: Path) -> dict:
    """Replace one project's active view atomically, retaining prior revisions."""
    project = project.expanduser().resolve()
    database = database.expanduser()
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database, timeout=30)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        state = read_state(project / "state.json")
        plan = project / "review.json"
        review = read_json(plan) if plan.exists() else {}
        check_binding(review, state)
        project_id = nonempty_text(review.get("id", state["source"]), "review.id")
        identity = encode([state["workspace_id"], state["source"], project_id])
        context = {"project_id": project_id, "question": review.get("question", ""),
                   "workspace_id": state["workspace_id"], "source": state["source"],
                   "project_path": str(project)}
        prepare_database(db)
        previous = dict(db.execute("""SELECT cite_key, revision FROM review_records
                                      WHERE project = ? AND active = 1""", (identity,)))
        retire = """UPDATE review_records SET active = 0
                    WHERE project = ? AND cite_key = ? AND active = 1"""
        # An existing ledger gets a UUID on first init. Retire its old source-based
        # identity only when the stored path points to this same research directory.
        legacy = encode([state["workspace_id"], state["source"], state["source"]])
        migrated = 0
        if identity != legacy:
            old_rows = db.execute("""SELECT cite_key, payload FROM review_records
                                     WHERE project = ? AND active = 1""", (legacy,))
            old_keys = [key for key, payload in old_rows if json.loads(payload)["project_path"] == str(project)]
            db.executemany(retire, ((legacy, key) for key in old_keys))
            migrated = len(old_keys)
        indexed = changed = 0
        for item in project_records(project, state):
            key = item["cite_key"]
            indexed += 1
            payload = encode({**context, **item})
            revision = hashlib.sha256(payload.encode()).hexdigest()
            if previous.pop(key, None) == revision:
                continue
            db.execute(retire, (identity, key))
            terms = search_terms([context, item, list(item["versions"])])
            db.execute("""INSERT INTO review_records(project, cite_key, revision, active, doi, terms, payload)
                          VALUES (?, ?, ?, 1, ?, ?, ?)
                          ON CONFLICT(project, cite_key, revision) DO UPDATE SET active = 1""",
                       (identity, key, revision, doi_id(item["doi"]), terms, payload))
            changed += 1
        db.executemany(retire, ((identity, key) for key in previous))
    return {"project_id": project_id, "indexed": indexed, "changed": changed,
            "retired": len(previous) + migrated, "skipped": len(state["papers"]) - indexed}


def file_status(version, digests):
    path = version.get("local_path")
    if not path:
        return "no_local_file"
    if not version.get("sha256"):
        return "unverified"
    try:
        if not Path(path).is_file():
            return "missing"
        if version.get("format") == "pdf":
            check_pdf_structure(Path(path))
        if path not in digests:
            digests[path] = file_digest(Path(path))
    except (ValueError, OSError):
        return "unreadable"
    return "verified" if digests[path] == version["sha256"].lower() else "changed"


def find(database: Path, query: str) -> list:
    """Search active records, considering all DOI siblings before merging hits."""
    term = text_id(nonempty_text(query, "query"))
    if valid_doi(term):
        condition, term = "doi = ?", doi_id(term)
    else:
        condition = "instr(terms, ?) > 0"
    uri = database.expanduser().resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        rows = db.execute(f"""
            WITH matches AS (SELECT rowid, doi FROM review_records WHERE active = 1 AND {condition})
            SELECT payload, rowid IN (SELECT rowid FROM matches) FROM review_records
            WHERE active = 1 AND (rowid IN (SELECT rowid FROM matches)
                                OR doi IN (SELECT doi FROM matches WHERE doi <> ''))
            ORDER BY project, cite_key
        """, (term,)).fetchall()
    records = {i: json.loads(payload) for i, (payload, _) in enumerate(rows)}
    representative, audit = paper_identities(records)
    pending = {i for issue in audit["needs_review"] for i in issue["keys"]}
    groups = dict.fromkeys(representative[i] for i, (_, matched) in enumerate(rows) if matched)
    results, digests = [], {}
    for primary in groups:
        paper = records[primary]
        aliases = audit["aliases"].get(primary, [primary])
        members = [records[i] for i in aliases]
        for member in members:
            for version in member["versions"].values():
                version["file_status"] = file_status(version, digests)
        results.append({"doi": doi_id(paper["doi"]), "title": paper["title"],
                        "needs_review": primary in pending, "records": members})
    return results
