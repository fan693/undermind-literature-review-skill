"""Read-only bibliographic grouping. Each platform key retains its own record and versions."""

from collections import defaultdict
import re
import unicodedata
from urllib.parse import quote, urlsplit


def doi_id(value):
    return re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "",
                  (value or "").strip().casefold()).strip()


def valid_doi(value):
    return bool(re.fullmatch(r"10\.\d{4,9}/\S+", doi_id(value)))


def source_link(paper):
    for url in (paper.get("source_url"), paper.get("url")):
        if url:
            parts = urlsplit(url)
            if parts.scheme in ("https", "http") and parts.hostname and not parts.username:
                return quote(url, safe="/:?&=#%+-_,.;~")
    if valid_doi(paper.get("doi")):
        return "https://doi.org/" + quote(doi_id(paper["doi"]))
    return ""


def text_id(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def consistent_metadata(records):
    """Require an exact normalized title and no conflicting known author lists."""
    titles = {text_id(row.get("title")) for row in records}
    authors = set()
    for row in records:
        value = row.get("authors")
        if value:
            authors.add(text_id(", ".join(value) if isinstance(value, list) else value))
    return bool(titles) and "" not in titles and len(titles) == 1 and len(authors) <= 1


def paper_identities(papers):
    """Map platform keys to representative keys; report ambiguous DOI collisions separately."""
    representative = {key: key for key in papers}
    by_doi = defaultdict(list)
    for key, paper in papers.items():
        doi = doi_id(paper.get("doi"))
        if doi:
            by_doi[doi].append(key)
    aliases, pending = {}, []
    for doi, keys in by_doi.items():
        if len(keys) == 1:
            continue
        if not valid_doi(doi) or not consistent_metadata([papers[k] for k in keys]):
            pending.append({"doi": doi, "keys": keys, "issue": "conflicting_bibliography"})
            continue
        primary = next((k for k in keys if papers[k].get("screening") == "include"), keys[0])
        aliases[primary] = keys
        for key in keys:
            representative[key] = primary
        decisions = {papers[k].get("screening") for k in keys}
        if {"include", "exclude"} <= decisions:
            pending.append({"doi": doi, "keys": keys, "issue": "conflicting_screening"})
    return representative, {"aliases": aliases, "needs_review": pending}


def sensitive_url(url):
    """Protect temporary download tokens without removing ordinary article identifiers."""
    from urllib.parse import parse_qsl, unquote
    parts = urlsplit(url)
    for field in (parts.query, parts.fragment, parts.fragment.partition("?")[2]):
        for name, _ in parse_qsl(field, keep_blank_values=True):
            normalized = unquote(name).casefold().replace("-", "_").strip()
            if re.search(r"(?:^|_)(token|signature|sig|auth|authorization|password|session|sessionid|ticket|"
                         r"credential|secret|api_key|apikey|key_pair_id|access_key|jwt|jsessionid|cookie)$", normalized):
                return True
    return bool(re.search(r";jsessionid=", unquote(parts.path), re.I))
