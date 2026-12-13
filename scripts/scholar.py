"""Google Scholar handoff. Build a link locally and read user-exported RefMan RIS."""
import re
from urllib.parse import urlencode, urlsplit, urlunsplit

from paper_identity import doi_id, valid_doi
from search_sources import row


def link(query, page):
    args = {"q": query}
    if page > 1:
        args["start"] = 10 * (page - 1)
    return "https://scholar.google.com/scholar?" + urlencode(args)


def landing(url):
    parts = urlsplit(url)
    if (parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None
            or parts.query or parts.fragment or re.search(r"[\s\\?#]", url)):
        raise ValueError("请提供无登录信息、查询参数或片段的稳定落地页")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def records(text):
    current = None
    field = None
    for line in text.splitlines():
        if not line.strip():
            continue
        match = re.fullmatch(r"([A-Z0-9]{2})  - ?(.*)", line)
        if not match:
            if current is None or not field or not line.startswith((" ", "\t")):
                raise ValueError("请检查 RefMan RIS 行格式")
            current[field][-1] += " " + line.strip()
            continue
        field, value = match.groups()
        if field == "TY" and current is None:
            current = {"TY": [value]}
        elif current is None or field == "TY":
            raise ValueError("RefMan RIS 缺少 TY 或 ER")
        elif field == "ER":
            yield current
            current = None
        elif value.strip():
            current.setdefault(field, []).append(value.strip())
    if current is not None:
        raise ValueError("RefMan RIS 记录未结束")


def first(record, *fields):
    return next((record[k][0] for k in fields if k in record), None)


def parse_ris(path, doi=None, url=None, rank=None):
    with path.open("rb") as stream:
        data = stream.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("请按单次复核的页面拆分 RIS")
    items = list(records(data.decode("utf-8-sig")))
    if not 1 <= len(items) <= 20:
        raise ValueError("请提供本页 1 到 20 条经核对的导出题录")
    if len(items) != 1 and (doi or url or rank is not None):
        raise ValueError("手工补 DOI、网址或排名仅限单篇")
    hits = []
    for item in items:
        if len(set(item.get("DO", []))) > 1:
            raise ValueError("同一条题录含多个不同 DOI")
        token = first(item, "DO")
        if doi and token and doi_id(doi) != doi_id(token):
            raise ValueError("手工 DOI 与题录冲突")
        token = token or doi
        original = url or first(item, "UR")
        if not token and original and valid_doi(original):
            token = original
        if not token and not original:
            raise ValueError("缺少 DOI 或稳定落地页，请核对后用 --doi 或 --url 补充单篇")
        year = first(item, "PY", "Y1", "DA")
        authors = []
        for author in item.get("AU") or item.get("A1") or []:
            parts = author.split(", ")
            authors.append(" ".join(reversed(parts)) if len(parts) == 2 else author)
        hit = row(first(item, "TI", "T1"), token, None if token else landing(original),
                  authors, int(year[:4]) if year and year[:4].isdigit() else None,
                  first(item, "JO", "JF", "T2", "JA"), abstract=first(item, "AB"))
        if rank is not None:
            hit["rank"] = rank
        hits.append(hit)
    return hits
