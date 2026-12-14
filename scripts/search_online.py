"""Fetch external metadata without holding a project lock during network access."""
from datetime import date
import hashlib
import json
import re
from pathlib import Path

from ledger import locked_state, nonempty_text, read_state
from paper_identity import doi_id, valid_doi
import scholar
from search_sources import DEFAULT_PROVIDERS, PROVIDERS, Query, Unavailable, download, parse


def add_commands(commands):
    fetch = commands.add_parser("fetch", help="在线查题录，默认预览，不写台账")
    mode = fetch.add_mutually_exclusive_group(required=True)
    mode.add_argument("--query", help="检索式，发送给选定来源")
    mode.add_argument("--doi", help="在 Crossref 按完整 DOI 核对题录")
    mode.add_argument("--citations", metavar="KEY", help="Semantic Scholar 查询引用本篇的论文")
    mode.add_argument("--references", metavar="KEY", help="Semantic Scholar 查询本篇参考文献")
    fetch.add_argument("--providers", choices=tuple(PROVIDERS), nargs="+", help="关键词来源，默认七库")
    fetch.add_argument("--s2-order", choices=("relevance", "citations"), default="relevance",
                       help="Semantic Scholar 默认相关性，citations 按被引数降序查关键词")
    fetch.add_argument("--limit", type=int, default=10, help="每库本页数量，1 到 50")
    google = commands.add_parser("scholar", help="生成 Google 学术链接或导入本页 RefMan 题录")
    google.add_argument("--query", required=True)
    evidence = google.add_mutually_exclusive_group()
    evidence.add_argument("--ris", type=Path, help="已有的 UTF-8 RefMan 文件")
    evidence.add_argument("--unavailable", help="如需记录受限，提供原因和续查位置")
    evidence.add_argument("--no-hits", action="store_true", help="有可核验记录证明本次查询零命中")
    google.add_argument("--date", type=date.fromisoformat, help="实际查看日期，默认今天")
    google.add_argument("--rank", type=int, help="单篇的实际来源排名")
    extra = google.add_mutually_exclusive_group()
    extra.add_argument("--doi", help="补充已核对的单篇 DOI")
    extra.add_argument("--url", help="补充已核对的单篇稳定落地页")
    for command in (fetch, google):
        command.add_argument("--page", type=int, default=1, help="页码，从 1 开始")
        command.add_argument("--run-id", default="initial", help="同一批次可续做，重新检索请换批次名")
        command.add_argument("--apply", action="store_true", help="把本次成功与受限情况写入当前课题")


def event_id(*parts):
    data = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return "online-" + hashlib.sha256(data).hexdigest()[:24]


def queries(args, state):
    if not 1 <= args.limit <= 50:
        raise ValueError("--limit 应在 1 到 50 之间")
    sources = args.providers or list(DEFAULT_PROVIDERS)
    if "scholar-api" in sources and args.limit > 20:
        raise ValueError("Google 学术接口每页上限为 20")
    if args.s2_order == "citations" and (args.query is None or "semantic-scholar" not in sources):
        raise ValueError("被引排序只适用于 Semantic Scholar 关键词查询")
    if args.query is not None:
        if "arxiv" in sources and (args.query.count('"') % 2 or not args.query.replace('"', '').strip()):
            raise ValueError("请核对 arXiv 检索词与引号")
        if len(set(sources)) != len(sources):
            raise ValueError("同一来源不能重复指定")
        text = nonempty_text(args.query, "query").strip()
        result = [Query(source, text, args.page, args.limit,
                        "most-cited" if source == "semantic-scholar" and args.s2_order == "citations"
                        else "search") for source in sources]
    else:
        if args.providers:
            raise ValueError("--providers 仅与 --query 同用")
        if args.doi is not None:
            if args.page != 1 or not valid_doi(args.doi):
                raise ValueError("按 DOI 核对须提供有效 DOI，且只能使用第 1 页")
            result = [Query("crossref", doi_id(args.doi), 1, 1, "doi")]
        else:
            mode = "citations" if args.citations is not None else "references"
            anchor = nonempty_text(getattr(args, mode), "anchor")
            doi = state["papers"].get(anchor, {}).get("doi")
            if not doi or not valid_doi(doi):
                raise ValueError("引文追踪需要已有原键及已核对的 DOI")
            result = [Query("semantic-scholar", doi_id(doi), args.page, args.limit, mode)]
    for q in result:
        if len(q.text) > 1024 or any(ord(c) < 32 for c in q.text):
            raise ValueError("请使用单行、最多 1024 字的检索式")
        if q.offset + q.limit > (1000 if q.source in ("semantic-scholar", "europepmc") else 10000):
            raise ValueError("分页超出来源支持的范围，请细化检索式")
    return result


def lookup(q, batch, anchor):
    from search_audit import unique_hits
    event = dict(date=date.today().isoformat(), method=q.mode if anchor else "database",
                 provider=PROVIDERS[q.source], query=q.text,
                 note=f"API {q.mode}, page={q.page}, limit={q.limit}, run={batch}")
    if q.source == "openaire":
        event["note"] += "，title search, metadata by OpenAIRE (CC BY), https://www.openaire.eu/"
    if q.source == "datacite" and q.mode == "search":
        event["note"] += "，限定论文、学位论文、书籍、章节、预印本和报告等文本类型"
    if anchor:
        event["anchor"] = anchor
    try:
        hits = parse(q, download(q))
        # Conflicting duplicate IDs from one API must not prevent the other lookups.
        try:
            unique_hits(hits, external=True)
        except ValueError:
            raise Unavailable("本页题录相互冲突，需核对后再导入") from None
    except Unavailable as error:
        return dict(event, hits=[], outcome="unavailable", note=event["note"] + "，" + str(error))
    return dict(event, hits=hits, outcome="completed")


def scholar_page(args):
    query = nonempty_text(args.query, "query").strip()
    if args.page > 100 or len(query) > 1024:
        raise ValueError("请缩小检索范围")
    link = scholar.link(query, args.page)
    if args.ris is None and any(v is not None for v in (args.rank, args.doi, args.url)):
        raise ValueError("补充题录字段时需要 --ris")
    if args.rank is not None and args.rank < 1:
        raise ValueError("排名应为正整数")
    if args.ris is None and args.unavailable is None and not args.no_hits:
        if args.apply:
            raise ValueError("生成链接不算完成查询，请提供 --ris、--no-hits 或 --unavailable")
        return {"url": link, "outcome": "pending", "applied": False}
    observed = args.date or date.today()
    if observed > date.today():
        raise ValueError("查询日期不能晚于今天")
    hits, outcome = [], "completed"
    if args.ris:
        hits = scholar.parse_ris(args.ris, args.doi, args.url, args.rank)
        detail = "导入已有 RefMan，仅计已核对题录"
    elif args.unavailable is not None:
        outcome = "unavailable"
        detail = nonempty_text(args.unavailable, "unavailable")
    else:
        detail = "已核实零命中"
    return dict(date=observed.isoformat(), method="database", provider="Google Scholar",
                query=query, hits=hits, outcome=outcome,
                note=f"{detail}，page={args.page}, run={args.run_id}，{link}")


def binding(state):
    return state["workspace_id"], state["source"], state["search_audit"]["baseline_keys"]


def execute(args):
    from search_audit import open_audit, record
    if args.page < 1 or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", args.run_id):
        raise ValueError("使用正整数页码和简短的字母、数字、点、横线或下划线批次名")
    standalone = args.state == Path("-")
    if standalone:
        if args.apply:
            raise ValueError("独立检索不会写入台账，请指定已开放扩检的课题")
        state, audit = {"papers": {}}, {"events": {}}
    else:
        state = read_state(args.state)
        audit = open_audit(state)
        project = binding(state)
    results = []
    if args.command == "scholar":
        imported = scholar_page(args)
        if imported["outcome"] == "pending":
            return imported
        jobs = [(event_id("scholar", args.run_id, imported["query"], args.page,
                          imported["outcome"], imported["hits"]), None, None)]
    else:
        anchor = args.citations or args.references
        jobs = [(event_id(q.source, q.text, q.mode, q.page, q.limit, args.run_id, anchor), q, anchor)
                for q in queries(args, state)]
    for key, q, anchor in jobs:
        saved = audit["events"].get(key)
        reused = saved is not None
        if reused and not q and (saved["note"] != imported["note"] or
                                 (args.date and saved["date"] != imported["date"])):
            raise ValueError("该页的说明或查看日期已变化，请另用 --run-id")
        if not reused:
            event = lookup(q, args.run_id, anchor) if q else imported
            event = {"id": key, **event}
            if standalone:
                saved = event
            elif args.apply:
                # Recheck the project and scope after I/O. Commit each source independently.
                with locked_state(args.state) as current:
                    current_audit = open_audit(current)
                    if binding(current) != project or (anchor and doi_id(
                            current["papers"].get(anchor, {}).get("doi")) != q.text):
                        raise ValueError("联网期间课题或锚点已变化，停止写入")
                    if key in current_audit["events"]:
                        saved = current_audit["events"][key]
                        reused = True
                    else:
                        saved = record(current, event)
            else:
                saved = record(state, event)
        results.append({"reused": reused, "event": saved})
    incomplete = any(r["event"]["outcome"] == "unavailable" for r in results)
    return {"applied": args.apply and any(not r["reused"] for r in results),
            "outcome": "incomplete" if incomplete else "completed", "results": results}
