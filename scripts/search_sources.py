"""Read one bounded page of bibliographic metadata. No browser sessions or PDFs."""
from contextlib import contextmanager
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
import fcntl
import html
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import xml.etree.ElementTree as ET

from paper_identity import doi_id, valid_doi, sensitive_url

PROVIDERS = {"openalex": "OpenAlex", "semantic-scholar": "Semantic Scholar",
             "crossref": "Crossref", "arxiv": "arXiv",
             "openaire": "OpenAIRE", "datacite": "DataCite", "europepmc": "Europe PMC"}
S2_FIELDS = "title,authors,externalIds,year,venue,citationCount,abstract"
DEFAULT_PROVIDERS = tuple(PROVIDERS)
LANGUAGES = {f"openalex-{lang}": lang for lang in ("zh", "ko", "ja")}
PROVIDERS.update({key: f"OpenAlex ({lang})" for key, lang in LANGUAGES.items()})
TEXT_TYPES = ("Text", "JournalArticle", "ConferencePaper", "Preprint", "Dissertation",
              "Book", "BookChapter", "Report")
PROVIDERS["scholar-api"] = "Google Scholar (SerpApi)"
SCHOLAR_ENV = "UNDERMIND_SCHOLAR_SERPAPI_KEY"
MAX_RESPONSE = 8 * 1024 * 1024
ATOM = "{http://www.w3.org/2005/Atom}"
OPENSEARCH = "{http://a9.com/-/spec/opensearch/1.1/}"


class Unavailable(Exception):
    """Only fixed diagnostic text, never an HTTP body, headers, full URL or credentials."""


@dataclass(frozen=True)
class Query:
    source: str
    text: str
    page: int = 1
    limit: int = 10
    mode: str = "search"

    @property
    def offset(self):
        return (self.page - 1) * self.limit


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def request_for(q):
    headers = {"User-Agent": "literature-review-skill/2.7 (interactive metadata lookup)",
               "Accept": "application/json"}
    if q.source == "scholar-api":
        if not os.getenv(SCHOLAR_ENV):
            raise Unavailable("未启用可选 Google 学术接口")
        endpoint = "https://serpapi.com/search.json"
        params = {"engine": "google_scholar", "q": q.text, "start": q.offset, "num": q.limit,
                  "api_key": os.environ[SCHOLAR_ENV]}
    elif q.source == "openalex" or q.source in LANGUAGES:
        endpoint = "https://api.openalex.org/works"
        params = {"search": q.text, "page": q.page, "per_page": q.limit,
                  "select": "id,doi,title,publication_year,authorships,primary_location,cited_by_count"}
        if q.source in LANGUAGES:
            params["filter"] = "language:" + LANGUAGES[q.source]
        if os.getenv("OPENALEX_API_KEY"):
            params["api_key"] = os.environ["OPENALEX_API_KEY"]
    elif q.source == "datacite":
        endpoint = "https://api.datacite.org/dois"
        params = {"fields[dois]": "doi,titles,creators,publicationYear,publisher,types"}
        if q.mode == "doi":
            endpoint += "/" + quote(q.text, safe="/")
        else:
            params.update({"query": f"({q.text}) AND types.resourceTypeGeneral:({' OR '.join(TEXT_TYPES)})",
                           "page[number]": q.page, "page[size]": q.limit})
    elif q.source == "openaire":
        endpoint = "https://api.openaire.eu/search/publications"
        params = {"title": q.text, "format": "json", "page": q.page, "size": q.limit}
    elif q.source == "europepmc":
        # The endpoint uses opaque cursors, not page numbers. Slice a single bounded prefix.
        endpoint = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        params = {"query": q.text, "format": "json", "resultType": "lite", "pageSize": q.offset + q.limit}
    elif q.source == "crossref":
        endpoint = "https://api.crossref.org/works"
        if q.mode == "doi":
            endpoint += "/" + quote(q.text, safe="/")
            params = {}
        else:
            params = {"query.bibliographic": q.text, "offset": q.offset, "rows": q.limit}
    elif q.source == "semantic-scholar":
        endpoint = "https://api.semanticscholar.org/graph/v1/paper/"
        params = {"offset": q.offset, "limit": q.limit, "fields": S2_FIELDS}
        if q.mode == "most-cited":
            endpoint += "search/bulk"
            params = {"query": q.text, "sort": "citationCount:desc",
                      "fields": S2_FIELDS.removesuffix(",abstract")}
        elif q.mode in ("citations", "references"):
            endpoint += "DOI:" + quote(q.text, safe="/") + "/" + q.mode
        else:
            endpoint += "search"
            params["query"] = q.text
        if os.getenv("S2_API_KEY"):
            headers["x-api-key"] = os.environ["S2_API_KEY"]
    elif q.source == "arxiv":
        endpoint = "https://export.arxiv.org/api/query"
        headers["Accept"] = "application/atom+xml"
        terms = q.text if re.match(r"^(all|ti|abs|au|cat|id|doi|jr|co|rn):", q.text) else (
            " AND ".join("all:" + term for term in re.findall(r'"[^"]+"|[^\s"]+', q.text)))
        params = {"search_query": terms, "start": q.offset, "max_results": q.limit,
                  "sortBy": "submittedDate", "sortOrder": "descending"}
    else:
        raise ValueError("未知来源")
    return Request(endpoint + ("?" + urlencode(params) if params else ""), headers=headers)


@contextmanager
def pace(source):
    if source in LANGUAGES:
        source = "openalex"
    # Coordinate short-lived CLI processes, including concurrent projects on this account.
    cache = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "undermind-literature-review"
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    if cache.is_symlink() or cache.stat().st_uid != os.getuid() or cache.stat().st_mode & 0o022:
        raise Unavailable("检索限速目录权限异常")
    fd = os.open(cache / (source + ".lock"), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.seek(0)
        previous = float(lock.read(64) or 0)
        remaining = previous - time.time()
        if remaining > 5:
            raise Unavailable("来源暂时限流，请稍后重试")
        if remaining > 0:
            time.sleep(remaining)
        delay = 3.1 if source == "arxiv" else 1.05
        try:
            yield
        except HTTPError as exc:
            if exc.code in (429, 503):
                retry = exc.headers.get("Retry-After", "") if exc.headers else ""
                try:
                    wait = int(retry) if retry.isdigit() else parsedate_to_datetime(retry).timestamp() - time.time()
                except (ValueError, TypeError, OverflowError):
                    wait = 60
                delay = max(delay, wait)
            raise
        finally:
            lock.seek(0)
            lock.truncate()
            lock.write(str(time.time() + delay).encode())


def download(q):
    try:
        request = request_for(q)
        # Europe PMC can take over 20 seconds even for a small metadata page.
        timeout = 45 if q.source == "europepmc" else 20
        with pace(q.source), build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            if response.status != 200:
                raise Unavailable("来源未返回完整页面")
            data = response.read(MAX_RESPONSE + 1)
            if len(data) > MAX_RESPONSE:
                raise Unavailable("题录页过大，请减少每页数量")
            return data
    except HTTPError as exc:
        exc.close()
        reason = {401: "检查来源授权", 403: "检查来源授权或额度", 404: "来源未找到该标识",
                  429: "来源限流，请稍后重试"}.get(exc.code, "服务未完成请求")
        raise Unavailable(f"HTTP {exc.code} {reason}") from None
    except (URLError, OSError, HTTPException, ValueError):
        raise Unavailable("连接或请求失败，请检查网络和本机配置") from None


def clean(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("题录文本格式错误")
    return " ".join(value.split()) or None


def plain(value):
    return clean(html.unescape(re.sub(r"</?[a-zA-Z][^>]*>", "", value))) if value else None


def row(title, doi=None, url=None, authors=(), year=None, venue=None, count=None, abstract=None):
    title = clean(title)
    if doi:
        if not isinstance(doi, str) or not valid_doi(doi):
            raise ValueError("无效 DOI")
        doi = doi_id(doi)
    if not title or not (doi or url):
        raise ValueError("缺少题名或稳定标识")
    if year is not None and (type(year) is not int or not 1 <= year <= 9999):
        raise ValueError("年份格式错误")
    if count is not None and (type(count) is not int or count < 0):
        raise ValueError("被引数格式错误")
    names = list(filter(None, map(clean, authors)))
    data = dict(title=title, doi=doi or None, url=url, authors=names or None,
                year=year, venue=clean(venue), citation_count=count, abstract=clean(abstract))
    return {k: v for k, v in data.items() if v is not None}


def openalex(item):
    url = item["id"]
    if not re.fullmatch(r"https://openalex\.org/W\d+", url):
        raise ValueError("无效 OpenAlex 标识")
    authors = [(a.get("author") or {}).get("display_name") for a in item.get("authorships") or []]
    source = (item.get("primary_location") or {}).get("source") or {}
    return row(item["title"], item.get("doi"), url, authors, item.get("publication_year"),
               source.get("display_name"), item.get("cited_by_count"))


def semantic(item):
    key = item["paperId"]
    if not re.fullmatch(r"[0-9a-fA-F]{40}", key):
        raise ValueError("无效 Semantic Scholar 标识")
    authors = [a.get("name") for a in item.get("authors") or []]
    return row(item["title"], (item.get("externalIds") or {}).get("DOI"),
               "https://www.semanticscholar.org/paper/" + key, authors, item.get("year"),
               item.get("venue"), item.get("citationCount"), item.get("abstract"))


def crossref(item):
    authors = [a.get("name") or " ".join(s for s in (a.get("given"), a.get("family")) if s)
               for a in item.get("author") or []]
    date = item.get("published") or item.get("issued") or {}
    year = date["date-parts"][0][0] if date.get("date-parts") else None
    venue = (item.get("container-title") or [None])[0]
    if not isinstance(item["title"], list):
        raise ValueError("题名格式错误")
    return row(plain(item["title"][0]), item["DOI"], authors=authors, year=year, venue=plain(venue),
               count=item.get("is-referenced-by-count"), abstract=plain(item.get("abstract")))


def arxiv(data, q):
    # The feed is UTF-8. Never accept a custom DTD or XML entities.
    text = data.decode("utf-8-sig")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)", text, re.I) or "\0" in text:
        raise ValueError("不支持的 XML 声明")
    feed = ET.fromstring(text)
    if feed.tag != ATOM + "feed":
        raise ValueError("缺少 arXiv feed")
    total = int(feed.findtext(OPENSEARCH + "totalResults"))
    if int(feed.findtext(OPENSEARCH + "startIndex")) != q.offset:
        raise ValueError("arXiv 页码不匹配")
    hits = []
    for entry in feed.findall(ATOM + "entry"):
        match = re.fullmatch(r"https?://arxiv\.org/abs/((?:\d{4}\.\d{4,5}|[A-Za-z.-]+/\d{7})(?:v\d+)?)",
                             entry.findtext(ATOM + "id"))
        if not match:
            raise ValueError("arXiv 未返回论文")
        # A published DOI in the feed describes a related version. Keep the preprint distinct.
        hits.append(row(entry.findtext(ATOM + "title"), url="https://arxiv.org/abs/" + match[1],
                        authors=[a.findtext(ATOM + "name") for a in entry.findall(ATOM + "author")],
                        year=int(entry.findtext(ATOM + "published")[:4]), venue="arXiv",
                        abstract=entry.findtext(ATOM + "summary")))
    return hits, total


def datacite(item):
    info = item["attributes"]
    if item["type"] != "dois" or doi_id(item["id"]) != doi_id(info["doi"]):
        raise ValueError("DataCite 标识冲突")
    if info["types"]["resourceTypeGeneral"] not in TEXT_TYPES:
        raise ValueError("DataCite 返回非文献资源")
    names = [" ".join(filter(None, (a.get("givenName"), a.get("familyName")))) or a.get("name")
             for a in info.get("creators", [])]
    return row(plain(info["titles"][0]["title"]), info["doi"], authors=names,
               year=info.get("publicationYear"), venue=info.get("publisher"))


def europepmc(item):
    source, key = item["source"], item["id"]
    if not re.fullmatch(r"[A-Z0-9]+", source) or not re.fullmatch(r"[\w.:-]+", key):
        raise ValueError("Europe PMC 标识异常")
    return row(plain(item["title"]), item.get("doi"), f"https://europepmc.org/article/{source}/{key}",
               (item.get("authorString") or "").rstrip(".").split(", "),
               int(item["pubYear"]) if item.get("pubYear") else None,
               item.get("journalTitle"), item.get("citedByCount"))


def sequence(value):
    # OpenAIRE serializes singleton XML elements as objects instead of arrays.
    return value if isinstance(value, list) else ([] if value is None else [value])


def openaire(item):
    rec = item["metadata"]["oaf:entity"]["oaf:result"]
    titles = sequence(rec["title"])
    title = next((t for t in titles if t.get("@classid") == "main title"), titles[0])
    dois = {doi_id(x["$"]) for x in sequence(rec.get("pid")) if x.get("@classid") == "doi"}
    # Several versions may share the same aggregate record. Never guess a preferred DOI.
    doi = next(iter(dois)) if len(dois) == 1 else None
    key = item["header"]["dri:objIdentifier"]["$"]
    if not re.fullmatch(r"[\w.-]+::[\w.-]+", key):
        raise ValueError("OpenAIRE 标识异常")
    url = "https://explore.openaire.eu/search/publication?pid=" + quote(doi, safe="") if doi else (
        "https://explore.openaire.eu/search/publication?articleId=" + quote(key, safe=""))
    names = [a.get("$") for a in sequence(rec.get("creator"))]
    venue = next((a.get("$") for a in sequence(rec.get("journal"))), None)
    return row(plain(title["$"]), doi, url, names, venue=venue)


def scholar_result(item):
    # Never keep the connector's signed citation links, API tokens or search URL.
    url = item["link"]
    parts = urlsplit(url)
    if (parts.scheme != "https" or not parts.hostname or parts.username is not None
            or parts.hostname.endswith("serpapi.com") or sensitive_url(url)):
        raise ValueError("不可用的来源链接")
    doi = parts.path.lstrip("/") if parts.hostname in ("doi.org", "dx.doi.org") else None
    return row(item["title"], doi=doi, url=url)


def parse(q, data):
    """Fail the whole page on malformed data. Do not turn a service error into zero hits."""
    try:
        total = None
        if q.source == "arxiv":
            hits, total = arxiv(data, q)
        else:
            doc = json.loads(data)
            if not isinstance(doc, dict) or "error" in doc:
                raise ValueError("来源返回错误")
            if q.source == "datacite":
                convert = datacite
                if q.mode == "doi":
                    items, total = [doc["data"]], 1
                    if doi_id(doc["data"]["id"]) != q.text:
                        raise ValueError("返回了不同 DOI")
                else:
                    if doc["meta"]["page"] != q.page:
                        raise ValueError("DataCite 页码不匹配")
                    total, items = doc["meta"]["total"], doc["data"]
            elif q.source == "openaire":
                response = doc["response"]
                header = response["header"]
                if (header["page"]["$"], header["size"]["$"]) != (q.page, q.limit):
                    raise ValueError("OpenAIRE 页码不匹配")
                total = header["total"]["$"]
                results = response["results"]
                items = [] if results is None else sequence(results["result"])
                convert = openaire
            elif q.source == "europepmc":
                request = doc["request"]
                size = q.offset + q.limit
                if (request["cursorMark"] != "*" or request["pageSize"] != size
                        or request["queryString"] != q.text or request["resultType"] != "lite"):
                    raise ValueError("Europe PMC 查询不匹配")
                total, items, convert = doc["hitCount"], doc["resultList"]["result"], europepmc
                if not isinstance(items, list) or len(items) != min(total, size):
                    raise ValueError("Europe PMC 返回不完整")
                items = items[q.offset:size]
            elif q.source == "openalex" or q.source in LANGUAGES:
                meta = doc["meta"]
                if meta["page"] != q.page or meta["per_page"] != q.limit:
                    raise ValueError("页码不匹配")
                total, items, convert = meta["count"], doc["results"], openalex
            elif q.source == "scholar-api":
                if doc["search_metadata"]["status"] != "Success":
                    raise ValueError("检索尚未完成")
                items, convert = doc["organic_results"], scholar_result
            elif q.source == "crossref":
                if doc["status"] != "ok":
                    raise ValueError("来源返回错误")
                message = doc["message"]
                convert = crossref
                if q.mode == "doi":
                    items, total = [message], 1
                    if doi_id(message["DOI"]) != q.text:
                        raise ValueError("返回了不同 DOI")
                else:
                    total, items = message["total-results"], message["items"]
            elif q.source == "semantic-scholar":
                items, convert = doc["data"], semantic
                if q.mode == "search":
                    total = doc["total"]
                if q.mode == "most-cited":
                    # One bulk response, up to 1,000 records. No hidden pagination.
                    total = doc["total"]
                    if not isinstance(items, list) or (q.offset >= len(items) and doc.get("token")):
                        raise ValueError("无法在首批题录中定位本页")
                    items = items[q.offset:q.offset + q.limit]
                elif doc.get("offset", 0) != q.offset:
                    raise ValueError("页码不匹配")
                if not isinstance(items, list):
                    raise ValueError("缺少引文数组")
                if q.mode in ("citations", "references"):
                    edge = "citingPaper" if q.mode == "citations" else "citedPaper"
                    items = [it[edge] for it in items]
            else:
                raise ValueError("未知来源")
            if not isinstance(items, list):
                raise ValueError("缺少结果数组")
            hits = [convert(item) for item in items]
        if total is not None and (type(total) is not int or total < 0 or
                                  (not hits and total > q.offset) or (hits and total == 0)):
            raise ValueError("结果数量不一致")
        if len(hits) > q.limit:
            raise ValueError("超过请求数量")
        return [{**hit, "rank": i} for i, hit in enumerate(hits, q.offset + 1)]
    except (AttributeError, LookupError, TypeError, ValueError, ET.ParseError, RecursionError):
        raise Unavailable("来源题录或分页格式异常，需核对原始查询") from None
