"""Deterministic pre-publication checks. Semantic assessment remains a separate review."""
from collections import defaultdict
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote

from paper_identity import doi_id, valid_doi

GUIDE = Path(__file__).resolve().parents[1] / "references" / "formal-review.md"
SECTIONS = {
    "intro": ("问题的提出", "问题的提出|引言|绪论|研究背景|研究问题|前言"),
    "method": ("来源与方法", "文献来源|检索|选文|筛选|分析方法|研究方法|综述方法|资料与|文献范围|资料来源|材料与方法|^方法$"),
    "discussion": ("讨论与评述", "讨论|评述|评析|局限|限制|展望|反思|争议|证据边界"),
    "conclusion": ("结论", "结论|结语|小结与展望|总结|结论性意见"),
}
PLACEHOLDER = re.compile(r"\b(?:TODO|TBD)\b|待填写|待补写|此处填写")
CITATION = re.compile("\ue000([0-9]+)\ue001")


def scaffold():
    example = re.search(r"^```markdown\n(.+?)^```$", GUIDE.read_text(encoding="utf-8"), re.S | re.M)
    if not example:
        raise ValueError("独立综述模板缺失，请核对安装清单")
    return example[1]


def normal(text):
    return "".join(ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum())


def sections(blocks, overrides):
    headings = [(i, tag, re.sub(r"^[\d.、\s]+", "", text)) for i, (tag, text) in enumerate(blocks)
                if tag in {"h2", "h3", "h4"}]
    found = set()
    for i, heading, title in headings:
        for tag, text in blocks[i + 1:]:
            if tag in ("h1", "h2", "h3", "h4") and tag <= heading:
                break
            if tag == "p" and CITATION.sub("", text).strip() and title:
                if title in overrides:
                    found.add(overrides[title])
                else:
                    role = next((key for key, (_, pattern) in SECTIONS.items() if re.search(pattern, title)), "theme")
                    found.add(role)
                break
    return [label for key, (label, _) in SECTIONS.items() if key not in found] + (
        [] if "theme" in found else ["主题综合"])


def body_keys(parsed, standard):
    if not standard or not any(n.tag in ("h2", "h3", "h4") for n in parsed.body):
        # A custom manuscript may use an unnumbered opening or no abstract.
        return {parsed.keys[int(n)-1] for node in parsed.body if node.tag in ("p", "table", "ul", "ol", "blockquote")
                and not re.match(r"^(?:摘\s*要|abstract\b|关\s*键\s*词|key\s*words?\b)", node.text_content().strip(), re.I)
                for n in CITATION.findall(node.text_content())}
    keys = set()
    started = False
    for node in parsed.body:
        if node.tag in ("h2", "h3", "h4"):
            started = True
        if started and node.tag in ("p", "table", "ul", "ol", "blockquote"):
            keys.update(parsed.keys[int(n) - 1] for n in CITATION.findall(node.text_content()))
    return keys


def structural(blocks, spec):
    out = []
    if not any(tag == "h1" and text for tag, text in blocks):
        out.append("文章题名")
    start = next((i for i, (tag, _) in enumerate(blocks) if tag in ("h2", "h3", "h4")), len(blocks))
    front = [v for tag, v in blocks[:start] if tag == "p"]
    for label, pattern in (("中文摘要", r"摘\s*要"), ("中文关键词", r"关\s*键\s*[词字]"),
                           ("英文摘要", r"abstract\b"), ("英文关键词", r"key\s*words?\b")):
        if not any(re.match(pattern + r"[\s:：]*[^\s:：]", line, re.I) for line in front):
            out.append(label)
    if not any(re.match(r"^(?!abstract\b|key\s*words?\b)[A-Za-z0-9]", line, re.I)
               and re.search("[a-zA-Z]{2,}", line) for line in front):
        out.append("英文题名")
    return out + sections(blocks, spec.get("section_roles", {}))


def formal_check(spec, parsed, representative, papers=None):
    standard = spec["template"] == "standard"
    cited = body_keys(parsed, standard) if papers is not None else set(parsed.keys)
    blockers, warnings = [], []
    identities = {k: representative[k] for k in parsed.keys}
    if papers is not None:
        groups = defaultdict(list)
        for key in parsed.keys:
            groups[normal(papers[key]["title"])].append(key)
        for group in groups.values():
            if len(group) < 2:
                continue
            known = {doi_id(papers[k].get("doi")) for k in group if valid_doi(papers[k].get("doi"))}
            # Never rewrite the ledger. Resolve possible versions before counting both.
            if len(known) != len(group):
                # A documented distinction needs separate, stable evidence for every paper.
                reasons = spec.get("distinct_works", {})
                urls = {p.get("url") or p.get("source_url") for p in (papers[k] for k in group)}
                if (len(urls) == len(group) and all(str(u).startswith("https://") for u in urls)
                        and len({identities[k] for k in group}) == len(group)
                        and all(isinstance(reasons.get(k), str) and reasons[k].strip() for k in group)):
                    continue
                if len(set(identities[k] for k in group)) == 1:
                    blockers.append("同一文献使用多个书目键 " + ", ".join(group))
                else:
                    blockers.append("核对同题文献的作者、年份和版本 " + ", ".join(group))
                for key in group:
                    identities[key] = group[0]
        if set(parsed.keys) - cited:
            blockers.append("仅在摘要或标题出现的引文 " + ", ".join(sorted(set(parsed.keys) - cited)))
        for key, entry in zip(parsed.keys, parsed.entries):
            paper = papers[key]
            title = normal(paper["title"])
            text = entry.text_content()
            if title and title not in normal(text):
                blockers.append(f"{key} 书目题名与台账不符")
            doi = doi_id(paper.get("doi"))
            targets = [unquote(x) for x in entry.xpath(".//a/@href")]
            found = {x.casefold().rstrip(".,。，") for x in re.findall(
                r"10\.\d{4,9}/[^\s<>，。]+", " ".join([text, *targets]))}
            if doi and any(x != doi and x.rstrip(")") != doi for x in found):
                blockers.append(f"{key} 书目 DOI 与台账不符")
            if doi and not found:
                warnings.append(f"{key} 书目缺 DOI")
            year = paper.get("year")
            if year and str(year) not in re.findall(r"(?<!\d)(?:1[5-9]|20|21)\d{2}(?!\d)", text):
                blockers.append(f"{key} 书目年份与台账不符")
            authors = paper.get("authors")
            if authors:
                name = (authors[0] if isinstance(authors, list) else authors).split(",")[0].split()
                if name and any(len(normal(token)) >= 2 for token in name) and not any(
                        normal(token) in normal(text) for token in name if len(normal(token)) >= 2):
                    blockers.append(f"{key} 待核首位作者及译名")
    unique = len({identities[k] for k in cited})
    if unique < spec["min_references"]:
        blockers.append(f"去重后实引 {unique} 篇，至少需要 {spec['min_references']} 篇")
    blocks = [(node.tag, node.text_content().strip()) for node in parsed.body if isinstance(node.tag, str)]
    hints = re.findall("〈[^〈〉]+〉", scaffold())
    if any(PLACEHOLDER.search(text) or any(hint in text for hint in hints) for _, text in blocks):
        blockers.append("未替换的模板提示")
    if standard:
        blockers.extend(structural(blocks, spec))
    return {**spec, "unique_cited": unique, "blockers": blockers, "warnings": warnings}
