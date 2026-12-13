"""Shared evidence, manuscript and editorial checks for original and relocated projects."""

from hashlib import sha256
import json
import re

from experiment_evidence import mapping
from ledger import nonempty_text, read_state
from paper_identity import paper_identities
from paper_versions import inventory, local_file
from pdf_archive import file_digest
from review_io import check_binding, read_json as load
import search_audit
from synthesis import by_id, check_comparisons, compile_draft, contains, validate_sources

PURPOSES = ("chapter", "review", "rd")
SELECTIONS = ("purposeful", "fixed", "systematic")
FILES = ("review.json", "state.json", "matrix.md", "references.json", "synthesis.json",
         "experiments.json", "draft.md", "search_results.json")


def questions_for(plan):
    mapping(plan, "review.json")
    if plan.get("schema_version") != 2 or plan.get("purpose") not in PURPOSES or plan.get("selection") not in SELECTIONS:
        raise ValueError("核对计划版本、文体 purpose 和选文方式 selection")
    for key in ("id", "question", "scope", "inclusion", "exclusion"):
        nonempty_text(plan.get(key), f"review.{key}")
    if "formal_review" in plan:
        spec = mapping(plan["formal_review"], "formal_review")
        if plan["purpose"] != "review" or spec.get("template") not in ("standard", "custom"):
            raise ValueError("formal_review 仅适用于独立综述，template 须为 standard 或 custom")
        minimum = spec.get("min_references")
        if type(minimum) is not int or minimum < 0:
            raise ValueError("formal_review.min_references 须为非负整数")
    questions = by_id(plan, "questions")
    for qid, item in questions.items():
        nonempty_text(item.get("text"), qid)
        queries = item.get("queries")
        if not isinstance(queries, list) or (not queries and plan["selection"] != "fixed"):
            raise ValueError(f"{qid} 需列出检索策略 queries，固定清单可留空数组")
        for query in queries:
            nonempty_text(query, f"{qid}.queries")
    return questions


def validate_screening(plan, state):
    papers = state["papers"]
    check_binding(plan, state)
    included = {k for k, p in papers.items() if p["screening"] == "include"}
    if not included:
        raise ValueError("尚无纳入文献")
    for key, row in papers.items():
        if row["screening"] != "candidate":
            nonempty_text(row.get("reason"), f"{key}.reason")
    representative, identity = paper_identities(papers)
    if any(included.intersection(issue["keys"]) for issue in identity["needs_review"]):
        raise ValueError("纳入论文存在待核题录或相反的纳排决定")
    pending = sum(p["screening"] == "candidate" for p in papers.values())
    report = search_audit.status(state)
    if plan["selection"] == "systematic":
        if pending or report.get("counts", {}).get("needs_review") or report.get("scope") != "new-topic":
            raise ValueError("系统综述须使用 new-topic，完成全部筛选并解决身份冲突")
        search_audit.check_planned_queries(plan["questions"], report["events"])
    if plan["selection"] == "fixed" and report.get("scope") != "fixed-list":
        raise ValueError("固定清单须在台账中使用 fixed-list 范围")
    return included, representative, pending


def pdf_fingerprints(paper, project, cache):
    """Use actual file contents without changing stored hashes or V2 digest encoding."""
    result = {}
    for identifier, edition in inventory(paper, project)["versions"].items():
        if edition.get("format") != "pdf":
            continue
        recorded = edition.get("sha256")
        digest = recorded
        if edition.get("local_path"):
            path = local_file(project, edition["local_path"])
            if path.is_file():
                if path not in cache:
                    cache[path] = file_digest(path)
                if not recorded or recorded.lower() != cache[path]:
                    digest = cache[path]
        if digest:
            result[identifier] = digest
    return result


def fingerprint(project):
    """Tie an editorial decision to these inputs. Relocating archived PDFs is harmless."""
    digest = sha256()
    cache = {}
    for name in FILES:
        path = project / name
        if not path.exists():
            continue
        if name.endswith(".json"):
            data = read_state(path) if name == "state.json" else load(path)
            if name == "state.json":
                for paper in data["papers"].values():
                    if paper.get("screening") == "include":
                        paper["_pdf_digests"] = pdf_fingerprints(paper, project, cache)
                    paper.pop("local_pdf", None)
                    for version in paper.get("versions", {}).values():
                        version.pop("local_path", None)
            raw = json.dumps(data, sort_keys=True, ensure_ascii=False).encode()
        else:
            raw = path.read_bytes()
        digest.update(name.encode() + sha256(raw).digest())
    return digest.hexdigest()


def formal_check(spec, parsed, representative):
    """Check rendered structure and cited identities. Editorial judgments stay in the audit."""
    unique = len({representative[key] for key in parsed.keys})
    minimum = spec["min_references"]
    blockers = []
    if unique < minimum:
        blockers.append(f"去重后实引 {unique} 篇，至少需要 {minimum} 篇")
    if spec["template"] == "standard":
        blocks = [(node.tag, node.text_content().strip()) for node in parsed.body if isinstance(node.tag, str)]
        if not any(tag == "h1" and text for tag, text in blocks):
            blockers.append("文章题名")
        sections = [(i, text) for i, (tag, text) in enumerate(blocks) if tag in ("h2", "h3", "h4")]
        start = sections[0][0] if sections else len(blocks)
        front = [text for tag, text in blocks[:start] if tag == "p"]
        for label, pattern in (("中文摘要", r"摘\s*要"), ("中文关键词", r"关\s*键\s*[词字]"),
                               ("英文摘要", r"abstract\b"), ("英文关键词", r"key\s*words?\b")):
            if not any(re.match(pattern + r"[\s:：]*\w", line, re.I) for line in front):
                blockers.append(label)
        # Check only broad section functions. Exact topics, numbering and order are up to the author.
        titles = []
        for i, title in sections:
            for tag, text in blocks[i+1:]:
                if tag in ("h1", "h2", "h3", "h4") and tag <= blocks[i][0]:
                    break
                if tag == "p" and text:
                    titles.append(title)
                    break
        for label, pattern in (("来源与方法", "来源|检索|选文|筛选|方法|资料范围|文献范围"),
                               ("讨论与评述", "讨论|评述|评析|局限|限制|展望|反思"),
                               ("结论", "结论|结语|小结与展望|总结")):
            if not any(re.search(pattern, title) for title in titles):
                blockers.append(label)
    return {**spec, "unique_cited": unique, "blockers": blockers}


def audit_status(project, digest, used, plan=None):
    path = project / "review-audit.json"
    if not path.exists():
        return "missing"
    audit = mapping(load(path), "review-audit.json")
    if audit.get("digest") != digest:
        return "stale"
    if audit.get("decision") != "pass":
        return "revise"
    nonempty_text(audit.get("reviewer"), "reviewer")
    claims = audit.get("checked_claims")
    if (not isinstance(claims, list) or not claims or len(claims) != len(used)
            or not all(isinstance(c, str) for c in claims) or set(claims) != used):
        raise ValueError("独立审读的论断清单与稿件不符")
    assessment = mapping(audit.get("assessment"), "assessment")
    for aspect in ("synthesis", "evidence", "gap"):
        nonempty_text(assessment.get(aspect), aspect)
    if plan and "formal_review" in plan:
        for aspect in ("methods", "presentation"):
            text = assessment.get(aspect)
            if not isinstance(text, str) or not text.strip():
                return "revise"
    if audit.get("unresolved") != []:
        return "revise"
    return "pass"


def check(project):
    from manuscript import parse_manuscript

    digest = fingerprint(project)
    plan = load(project / "review.json")
    questions = questions_for(plan)
    state = read_state(project / "state.json")
    included, representative, pending = validate_screening(plan, state)
    data = load(project / "synthesis.json")
    claims = validate_sources(state, data, project)
    draft = (project / "draft.md").read_text(encoding="utf-8-sig")
    manuscript, used = compile_draft(draft, claims)
    coverage = {qid: [] for qid in questions}
    for cid, item in claims.items():
        qid = item["question_id"]
        if qid not in questions:
            raise ValueError(f"{cid} 未绑定研究计划中的子问题")
        if cid in used:
            coverage[qid].append(cid)
    references = load(project / "references.json")
    matrix = (project / "matrix.md").read_text(encoding="utf-8-sig")
    parsed = parse_manuscript(manuscript, references, matrix)
    keys, rows = parsed.keys, parsed.rows
    unselected = set(rows) - included
    if unselected:
        raise ValueError(f"矩阵包含未纳入的键：{sorted(unselected)}")
    covered = {representative[k] for k in rows}
    missing = {k for k in included if representative[k] not in covered}
    if missing or set(keys) - set(rows):
        raise ValueError(f"矩阵缺少纳入文献或实际引文：{sorted(missing | (set(keys) - set(rows)))}")
    for key, row in rows.items():
        if sum(bool(x.strip()) for x in row.values()) < 4:
            raise ValueError(f"{key} 需在矩阵保留方法、发现与原文依据")
    for cid in used:
        for source in claims[cid]["sources"]:
            key = source["cite_key"]
            for value in source.get("values", []):
                if not any(contains(cell, value) for cell in rows[key].values()):
                    raise ValueError(f"{key} 矩阵找不到 {cid} 的数值 {value}")
    counts_to_review = []
    for match in re.finditer(r"(?:纳入|选取|选用|引用|共计|共)\s*([0-9]+)\s*篇(?:代表性)?(?:研究|论文|文献)", draft):
        expected = len(keys) if match.group().startswith("引用") else len({representative[k] for k in included})
        if int(match[1]) != expected:
            counts_to_review.append(match.group())
    experiments = project / "experiments.json"
    external = check_comparisons(state, project, claims, load(experiments) if experiments.exists() else None)
    if fingerprint(project) != digest:
        raise ValueError("核验期间输入已更新，请重跑 check")
    result = {"digest": digest, "audit": audit_status(project, digest, used, plan), "coverage": coverage,
              "unanswered": [key for key, ids in coverage.items() if not ids],
              "claims": sorted(used), "cited": keys, "pending_candidates": pending,
              "counts_to_review": counts_to_review,
              "needs_source_review": external, "relations": len(data.get("relations", []))}
    if "formal_review" in plan:
        result["formal_review"] = formal_check(plan["formal_review"], parsed, representative)
    return result, manuscript
