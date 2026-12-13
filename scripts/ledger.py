#!/usr/bin/env python3
"""Track one Undermind review in a local JSON file (Linux, Python 3.8+)."""

import argparse
import fcntl
import json
import math
import os
from pathlib import Path
import stat
import sys
import tempfile
import uuid
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy

import paper_versions
from review_io import check_binding, read_json
from paper_identity import doi_id, paper_identities, valid_doi
from pdf_archive import check_pdf_structure, project_directory


CHOICES = {
    "screening": ("candidate", "include", "exclude"),
    "upload_rights": ("unknown", "permitted", "local_only"),
    "upload": ("none", "pending", "verified", "blocked"),
    "evidence": paper_versions.EVIDENCE,
}
TEXT_FIELDS = {"reason", "local_pdf", "source_url", "version", "rights_basis", "locator", "note"}
RANKING_FIELDS = {"rank", "year", "relevance"}
SOURCE_FIELDS = {"cite_key", "title", "remote_pdf", "doi", "url", "authors"} | RANKING_FIELDS


def nonempty_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")
    return value


def read_state(path):
    state = read_json(path)
    if not isinstance(state, dict) or state.get("schema_version") != 1:
        raise ValueError(f"unsupported ledger format: {path}")
    if not isinstance(state.get("papers"), dict):
        raise ValueError(f"invalid paper collection: {path}")
    nonempty_text(state.get("workspace_id"), "workspace_id")
    nonempty_text(state.get("source"), "source")
    return state


def write_state(path, state):
    temporary = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=f".{path.name}.", delete=False
    )
    try:
        with temporary as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary.name, path)
    finally:
        if os.path.exists(temporary.name):
            os.unlink(temporary.name)


def sync_papers(state, rows, snapshot):
    if not isinstance(rows, list):
        raise ValueError("input must be a JSON array of paper records")
    papers = state["papers"]
    audit = state.get("search_audit", {})
    baseline = set(audit.get("baseline_keys", ()))
    fixed_keys = set(audit["fixed_keys"]) if audit.get("scope") == "fixed-list" else None
    known_dois = {key: doi_id(paper["doi"]) for key, paper in papers.items() if paper.get("doi")}
    for position, row in enumerate(rows, start=1):
        if not isinstance(row, dict) or set(row) - SOURCE_FIELDS:
            raise ValueError(f"record {position} has an invalid format or unexpected fields")
        key = nonempty_text(row.get("cite_key"), f"record {position}: cite_key")
        if key != key.strip():
            raise ValueError(f"record {position}: cite_key has surrounding whitespace")
        if fixed_keys is not None and key not in fixed_keys:
            raise ValueError(f"{key}: 固定清单仅允许更新已列入的键")
        title = nonempty_text(row.get("title"), f"{key}: title")
        if "remote_pdf" not in row or (row["remote_pdf"] is not None and type(row["remote_pdf"]) is not bool):
            raise ValueError(f"{key}: remote_pdf must be true, false, or null")
        metadata = {"title": title, "remote_pdf": row["remote_pdf"]}
        for field in ("doi", "url"):
            if row.get(field) is not None:
                value = nonempty_text(row[field], f"{key}: {field}")
                if field == "doi":
                    normalized = doi_id(value)
                    if known_dois.setdefault(key, normalized) != normalized:
                        raise ValueError(f"{key}: conflicting DOIs; verify the paper in this workspace")
                metadata[field] = value
        if row.get("authors") is not None:
            authors = row["authors"]
            if isinstance(authors, list):
                if not authors:
                    raise ValueError(f"{key}: empty authors list")
                metadata["authors"] = [nonempty_text(name, f"{key}: author") for name in authors]
            else:
                metadata["authors"] = nonempty_text(authors, f"{key}: authors")
        for field in ("rank", "year"):
            value = row.get(field)
            if value is not None:
                if type(value) is not int or value < 1:
                    raise ValueError(f"{key}: {field} must be a positive integer")
                metadata[field] = value
        relevance = row.get("relevance")
        if relevance is not None:
            if type(relevance) is not int and not (type(relevance) is float and math.isfinite(relevance)):
                raise ValueError(f"{key}: relevance must be a finite number")
            metadata["relevance"] = relevance
        if snapshot and key in papers:
            continue
        paper = papers.setdefault(key, {field: values[0] for field, values in CHOICES.items()})
        if key in baseline:
            # Metadata refreshes must not replace a frozen first-round observation.
            for field in RANKING_FIELDS:
                if field in paper:
                    metadata.pop(field, None)
        paper.update(metadata)


def screen_papers(state, decisions, revise=False, *, legacy=False):
    """Validate the whole batch before applying any decisions, including on retries."""
    if not isinstance(decisions, list) or not decisions:
        raise ValueError("筛选输入须是非空 JSON 数组")
    papers = state["papers"]
    seen = set()
    changes = {}
    for index, row in enumerate(decisions, start=1):
        if not isinstance(row, dict) or set(row) != {"cite_key", "screening", "reason"}:
            raise ValueError(f"筛选第 {index} 条须含且仅含 cite_key, screening, reason")
        key = nonempty_text(row["cite_key"], f"record {index}: cite_key")
        if key not in papers:
            raise ValueError(f"unknown cite_key: {key}")
        if key in seen:
            raise ValueError(f"{key}: 同一批次重复筛选")
        seen.add(key)
        decision = row["screening"]
        if decision not in CHOICES["screening"]:
            raise ValueError(f"{key}: screening 应为 candidate、include 或 exclude")
        paper = papers[key]
        previous = paper["screening"], (paper.get("reason") or "").strip()
        # Old single-key commands allowed provisional decisions without a reason.
        provisional = legacy and not previous[1] and row["reason"] is None
        reason = "" if provisional else nonempty_text(row["reason"], f"{key}: reason").strip()
        if previous == (decision, reason):
            continue
        filling_reason = previous == (decision, "")
        if previous != ("candidate", "") and not (revise or provisional or filling_reason):
            raise ValueError(f"{key}: 已有筛选决定或理由，核对后用 --revise 修订")
        changes[key] = (decision, reason)

    for key, (decision, reason) in changes.items():
        paper = papers[key]
        if paper["screening"] != "candidate" or paper.get("reason"):
            paper.setdefault("screening_history", []).append({
                "screening": paper["screening"], "reason": paper.get("reason", "")
            })
        paper.update(screening=decision, reason=reason)
    return {"changed": len(changes), "unchanged": len(decisions) - len(changes)}


def update_paper(state, key, assignments, directory=Path("."), *, revise=False):
    if key not in state["papers"]:
        raise ValueError(f"unknown cite_key: {key}")
    paper = state["papers"][key]
    updates = {}
    for assignment in assignments:
        field, separator, value = assignment.partition("=")
        if not separator or field not in TEXT_FIELDS and field not in CHOICES:
            raise ValueError(f"expected a supported FIELD=VALUE assignment: {assignment}")
        if field in CHOICES and value not in CHOICES[field]:
            raise ValueError(f"{field} must be one of {', '.join(CHOICES[field])}")
        updates[field] = value
    # Commit the single-key edit only once every assignment has validated.
    edited = deepcopy(paper)
    if "screening" in updates or "reason" in updates:
        decision = updates.pop("screening", paper["screening"])
        reason = updates.pop("reason", None)
        if reason is None and decision == paper["screening"]:
            reason = paper.get("reason") or None
        row = {"cite_key": key, "screening": decision, "reason": reason}
        screen_papers({"papers": {key: edited}}, [row], revise, legacy=True)
    edited.update(updates)
    paper_versions.update_selected_fields(edited, paper, directory, updates)
    paper.update(edited)


def recorded_counts(papers, fields):
    pdf_states = {True: "available", False: "missing", None: "unknown"}
    counts = Counter(pdf_states[paper.get("remote_pdf")] for paper in papers)
    summary = {"remote_pdf": {label: counts[label] for label in pdf_states.values()}}
    for field in fields:
        counts = Counter(paper.get(field, CHOICES[field][0]) for paper in papers)
        summary[field] = {value: counts[value] for value in CHOICES[field]}
    return summary


def local_pdf_status(directory, recorded_path):
    if not recorded_path:
        return "unrecorded"
    try:
        path = directory / Path(recorded_path).expanduser()
        attributes = path.stat()
        if not stat.S_ISREG(attributes.st_mode) or attributes.st_size == 0:
            return "unavailable"
        check_pdf_structure(path)
    except (OSError, RuntimeError, ValueError):
        return "unavailable"
    return "present"


def included_status(papers, directory, representative=None):
    if representative is None:
        representative, _ = paper_identities(papers)
    included = {key: paper for key, paper in papers.items() if paper["screening"] == "include"}
    groups = defaultdict(list)
    for key in included:
        groups[representative[key]].append(key)
    summary = recorded_counts(included.values(), ("upload", "upload_rights"))
    evidence_levels = CHOICES["evidence"]
    evidence_by_paper = {primary: max((paper_versions.work_evidence(included[k]) for k in keys),
                                      key=evidence_levels.index)
                         for primary, keys in groups.items()}
    levels = Counter(evidence_by_paper.values())
    summary["evidence"] = {level: levels[level] for level in evidence_levels}
    summary["record_count"] = len(included)
    total = len(groups)
    read = summary["evidence"]["fulltext"]
    summary["fulltext_coverage"] = {
        "numerator": read, "denominator": total, "percent": round(100 * read / total, 2) if total else None,
    }
    summary["total"] = total
    # Reading and file availability are work-level. Rights and upload workflow stay with the platform key.
    summary["remote_pdf"] = {"available": 0, "missing": 0, "unknown": 0}
    for keys in groups.values():
        values = [included[k].get("remote_pdf") for k in keys]
        remote_status = "available" if True in values else ("unknown" if None in values else "missing")
        summary["remote_pdf"][remote_status] += 1
    local = {"present": 0, "unavailable": 0, "unrecorded": 0}
    gaps = {"fulltext_unread": [], "local_pdf_absent": [], "remote_pdf_missing": [], "remote_pdf_unknown": []}
    needs_review = []
    figure_table_gaps = {}
    verified_and_available = set()
    file_states = defaultdict(list)
    for key, paper in included.items():
        issues = []
        view = paper_versions.inventory(paper, directory)
        paths = {v["local_path"] for v in view["versions"].values() if v.get("format") == "pdf" and v.get("local_path")}
        if paper.get("local_pdf"):
            paths.add(paper["local_pdf"])
        path_states = {p: local_pdf_status(directory, p) for p in paths}
        local_status = "present" if "present" in path_states.values() else ("unavailable" if paths else "unrecorded")
        pending = {k: g for k, g in view["figure_table_gaps"].items() if g["status"] == "pending"}
        if pending:
            figure_table_gaps[key] = pending
        file_states[representative[key]].append(local_status)
        if "unavailable" in path_states.values():
            issues.append("recorded_file_unavailable")
        remote = paper.get("remote_pdf")
        if remote is not True:
            availability = "unknown" if remote is None else "missing"
            gaps["remote_pdf_" + availability].append(key)
            if paper.get("upload") == "verified":
                issues.append("verified_upload_remote_" + availability)
        elif paper.get("upload") == "verified":
            verified_and_available.add(representative[key])
        if issues:
            needs_review.append({"cite_key": key, "issues": issues})
    for primary, statuses in file_states.items():
        group_status = "present" if "present" in statuses else ("unavailable" if "unavailable" in statuses else "unrecorded")
        local[group_status] += 1
        if group_status != "present":
            gaps["local_pdf_absent"].append(primary)
        if evidence_by_paper[primary] != "fulltext":
            gaps["fulltext_unread"].append(primary)
    summary.update(local_pdf=local, gaps=gaps, figure_table_gaps=figure_table_gaps, needs_review=needs_review,
                   verified_uploads_available=len(verified_and_available))
    return summary


def print_status(state, directory=Path(".")):
    papers = state["papers"]
    summary = {"workspace_id": state["workspace_id"], "source": state["source"], "total": len(papers)}
    summary.update(recorded_counts(papers.values(), CHOICES))
    representative, summary["paper_identity"] = paper_identities(papers)
    summary["included"] = included_status(papers, directory, representative)
    included_keys = {key for key, paper in papers.items() if paper["screening"] == "include"}
    summary["included"]["identity_needs_review"] = [
        issue for issue in summary["paper_identity"]["needs_review"] if included_keys.intersection(issue["keys"])]
    print(json.dumps(summary, ensure_ascii=False, indent=2))


@contextmanager
def state_lock(path):
    with path.with_name(path.name + ".lock").open("a") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        yield


@contextmanager
def locked_state(path):
    """Read under the shared writer lock; commit only after a successful operation."""
    path = Path(path).resolve()
    with state_lock(path):
        state = read_state(path)
        yield state
        write_state(path, state)


def run(args):
    path = args.state.resolve()
    if args.command == "pdf-dir":
        print(project_directory(read_state(path), path.parent))
        return
    if args.command == "status":
        print_status(read_state(path), path.parent)
        return
    if args.command == "screen":
        decisions = read_json(args.decisions)
        with locked_state(path) as state:
            result = screen_papers(state, decisions, args.revise)
        print(json.dumps(result))
        return

    if args.command == "versions":
        state = read_state(path)
        if args.cite_key not in state["papers"]:
            raise ValueError(f"unknown cite_key: {args.cite_key}")
        record = paper_versions.inventory(state["papers"][args.cite_key], path.parent)
        print(json.dumps({"cite_key": args.cite_key, **record}, ensure_ascii=False, indent=2))
        return

    if args.command != "sync":
        result = None
        with locked_state(path) as state:
            if args.cite_key not in state["papers"]:
                raise ValueError(f"unknown cite_key: {args.cite_key}")
            if args.command == "correct-doi":
                paper = state["papers"][args.cite_key]
                before, after = doi_id(args.old_doi), doi_id(args.new_doi)
                if not before or not valid_doi(after) or before == after or doi_id(paper.get("doi")) != before:
                    raise ValueError("请核对原键、台账当前 DOI 及经核实的新 DOI")
                note = nonempty_text(args.reason, "reason")
                paper.setdefault("doi_corrections", []).append({"from": paper["doi"], "to": after, "reason": note})
                paper["doi"] = after
            elif args.command == "update":
                update_paper(state, args.cite_key, args.assignments, path.parent, revise=args.revise)
            else:
                folder = None
                if args.command == "version-add" and args.local_path and args.format == "pdf":
                    folder = project_directory(state, path.parent)
                result = paper_versions.apply_command(state["papers"][args.cite_key], path.parent, args,
                                                      archive_folder=folder)
        if result is not None:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    workspace = str(uuid.UUID(args.workspace))
    source = nonempty_text(args.source, "source")
    if args.input.resolve() == path:
        raise ValueError("the input page and the ledger must be separate files")
    rows = read_json(args.input)
    path.parent.mkdir(parents=True, exist_ok=True)
    with state_lock(path):
        if path.exists():
            state = read_state(path)
            if (workspace, source) != (state["workspace_id"], state["source"]):
                raise ValueError("workspace or source differs from the existing ledger")
        else:
            state = {"schema_version": 1, "workspace_id": workspace, "source": source, "papers": {}}
        plan = path.with_name("review.json")
        if path.name == "state.json" and plan.exists():
            check_binding(read_json(plan), state)
        sync_papers(state, rows, args.snapshot)
        write_state(path, state)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="review.py ledger" if argv is not None else None,
                                     description=__doc__)
    parser.add_argument("state", type=Path, metavar="STATE.json")
    commands = parser.add_subparsers(dest="command", required=True)
    sync = commands.add_parser("sync", help="merge a JSON page of Undermind records")
    sync.add_argument("--workspace", required=True, metavar="UUID")
    sync.add_argument("--source", required=True, help="exact workspace search or folder path")
    sync.add_argument("--input", required=True, type=Path, metavar="FILE.json")
    sync.add_argument("--snapshot", action="store_true",
                      help="import a saved page by adding missing cite keys only; preserve existing records")
    screen = commands.add_parser("screen", help="批量登记逐篇纳排决定和理由")
    screen.add_argument("decisions", type=Path, metavar="DECISIONS.json")
    screen.add_argument("--revise", action="store_true", help="允许修订已有决定，保留原决定及理由")
    update = commands.add_parser("update", help="edit progress fields for one exact cite key")
    update.add_argument("cite_key", metavar="CITE_KEY")
    update.add_argument("--set", dest="assignments", action="extend", nargs="+", required=True, metavar="FIELD=VALUE")
    update.add_argument("--revise", action="store_true", help="修订既有筛选决定或理由并保留历史")
    correct = commands.add_parser("correct-doi", help="按原键更正已核实的 DOI，保留原值和核对依据")
    correct.add_argument("cite_key")
    correct.add_argument("--from", dest="old_doi", required=True)
    correct.add_argument("--to", dest="new_doi", required=True)
    correct.add_argument("--reason", required=True)
    commands.add_parser("status", help="report counts for all records and full-text coverage, files and gaps for included papers")
    commands.add_parser("pdf-dir", help="只读显示本课题在文献库中的归档目录")
    paper_versions.configure_cli(commands)
    try:
        run(parser.parse_args(argv))
    except (OSError, ValueError) as exc:
        parser.exit(1, f"ledger: {exc}\n")


if __name__ == "__main__":
    main()
