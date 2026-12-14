"""Execute a bounded review plan. Only metadata is sent to bibliographic providers."""
from argparse import Namespace
from collections import Counter
from dataclasses import replace
from datetime import date
from email.errors import MessageError
from itertools import islice
import os
from pathlib import Path
import re
import time

from ledger import read_state, state_lock, write_state
from paper_identity import doi_id, text_id, valid_doi
from review_io import check_binding, read_json
from search_audit import scope, open_audit, record, resolve, unique_hits
from search_online import binding, event_id, lookup, queries
from search_sources import DEFAULT_PROVIDERS, PROVIDERS, SCHOLAR_ENV, LANGUAGES
from scholar import alert_event


def add_command(commands):
    cmd = commands.add_parser("discover", help="按计划自动查库、补查、追引并逐项保存")
    cmd.add_argument("project", type=Path)
    cmd.add_argument("--apply", action="store_true", help="执行联网和合账，缺省只列计划")
    cmd.add_argument("--local", action="store_true", help="仅无平台绑定的新项目可建独立本地台账")
    cmd.add_argument("--providers", nargs="+", choices=tuple(PROVIDERS))
    cmd.add_argument("--scholar-alerts", type=Path,
                     help="仅导入明确授权给本课题的 Google 学术提醒 .eml 目录，不访问邮箱或结果页")
    cmd.add_argument("--run-id", default="initial")
    cmd.add_argument("--pages", type=int, default=1)
    cmd.add_argument("--limit", type=int, default=20)
    cmd.add_argument("--seeds", type=int, default=2, help="选前 N 篇已纳入的 DOI 论文追引，0 禁用")
    cmd.add_argument("--verify-dois", action="store_true", help="通过 Crossref 逐条补核纳入组 DOI")


def jobs(plan, state, args):
    if not (1 <= args.pages <= 5 and 0 <= args.seeds <= 10 and 1 <= args.limit <= 50):
        raise ValueError("每个检索式限 1–5 页、每页 1–50 条、0–10 篇种子")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", args.run_id):
        raise ValueError("无效批次名")
    providers = args.providers or [*DEFAULT_PROVIDERS, *(["scholar-api"] if os.getenv(SCHOLAR_ENV) else [])]
    terms = []
    for question in plan["questions"]:
        entries = question.get("queries")
        if not isinstance(entries, list):
            raise ValueError("检索式须为数组")
        for term in entries or [question["text"]]:
            if not isinstance(term, str) or not term.strip():
                raise ValueError("检索式须为非空文本")
            if term.strip() not in terms:
                terms.append(term.strip())
    if not terms:
        raise ValueError("研究计划缺少检索式")
    batch = []
    def add(anchor=None, **opts):
        values = dict(query=None, doi=None, references=None, citations=None, providers=None,
                      s2_order="relevance", page=1, limit=args.limit)
        for q in queries(Namespace(**{**values, **opts}), state):
            batch.append((q, anchor))
            if len(batch) > 300:
                raise ValueError("单批最多 300 个请求，请拆分检索计划")
    for term in terms:
        for page in range(1, args.pages + 1):
            add(query=term, providers=providers, page=page)
    selected = {}
    for key, paper in state["papers"].items():
        if paper["screening"] == "include" and valid_doi(paper.get("doi")):
            selected.setdefault(doi_id(paper["doi"]), key)
    if args.verify_dois and "crossref" not in providers:
        raise ValueError("核对 DOI 须选用 crossref")
    for i, (doi, key) in enumerate(selected.items()):
        if args.verify_dois:
            add(doi=doi)
        if i < args.seeds and "semantic-scholar" in providers:
            add(key, references=key)
            add(key, citations=key)
    return batch


def compatible_authors(left, right):
    """Only tolerate omitted Latin middle initials. Preserve full names and ordering."""
    if not isinstance(left, list) or not isinstance(right, list) or not left or len(left) != len(right):
        return False
    for a, b in zip(left, right):
        if text_id(a) == text_id(b):
            continue
        short, long = sorted((text_id(a).split(), text_id(b).split()), key=len)
        if not (len(short) == 2 and len(long) > 2 and short == [long[0], long[-1]]
                and all(len(x) > 1 for x in short)
                and all(re.fullmatch(r"[a-z]\.?", s) for s in long[1:-1])):
            return False
    return True


def reconcile(state, event):
    """Make a conservative, logged link without changing any original metadata."""
    for hit in event["hits"]:
        if hit["action"] != "needs_review" or len(hit["possible_keys"]) != 1:
            continue
        target = hit["possible_keys"][0]
        old = state["papers"][target]
        if (valid_doi(hit.get("doi")) and doi_id(old.get("doi")) == doi_id(hit["doi"])
                and text_id(old["title"]) == text_id(hit["title"])
                and (not old.get("year") or not hit.get("year") or old["year"] == hit["year"])
                and compatible_authors(old.get("authors"), hit.get("authors"))):
            resolve(state, event["id"], hit["cite_key"], target,
                    "DOI 与题名相同，年份无冲突，作者顺序及姓名一致，仅中间名首字母省略")


def discover(args):
    directory = args.project.expanduser().resolve()
    source, path = directory / "review.json", directory / "state.json"
    if source.is_symlink() or path.is_symlink():
        raise ValueError("请使用项目内的计划和台账")
    plan = read_json(source)
    if not isinstance(plan, dict) or not isinstance(plan.get("id"), str) or plan.get("selection") not in ("purposeful", "systematic") or plan.get("offline"):
        raise ValueError("固定清单、离线项目或未确认的范围不能扩检")
    if not isinstance(plan.get("questions"), list) or not all(
            isinstance(x, dict) and x.get("text") for x in plan["questions"]):
        raise ValueError("请先补充研究问题")
    fresh = not path.exists()
    if fresh:
        if not args.local or any(k in plan for k in ("source", "workspace_id")):
            raise ValueError("先导入原始首轮台账。没有平台绑定的独立课题可用 --local")
        state = dict(schema_version=1, workspace_id="local", source="keys:" + plan["id"], papers={})
        scope(state, "new-topic", False)
    else:
        state = read_state(path)
        check_binding(plan, state)
        open_audit(state)
    batch = jobs(plan, state, args)
    folder = getattr(args, "scholar_alerts", None)
    alerts = []
    if folder is not None:
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("需要本课题专用的提醒目录")
        alerts = list(islice((p for p in folder.iterdir() if p.suffix.lower() == ".eml"), 101))
        if len(alerts) > 100:
            raise ValueError("每批最多 100 封提醒")
    result = {"outcome": "preview", "alert_files": len(alerts), "run_id": args.run_id, "requests": len(batch),
              "providers": dict(Counter(q.source for q, _ in batch)),
              "scholar_api_configured": bool(os.getenv(SCHOLAR_ENV))}
    if not args.apply:
        return {**result, "plan": [vars(q) for q, _ in batch]}
    initial = binding(state)

    def verify(current, anchor, q):
        open_audit(current)
        if read_json(source) != plan or binding(current) != initial:
            raise ValueError("检索期间计划或课题发生变化，保留已完成的来源")
        if q.mode == "doi" and not any(p.get("screening") == "include" and doi_id(p.get("doi")) == q.text
                                       for p in current["papers"].values()):
            raise ValueError("待核 DOI 已变化")
        if anchor:
            row = current["papers"].get(anchor, {})
            if row.get("screening") != "include" or doi_id(row.get("doi")) != q.text:
                raise ValueError("追引种子发生变化，停止本批次")

    if fresh:
        with state_lock(path):
            if path.exists() or read_json(source) != plan:
                raise ValueError("台账或计划发生变化，停止建账")
            write_state(path, state)

    reports = []
    def one(q, anchor, retry):
        nonlocal state
        key = event_id(q.source, q.text, q.mode, q.page, q.limit, args.run_id, anchor)
        if retry:
            key = event_id(key, "retry-1")
        if read_json(source) != plan:
            raise ValueError("课题计划发生变化")
        state = read_state(path)
        verify(state, anchor, q)
        saved = state["search_audit"]["events"].get(key)
        reused = saved is not None
        if not reused:
            event = dict(lookup(q, args.run_id, anchor), id=key)
            # No lock held during network I/O. Never overwrite another writer's decision.
            with state_lock(path):
                state = read_state(path)
                verify(state, anchor, q)
                saved = state["search_audit"]["events"].get(key)
                if saved is None:
                    saved = record(state, event)
                    reconcile(state, saved)
                    write_state(path, state)
                else:
                    reused = True
        reports.append(dict(id=key, source=q.source, page=q.page, mode=q.mode,
                            retry=retry, reused=reused, outcome=saved["outcome"],
                            hits=saved["raw_count"], note=saved["note"],
                            resolved=sum("resolution" in hit for hit in saved["hits"])))
        return saved

    # Isolate individual malformed messages. Never persist paths or request a search with email text.
    incomplete_alerts = []
    for index, path_alert in enumerate(sorted(alerts), 1):
        try:
            event, skipped = alert_event(path_alert, "本课题已订阅的新增文献", date.today())
            unique_hits(event["hits"], external=True)
        except (LookupError, ValueError, OSError, MessageError, RecursionError, AssertionError):
            incomplete_alerts.append(index)
            continue
        key = event_id("scholar-alerts", event["hits"])
        with state_lock(path):
            current = read_state(path)
            open_audit(current)
            if read_json(source) != plan or binding(current) != initial:
                raise ValueError("导入提醒时计划或课题发生变化")
            saved = current["search_audit"]["events"].get(key)
            reused = saved is not None
            if not reused:
                saved = record(current, dict(event, id=key))
                write_state(path, current)
            state = current
        reports.append(dict(id=key, source="scholar-alerts", mode="alert", reused=reused,
                            outcome=saved["outcome"], hits=saved["raw_count"], skipped=skipped))
        if skipped:
            incomplete_alerts.append(index)
    pending = []
    for q, anchor in batch:
        event = one(q, anchor, False)
        if event["outcome"] == "unavailable":
            pending.append((q, anchor, event))
    remaining = []
    # Share one cooldown budget across all transient failures, including multi-page plans.
    deadline = time.monotonic() + 65
    for q, anchor, event in pending:
        # Delay transient retries until other providers have completed. Rate limits still apply.
        if (q.mode == "doi" and "HTTP 404" in event["note"]
                and (not args.providers or "datacite" in args.providers)):
            event = one(replace(q, source="datacite"), anchor, True)
        elif q.source != "scholar-api" and not re.search(r"HTTP (401|403|404)", event["note"]):
            retry = replace(q, mode="most-cited") if q.source == "semantic-scholar" and q.mode == "search" else q
            token = event_id(retry.source, retry.text, retry.mode, retry.page, retry.limit, args.run_id, anchor)
            if event_id(token, "retry-1") not in state["search_audit"]["events"] and "限流" in event["note"]:
                cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "undermind-literature-review"
                try:
                    with (cache / (("openalex" if q.source in LANGUAGES else q.source) + ".lock")).open("rb") as handle:
                        wait = float(handle.read(64)) - time.time()
                    if 0 < wait <= deadline - time.monotonic():
                        time.sleep(wait)
                except (OSError, ValueError):
                    pass  # download() enforces the provider's original limit in all cases.
            event = one(retry, anchor, True)
        if event["outcome"] != "completed":
            remaining.append(event["id"])
    conflicts = [dict(event=e["id"], key=h["cite_key"], candidates=h.get("possible_keys"))
                 for e in state["search_audit"]["events"].values()
                 for h in e["hits"] if h["action"] == "needs_review"]
    api = [e for e in reports if e["source"] == "scholar-api"]
    history = ("unqueried" if not api else "incomplete" if any(
        e["outcome"] != "completed" for e in api) else "queried")
    return {**result, "outcome": "incomplete" if remaining or incomplete_alerts else "completed",
            "scholar_search": history, "incomplete_alerts": incomplete_alerts,
            "events": reports, "unavailable": remaining, "needs_review": conflicts,
            "candidate_keys": [k for k, p in state["papers"].items() if p["screening"] == "candidate"],
            "fulltext_queue": [k for k, p in state["papers"].items()
                               if p["screening"] == "include" and p.get("evidence") != "fulltext"]}
