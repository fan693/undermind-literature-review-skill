"""Resolve reviewed claims to their original references and the editions actually read."""

from collections import defaultdict
import re
import unicodedata

from experiment_evidence import build_report, mapping
from ledger import nonempty_text
from paper_versions import edition_evidence, inventory, local_file
from pdf_archive import file_digest, poppler

MARKER = re.compile(r"\{\{claim:([\w.-]+)\}\}")
# Flag likely measurements. Dates, section numbers and model names require editorial review.
MEASUREMENT = re.compile(r"(?<![a-zA-Z0-9.])[-+−]?\d+(?:\.\d+%?|%)")
BASIS = {"fulltext", "abstract", "excerpt"}


def records(data, name):
    rows = data.get(name)
    if not isinstance(rows, list) or not rows:
        raise ValueError(f"{name} 需为非空数组")
    return [mapping(item, f"{name}[{i}]") for i, item in enumerate(rows)]


def by_id(data, name):
    items = {}
    for row in records(data, name):
        key = nonempty_text(row.get("id"), name + ".id")
        if not re.fullmatch(r"[\w.-]+", key) or key in items:
            raise ValueError(f"{name} 编号无效或重复：{key}")
        items[key] = row
    return items


def compact(text):
    normalized = " ".join(unicodedata.normalize("NFKC", text).split())
    return re.sub(r"(?<=\d) (?=[%°])", "", normalized)


def contains(text, value):
    # A substring inside a different measurement (e.g. 7.62% in 37.62%) is not a match.
    pattern = r"(?<![\d.−+\-])" + re.escape(compact(value)) + r"(?!\d|\.\d|%)"
    return re.search(pattern, compact(text)) is not None


def check_page(source, version, project, cache):
    page = source["page"]
    key = source["cite_key"]
    if type(page) is not int or page < 1 or version.get("format") != "pdf" or not version.get("local_path"):
        raise ValueError(f"{key} 需提供本地 PDF 及正确的 PDF 页序")
    path = local_file(project, version["local_path"]).resolve()
    if (path, page) not in cache:
        cache[path, page] = poppler("pdftotext", "-layout", "-f", str(page), "-l", str(page), str(path), "-")
    excerpt = nonempty_text(source.get("excerpt"), f"{key}.excerpt")
    literal = " ".join(unicodedata.normalize("NFKC", excerpt).split())
    body = " ".join(unicodedata.normalize("NFKC", cache[path, page]).split())
    pattern = re.escape(literal)
    if literal[0].isdigit():
        pattern = r"(?<![\d.−+\-])" + pattern
    if literal[-1].isdigit():
        pattern += r"(?!\d|\.\d|%)"
    if not re.search(pattern, body):
        raise ValueError(f"{key} 第 {page} 页找不到指定原文，核对版本、页序和文字层")


def validate_source(source, papers, project, cache):
    key = nonempty_text(source.get("cite_key"), "cite_key")
    paper = papers.get(key)
    if not paper or paper.get("screening") != "include":
        raise ValueError(f"来源 {key} 未纳入本项目")
    edition = nonempty_text(source.get("version_id"), f"{key}.version_id")
    view = inventory(paper, project)
    if edition not in view["versions"]:
        raise ValueError(f"{key} 缺少版本 {edition}")
    nonempty_text(source.get("locator"), f"{key}.locator")
    if source.get("role") not in ("support", "limit", "contradict"):
        raise ValueError(f"{key} 需指明支持、限定或相反证据")
    basis = nonempty_text(source.get("basis"), f"{key}.basis")
    if basis not in BASIS:
        raise ValueError(f"{key} 阅读依据无效")
    version = view["versions"][edition]
    if version.get("format") == "pdf" and version.get("local_path") and version.get("sha256"):
        path = local_file(project, version["local_path"]).resolve()
        if path not in cache:
            cache[path] = file_digest(path)
        if version["sha256"].lower() != cache[path]:
            raise ValueError(f"{key} / {edition} 本地文件 SHA-256 不符，需重新核对版本")
    if basis == "excerpt":
        nonempty_text(source.get("excerpt"), f"{key}.excerpt")
    elif edition != view["cited_version"] or edition_evidence(paper, view, edition) not in (basis, "fulltext"):
        raise ValueError(f"{key} {edition} 超出此版已核读范围，补证请标 excerpt 并保留原文")
    values = source.get("values", [])
    if "page" in source:
        check_page(source, version, project, cache)
    elif values and version.get("format") == "pdf" and version.get("local_path"):
        nonempty_text(source.get("manual_reason"), f"{key} 本地数值证据请给出 page，或记录人工核对原因 manual_reason")
    if not isinstance(values, list):
        raise ValueError(f"{key}.values 应为字符串数组")
    for value in values:
        nonempty_text(value, f"{key}.values")
        if not contains(nonempty_text(source.get("excerpt"), f"{key}.excerpt"), value):
            raise ValueError(f"{key} 原文摘录没有对应数值 {value}")
    return values


def validate_sources(state, data, project):
    """Check each assertion independently. Text agreement alone cannot prove an inference."""
    claims = by_id(mapping(data, "synthesis"), "claims")
    cache = {}
    for cid, claim in claims.items():
        text = nonempty_text(claim.get("text"), f"{cid}.text")
        nonempty_text(claim.get("limits"), f"{cid}.limits")
        nonempty_text(claim.get("question_id"), f"{cid}.question_id")
        if claim.get("kind", "result") not in ("result", "description"):
            raise ValueError(f"{cid} 的 kind 应为 result 或 description")
        if "{{" in text or "\n" in text:
            raise ValueError(f"{cid} 请写单段论断，引用由来源自动生成")
        sources = records(claim, "sources")
        supported = set()
        for source in sources:
            values = validate_source(source, state["papers"], project, cache)
            for value in values:
                if not contains(text, value):
                    raise ValueError(f"{cid} 论断没有对应数值 {value}")
                supported.add(compact(value))
            if source["basis"] == "abstract" and "摘要" not in text:
                raise ValueError(f"{cid} 须在正文说明据摘要")
        if not any(s["role"] == "support" for s in sources):
            raise ValueError(f"{cid} 缺少支持该论断的来源")
        for number in MEASUREMENT.findall(unicodedata.normalize("NFKC", text)):
            if not any(contains(value, number) for value in supported):
                raise ValueError(f"{cid} 的 {number} 未绑定到原文数值")
    relations = data.get("relations", [])
    if not isinstance(relations, list):
        raise ValueError("relations 应为数组")
    for item in relations:
        mapping(item, "relation")
        for field in ("from", "to", "kind", "note"):
            nonempty_text(item.get(field), f"relation.{field}")
        if item["from"] == item["to"] or any(state["papers"].get(item[k], {}).get("screening") != "include"
                                              for k in ("from", "to")):
            raise ValueError("文献关系需连接两篇已纳入的文献")
    return claims


def compile_draft(draft, claims):
    """Bind a prose span and its citations together so edits cannot drift between files."""
    used = set()

    def expand(match):
        cid = match[1]
        if cid not in claims:
            raise ValueError(f"未登记的论断 {cid}")
        used.add(cid)
        claim = claims[cid]
        keys = dict.fromkeys(source["cite_key"] for source in claim["sources"])
        return claim["text"] + "{{cite:" + ",".join(keys) + "}}"

    prose = MARKER.sub("", draft)
    if "{{" in prose or "}}" in prose:
        raise ValueError("V2 草稿仅使用 {{claim:编号}}，核对遗漏的论断或旧引文")
    for line in prose.splitlines():
        if line.lstrip().startswith("#"):
            continue
        measurement = MEASUREMENT.search(unicodedata.normalize("NFKC", line))
        if measurement:
            raise ValueError(f"请将正文数值 {measurement[0]} 放入可核对的论断")
    clean = MARKER.sub(expand, draft)
    if not used:
        raise ValueError("草稿缺少 {{claim:编号}}")
    return clean, used


def check_comparisons(state, project, claims, experiments):
    """Link numerical results to one specific comparison and source version."""
    results = defaultdict(list)
    if experiments is not None:
        report = build_report(experiments, state["papers"], project)
        for row in report["comparisons"]:
            for src in row["sources"]:
                results[row["claim_id"], src["cite_key"], src["version_id"]].append(row["result"])
    external = []
    for cid, claim in claims.items():
        for source in claim["sources"]:
            key = source["cite_key"]
            if "page" not in source:
                external.append(f"{cid} / {key} / {source['locator']}")
            for value in source.get("values", []):
                if claim.get("kind") == "description":
                    continue
                recorded = results[cid, key, source["version_id"]]
                if not any(contains(result, value) for result in recorded):
                    raise ValueError(f"{cid} / {key} 实验对照缺少对应版本和结果 {value}")
    return external
