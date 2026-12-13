#!/usr/bin/env python3
"""Record a review's recall checks and screen new candidates in its existing ledger."""

import argparse
from datetime import date
from difflib import get_close_matches
import hashlib
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import urlsplit, urlunsplit

from paper_identity import consistent_metadata, doi_id, paper_identities, text_id, valid_doi
from ledger import RANKING_FIELDS, SOURCE_FIELDS, locked_state, nonempty_text, read_json, read_state, sync_papers


METHODS = ("seed", "synonym", "references", "citations", "database")
EVENT_FIELDS = {"id", "date", "method", "provider", "query", "anchor", "note", "outcome", "hits"}
EXTERNAL_FIELDS = ("citation_count", "year", "venue", "abstract")


def scope(state, mode, reopen):
    audit = state.setdefault("search_audit", {"scope": None, "baseline_keys": list(state["papers"]), "events": {}})
    if audit["scope"] == mode:
        return
    if audit["scope"] == "fixed-list" and mode == "new-topic" and not reopen:
        raise ValueError("当前限定已有清单。仅在用户明确同意扩检后使用 --reopen")
    if mode == "fixed-list":
        audit["fixed_keys"] = list(state["papers"])
    else:
        audit.pop("fixed_keys", None)
    audit["scope"] = mode


def open_audit(state):
    audit = state.get("search_audit", {})
    if audit.get("scope") != "new-topic":
        raise ValueError("记录补查需要 new-topic 范围；限定已有清单时跳过扩检")
    return audit


def normalized_title(value):
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def external_key(row):
    """Prefer a DOI; a canonical landing URL is the fallback for a paper without one."""
    if row.get("doi") is not None:
        doi = nonempty_text(row["doi"], "doi")
        if not valid_doi(doi):
            raise ValueError("外部命中的 DOI 格式无效，请更正或只提供稳定落地页")
        identity = "doi:" + doi_id(doi)
    else:
        url = nonempty_text(row.get("url"), "无 DOI 的外部命中需要稳定的 url")
        parts = urlsplit(url.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
            raise ValueError("外部命中需要无凭据的 HTTP(S) 稳定落地页")
        identity = "url:" + urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", parts.query, ""))
    return "Ext" + hashlib.sha256(identity.encode()).hexdigest()[:20]


def external_hit(row):
    if not isinstance(row, dict):
        raise ValueError("外部命中须为题录对象")
    if row.get("remote_pdf") is not None:
        raise ValueError("外部来源无法确认 Undermind 原键的 PDF 状态，请省略 remote_pdf 或设为 null")
    count = row.get("citation_count")
    if count is not None and (type(count) is not int or count < 0):
        raise ValueError("citation_count 须为非负整数或 null")
    year = row.get("year")
    if year is not None and (type(year) is not int or year < 1):
        raise ValueError("year 须为正整数或 null")
    for field in ("venue", "abstract"):
        if row.get(field) is not None:
            nonempty_text(row[field], field)
    row = {"remote_pdf": None, **row}
    if "cite_key" not in row:
        row["cite_key"] = external_key(row)
    return row


def paper_identity(row, papers):
    """Accept exact keys/DOIs; similar titles only nominate records for human review."""
    key, title = row["cite_key"], normalized_title(row["title"])
    doi = doi_id(row.get("doi") or "")
    same_doi = [k for k, p in papers.items() if doi and doi_id(p.get("doi") or "") == doi]
    if key in papers:
        old = papers[key]
        old_doi = doi_id(old.get("doi") or "")
        if doi and old_doi and doi != old_doi:
            return "needs_review", [key, *(k for k in same_doi if k != key)], "引用键与 DOI 对应关系有冲突"
        if same_doi and not consistent_metadata([row, *(papers[k] for k in same_doi)]):
            return "needs_review", [key, *(k for k in same_doi if k != key)], "同 DOI 的题名或作者需核对"
        if not (doi and doi == old_doi) and normalized_title(old["title"]) != title:
            return "needs_review", [key], "同键题名有变，缺少相同 DOI 佐证"
        if old.get("authors") and row.get("authors") and not consistent_metadata([row, old]):
            return "needs_review", [key], "同键的作者或题名有变，请核对版本"
        return "existing", [key], ""
    if same_doi:
        if consistent_metadata([row, *(papers[k] for k in same_doi)]) and valid_doi(doi):
            primary = next((k for k in same_doi if papers[k]["screening"] == "include"), same_doi[0])
            return "existing", [primary], ""
        return "needs_review", same_doi, "同 DOI 的题名、作者或标识需核对"
    titles = {k: normalized_title(p["title"]) for k, p in papers.items()}
    similar = {title}
    if len(title) >= 24:
        similar.update(get_close_matches(title, set(titles.values()), n=4, cutoff=0.94))
    candidates = [k for k, label in titles.items() if label in similar]
    if candidates:
        return "needs_review", candidates, "另键题名相同或接近，请核对作者、年份和版本"
    return "added", [key], ""


def add_candidate(state, row):
    # Supplemental rankings and reported years belong to their own query event.
    metadata = {k: row[k] for k in SOURCE_FIELDS - RANKING_FIELDS if k in row}
    sync_papers(state, [metadata], snapshot=True)


def author_key(row):
    authors = row.get("authors")
    return text_id(", ".join(authors) if isinstance(authors, list) else authors)


def unique_hits(hits, external):
    by_key = {}
    for row in hits:
        if external:
            row = external_hit(row)
            metadata = {k: v for k, v in row.items() if k not in EXTERNAL_FIELDS}
        else:
            metadata = row
        sync_papers({"papers": {}}, [metadata], snapshot=True)
        key = row["cite_key"]
        if key not in by_key:
            by_key[key] = row.copy()
            continue
        prior = by_key[key]
        if (normalized_title(prior["title"]) != normalized_title(row["title"])
                or doi_id(prior.get("doi")) != doi_id(row.get("doi"))
                or (prior.get("authors") and row.get("authors") and author_key(prior) != author_key(row))):
            raise ValueError(f"{key}: 同一批次的题名、DOI 或作者互相矛盾，请先核实")
        # Keep the first known value when a duplicate provides details missing in the first hit.
        for field in (*EXTERNAL_FIELDS, "authors"):
            if prior.get(field) is None and row.get(field) is not None:
                prior[field] = row[field]
    return by_key.values()


def record(state, event):
    audit = open_audit(state)
    if not isinstance(event, dict) or set(event) - EVENT_FIELDS:
        raise ValueError("补查记录必须是使用规定字段的 JSON 对象")
    for field in ("id", "date", "method", "query"):
        nonempty_text(event.get(field), field)
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", event["date"]):
        raise ValueError("date 应为 YYYY-MM-DD")
    date.fromisoformat(event["date"])
    method = event["method"]
    anchor = event.get("anchor")
    if method not in METHODS:
        raise ValueError("未知的查漏方式：" + method)
    provider = event.get("provider")
    if method == "database" or "provider" in event:
        nonempty_text(provider, "provider")
        if provider != provider.strip():
            raise ValueError("provider 首尾不能带空格")
    external = provider is not None and provider.casefold() != "undermind"
    if method in ("references", "citations") and (not isinstance(anchor, str) or anchor not in state["papers"]):
        raise ValueError("引文追踪须提供已核对且存在于本台账的锚点原键 anchor")
    outcome = event.get("outcome", "completed")
    hits = event.get("hits")
    if outcome not in ("completed", "unavailable") or not isinstance(hits, list):
        raise ValueError("请提供有效的 outcome 及 hits 数组，零命中用 []")
    if outcome == "unavailable":
        nonempty_text(event.get("note"), "unavailable 需要填写 note")
        if hits:
            raise ValueError("unavailable 记录的 hits 必须为空；已取得的结果另行登记")
    event = {**event, "outcome": outcome}
    fingerprint = hashlib.sha256(json.dumps(event, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    old = audit["events"].get(event["id"])
    if old is not None:
        if old["fingerprint"] != fingerprint:
            raise ValueError("同一补查 ID 已记录不同输入；新查询或重试请使用新的事件 ID")
        return old
    results = []
    for row in unique_hits(hits, external):
        action, keys, reason = paper_identity(row, state["papers"])
        result = {**row, "action": action}
        if action == "needs_review":
            result.update(possible_keys=keys, reason=reason)
        else:
            if action == "added":
                add_candidate(state, row)
            result["matched_key"] = keys[0]
        results.append(result)
    saved = {**event, "hits": results, "raw_count": len(hits), "fingerprint": fingerprint}
    audit["events"][event["id"]] = saved
    return saved


def resolve(state, event_id, hit_key, target, reason):
    audit = open_audit(state)
    nonempty_text(reason, "reason")
    if event_id not in audit["events"]:
        raise ValueError("未知的补查 ID：" + event_id)
    matches = [hit for hit in audit["events"][event_id]["hits"] if hit["cite_key"] == hit_key]
    if len(matches) != 1:
        raise ValueError("该事件中未找到唯一对应的命中键")
    hit = matches[0]
    if hit["action"] != "needs_review":
        raise ValueError("这条命中没有待核身份")
    if target is not None:
        if target not in state["papers"]:
            raise ValueError("所选原键不在候选台账内")
        hit.update(action="existing", matched_key=target, resolution=reason)
    else:
        if hit_key in state["papers"]:
            raise ValueError("该键已占用；请按题录核对正确引用键后登记新的补查记录")
        row = {k: v for k, v in hit.items() if k in SOURCE_FIELDS}
        if row.get("doi") and any(doi_id(p.get("doi") or "") == doi_id(row["doi"]) for p in state["papers"].values()):
            raise ValueError("该 DOI 已存在；请先核对独立成果的正确 DOI")
        add_candidate(state, row)
        hit.update(action="added", matched_key=hit_key, resolution=reason)
    return hit


def check_planned_queries(questions, events):
    """Only completed, dated searches count. Blocked attempts remain in the log."""
    completed = set()
    for event in events.values():
        if event.get("outcome") != "completed":
            continue
        if event.get("method") == "database":
            nonempty_text(event.get("provider"), "系统综述数据库 provider")
        if event.get("method") not in METHODS or not isinstance(event.get("hits"), list):
            raise ValueError("系统综述缺少有效的检索方式或命中记录")
        date.fromisoformat(nonempty_text(event.get("date"), "系统综述检索日期"))
        completed.add(text_id(nonempty_text(event.get("query"), "系统综述检索式")))
    missing = [f"{q['id']} / {term}" for q in questions for term in q["queries"]
               if text_id(term) not in completed]
    if missing:
        raise ValueError("系统综述缺少已完成的检索记录，核对计划检索式与事件：" + "、".join(missing))


def status(state):
    audit = state.get("search_audit")
    papers = state["papers"]
    representative, identity = paper_identities(papers)
    if audit is None:
        return {"scope": None, "paper_identity": identity, "message": "尚未登记本次综述的检索范围"}
    events = audit["events"]
    providers = {}
    for event in events.values():
        provider = event.get("provider", "Undermind")
        summary = providers.setdefault(provider, dict(queries=0, unavailable=0, raw_hits=0,
                                                      existing=0, added=0, needs_review=0))
        summary["queries"] += 1
        summary["unavailable"] += event["outcome"] == "unavailable"
        summary["raw_hits"] += event["raw_count"]
        for hit in event["hits"]:
            summary[hit["action"]] += 1
    hits = [hit for event in events.values() for hit in event["hits"]]
    added = sorted({hit["matched_key"] for hit in hits if hit["action"] == "added"})
    baseline = set(audit["baseline_keys"])
    checks = {}
    for method in METHODS:
        outcomes = {event["outcome"] for event in events.values() if event["method"] == method}
        checks[method] = "partial" if len(outcomes) > 1 else next(iter(outcomes), "not_run")
    original_papers = {representative[key] for key in baseline}
    additional = {representative[key] for key in added} - original_papers
    included = {representative[key] for key, paper in papers.items() if paper["screening"] == "include"}
    return {**audit, "checks": checks, "providers": providers, "added_keys": added, "paper_identity": identity,
            "counts": {"original": len(original_papers), "supplementary": len(additional),
                       "supplementary_included": len(additional & included),
                       "unique_candidates": len(set(representative.values())),
                       "needs_review": sum(h["action"] == "needs_review" for h in hits) + len(identity["needs_review"])},
            "other_keys": sorted(set(state["papers"]) - baseline - set(added))}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="review.py search" if argv is not None else None,
                                     description=__doc__)
    parser.add_argument("state", type=Path, help="台账路径，独立查询或生成链接用 -")
    commands = parser.add_subparsers(dest="command", required=True)
    from search_online import add_commands, execute
    add_commands(commands)
    config = commands.add_parser("scope")
    config.add_argument("mode", choices=("new-topic", "fixed-list"))
    config.add_argument("--reopen", action="store_true", help="用户明确放开原固定范围后恢复扩检")
    commands.add_parser("status")
    commands.add_parser("record").add_argument("event", type=Path)
    resolution = commands.add_parser("resolve")
    resolution.add_argument("event_id")
    resolution.add_argument("hit_key")
    choices = resolution.add_mutually_exclusive_group(required=True)
    choices.add_argument("--same-as")
    choices.add_argument("--distinct", action="store_true")
    resolution.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command in ("fetch", "scholar"):
            result = execute(args)
        elif args.command == "status":
            result = status(read_state(args.state))
        else:
            event = read_json(args.event) if args.command == "record" else None
            with locked_state(args.state) as state:
                if args.command == "scope":
                    scope(state, args.mode, args.reopen)
                    result = status(state)
                elif args.command == "record":
                    result = record(state, event)
                else:
                    result = resolve(state, args.event_id, args.hit_key, args.same_as, args.reason)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result.get("outcome") == "incomplete":
            return 2
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    raise SystemExit(main())
