"""Local bibliographic exports from structured evidence, never guessed from formatted strings."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from zipfile import ZipFile

from ledger import read_state
from paper_identity import doi_id, source_link, sensitive_url, valid_doi
from render_ieee import CITATION


def clean(value):
    return " ".join(str(value or "").split())


def records(keys, state):
    metadata = {}
    for event in state.get("search_audit", {}).get("events", {}).values():
        for hit in event.get("hits", []):
            if hit.get("matched_key") and hit.get("action") in ("existing", "added"):
                metadata.setdefault(hit["matched_key"], []).append(hit)
    for number, key in enumerate(keys, 1):
        p = state["papers"][key]
        def field(name):
            values = [hit[name] for hit in metadata.get(key, []) if hit.get(name)]
            if p.get(name):
                return p[name]
            if values and all(v == values[0] for v in values):
                return values[0]
            return None
        authors = field("authors") or []
        if isinstance(authors, str):
            authors = [authors]
        url = source_link(p)
        doi = doi_id(p.get("doi"))
        yield dict(id=f"ref{number}", title=clean(p["title"]), authors=[clean(name) for name in authors],
                   year=clean(field("year")), venue=clean(field("venue")), doi=doi if valid_doi(doi) else "",
                   url=url if url and not sensitive_url(url) else "",
                   volume=clean(p.get("volume")), issue=clean(p.get("issue")), pages=clean(p.get("pages")),
                   journal=p.get("type") in ("article-journal", "journal-article"))


def bib_escape(value):
    special = {"\\": r"\textbackslash{}", "^": r"\textasciicircum{}", "~": r"\textasciitilde{}"}
    return "".join(special.get(c, "\\" + c if c in "{}$#%&_" else c) for c in value)


def export_library(folder, keys, state, warnings):
    ris, bib, missing = [], [], []
    for item in records(keys, state):
        rid = item["id"]
        if not item["authors"] or not item["year"]:
            missing.append(rid)
        ris.append("TY  - " + ("JOUR" if item["journal"] else "GEN"))
        ris.extend("AU  - " + name for name in item["authors"])
        bib.append("@" + ("article" if item["journal"] else "misc") + "{" + rid + ",")
        if item["authors"]:
            names = " and ".join("{" + bib_escape(name) + "}" for name in item["authors"])
            bib.append("  author = {" + names + "},")
        for name, tag, field in (("title", "TI", "title"), ("year", "PY", "year"),
                                 ("venue", "T2", "journal" if item["journal"] else "howpublished"),
                                 ("doi", "DO", "doi"), ("url", "UR", "url"), ("volume", "VL", "volume"),
                                 ("issue", "IS", "number"), ("pages", "SP", "pages")):
            if item[name]:
                ris.append(tag + "  - " + item[name])
                bib.append("  " + field + " = {" + bib_escape(item[name]) + "},")
        ris.extend(["ER  - ", ""])
        bib.extend(["}", ""])
    (folder / "references.ris").write_text("\n".join(ris) + "\n", encoding="utf-8")
    (folder / "references.bib").write_text("\n".join(bib) + "\n", encoding="utf-8")
    if missing:
        warnings.append("RIS 和 BibTeX 未补造缺失的作者或年份，请核对 " + ", ".join(missing))


def typeset(args):
    """Use Pandoc's CSL processor for a separate local Word edition."""
    from review_checks import check, fingerprint
    project = args.project.resolve()
    report, manuscript = check(project)
    if not report["publishable"]:
        raise ValueError("请先解决定稿缺项并完成独立审读")
    output = args.output.absolute()
    if output.suffix.casefold() != ".docx" or os.path.lexists(output):
        raise ValueError("选用新的本地 .docx 文件")
    engine = shutil.which("pandoc")
    if not engine:
        try:
            import pypandoc
            engine = pypandoc.get_pandoc_path()
        except (ImportError, OSError):
            raise ValueError("可选 CSL 排版需要 Pandoc，请先安装或沿用默认 Word 导出") from None
    keys = report["cited"]
    data = list(records(keys, read_state(project / "state.json")))
    refs = []
    for item in data:
        if not item["authors"] or not item["year"]:
            raise ValueError(f"{item['id']} 请先从原文补齐作者和年份")
        entry = {"id": item["id"], "title": item["title"],
                 "type": "article-journal" if item["journal"] else "article",
                 "author": [{"literal": name} for name in item["authors"]],
                 "issued": {"date-parts": [[int(item["year"])]]}}
        for name, field in (("venue", "container-title"), ("volume", "volume"), ("issue", "issue"),
                            ("pages", "page"), ("doi", "DOI"), ("url", "URL")):
            if item[name]:
                entry[field] = item[name]
        refs.append(entry)
    index = {key: ref["id"] for key, ref in zip(keys, refs)}
    def cite(match):
        return "[" + "; ".join("@" + index[k.strip()] for k in match[1].split(",")) + "]"
    text = CITATION.sub(cite, manuscript)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        (work / "cited.json").write_text(json.dumps(refs, ensure_ascii=False), encoding="utf-8")
        cmd = [engine, "--sandbox", "-f", "markdown-raw_html-raw_tex-yaml_metadata_block-implicit_figures",
               "--citeproc", "--bibliography=cited.json", "--csl", str(args.csl.resolve(strict=True)),
               "-M", "reference-section-title=参考文献", "-o", "result.docx"]
        if args.reference_doc:
            cmd.extend(["--reference-doc", str(args.reference_doc.resolve(strict=True))])
        try:
            proc = subprocess.run(cmd, cwd=work, input=text.encode(), capture_output=True, timeout=90)
        except subprocess.TimeoutExpired:
            raise ValueError("CSL 排版超时，请核对本地资源") from None
        if proc.returncode or b"[WARNING]" in proc.stderr:
            raise ValueError("CSL 排版未完成，请核对样式与题录 " + proc.stderr.decode(errors="replace")[:250])
        staged = work / "result.docx"
        with ZipFile(staged) as doc:
            raw = doc.read("word/document.xml")
            if any((b"@ref" + str(i).encode()) in raw for i in range(1, len(keys) + 1)) or b"{{claim:" in raw:
                raise ValueError("CSL 导出含未展开引文")
        if fingerprint(project) != report["digest"]:
            raise ValueError("排版期间稿件已变化")
        os.link(staged, output)
    return {"word": str(output), "cited": len(keys), "local_only": True,
            "review": "请核对作者姓名顺序、刊名、卷期页、标点和学校模板，另排版仅供本地复核"}


def interim(args):
    """Allow a clearly marked local reading copy while a complete publication is blocked."""
    from review_checks import check, fingerprint
    from render_ieee import render
    from review_io import read_json
    project = args.project.resolve()
    report, manuscript = check(project)
    if args.output.suffix.casefold() != ".md":
        raise ValueError("请指定新的 .md 阶段稿")
    notes = ["# 阶段稿 · 仅供本地复核", "", f"审读状态 {report['audit']}。"]
    notes.extend("- " + s for s in report.get("formal_review", {}).get("blockers", []))
    notes.extend("- 待核问题 " + q for q in report["unanswered"])
    body = render(manuscript, read_json(project / "references.json"), include_keys=False)
    if fingerprint(project) != report["digest"]:
        raise ValueError("阶段稿输入发生变化")
    with args.output.open("x", encoding="utf-8") as file:
        file.write("\n".join(notes) + "\n\n---\n\n" + body)
    return {"interim": str(args.output), "local_only": True, "digest": report["digest"]}
