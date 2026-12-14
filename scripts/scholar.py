"""Google Scholar links, existing RefMan files and opt-in local alert messages."""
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


# Alert messages are untrusted input. Read headings only, never navigate a link.
def alert_hit(title, href):
    from urllib.parse import parse_qs, unquote
    from paper_identity import sensitive_url

    parts = urlsplit(href)
    if parts.scheme == "https" and parts.hostname in ("scholar.google.com", "www.google.com",
                                                       "google.com") and parts.path in ("/scholar_url", "/url"):
        fields = parse_qs(parts.query, max_num_fields=64)
        targets = fields.get("url", []) or fields.get("q", [])
        if len(targets) != 1:
            raise ValueError("缺少目标地址")
        href = targets[0]
        parts = urlsplit(href)
    host = parts.hostname or ""
    if (parts.scheme != "https" or parts.username is not None or parts.port is not None
            or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host)
            or host.endswith((".local", ".internal", ".localhost"))
            or re.search(r"(^|\.)google\.", host) or sensitive_url(href)
            or re.search(r"[\s\\@?#\x00-\x1f]", unquote(href)) or parts.path in ("", "/")):
        raise ValueError("无法安全保存链接")
    title = " ".join(title.split())
    if not 3 <= len(title) <= 800 or re.search(r"@|https?://", title, re.I):
        raise ValueError("缺少可用题名")
    if host in ("doi.org", "dx.doi.org"):
        return row(title, doi=unquote(parts.path[1:]))
    return row(title, url=landing(href))


def alert_event(path, query, observed):
    """Return only bibliographic candidates. No raw headers, email, message IDs or tracking URLs."""
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 2_000_000:
        raise ValueError("提醒文件须为不超过 2 MB 的普通文件")
    with path.open("rb") as stream:
        raw = stream.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError("提醒文件过大")
    return alert_bytes(raw, query, observed)


def alert_bytes(raw, query, observed):
    """Parse an in-memory RFC 5322 message without storing mail on disk."""
    if not isinstance(raw, bytes) or len(raw) > 2_000_000:
        raise ValueError("提醒须为不超过 2 MB 的邮件")
    from email import policy
    from email.parser import BytesParser
    from email.utils import getaddresses
    from html.parser import HTMLParser

    class Titles(HTMLParser):
        def __init__(self):
            super().__init__()
            self.heading = False
            self.link = None
            self.titles = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "h3":
                self.heading = True
            if tag == "a" and (self.heading or "gse_alrt_title" in (attrs.get("class") or "").split()):
                self.link = (attrs.get("href") or "", [])

        def handle_data(self, data):
            if self.link:
                self.link[1].append(data)

        def handle_endtag(self, tag):
            if tag == "a" and self.link:
                self.titles.append(("".join(self.link[1]), self.link[0]))
                self.link = None
            if tag == "h3":
                self.heading = False

    message = BytesParser(policy=policy.default).parsebytes(raw)
    # A sender check filters accidental imports. It does not authenticate the message.
    if [v.lower() for _, v in getaddresses(message.get_all("From", []))] != ["scholaralerts-noreply@google.com"]:
        raise ValueError("提醒来源不匹配")
    body = message.get_body(preferencelist=("html",))
    if body is None or body.get_content_type() != "text/html":
        raise ValueError("缺少可解析的提醒正文")
    parser = Titles()
    parser.feed(body.get_content())
    parser.close()
    if not 1 <= len(parser.titles) <= 100:
        raise ValueError("未识别提醒版式或条目过多")
    hits = []
    for title, href in parser.titles:
        try:
            hits.append(alert_hit(title, href))
        except ValueError:
            continue
    if not hits:
        raise ValueError("未找到可核验的题录")
    skipped = len(parser.titles) - len(hits)
    return dict(date=observed.isoformat(), method="database", provider="Google Scholar Alerts",
                query=query, hits=hits, outcome="completed",
                note=f"邮件提醒导入日期，非历史检索。跳过 {skipped} 条，待独立核对"), skipped
