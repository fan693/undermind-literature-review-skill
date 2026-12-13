"""Publish one checked manuscript and its portable evidence as a directory and ZIP."""

import html
import json
import os
import re
from pathlib import Path
import shutil
import tempfile
from urllib.parse import quote, urlsplit
from xml.etree import ElementTree
from zipfile import ZipFile, ZIP_DEFLATED

from experiment_evidence import build_report, count_text, markdown
from render_ieee import render
from review_checks import check
from review_io import read_json
from export_pdf import render_pdf, render_with_kit
from export_workbook import NO_COMPARISONS, add_sheet, screening_rows, workbook
from manuscript import parse_manuscript
from ledger import included_status, read_state
from paper_identity import paper_identities, sensitive_url, source_link
from paper_versions import inventory, local_file
from pdf_archive import archive_pdf, directory_lock
from synthesis import compile_draft, validate_sources


WORD = "01_文献综述.docx"
MARKDOWN = "01_文献综述.md"
BOOK = "02_文献证据矩阵.xlsx"
OPTIONAL = ("review.json", "synthesis.json", "review-audit.json", "experiments.json", "search_results.json")


def label(value):
    return html.escape(value).replace("[", "&#91;").replace("]", "&#93;").replace("\n", " ")


def collect_papers(state, project, folder, warnings):
    """Rebase paths on the in-memory export copy. Never scan the user's download directory."""
    folder.mkdir()
    lines = ["# 纳入论文与阅读版本", ""]
    files = set()
    for key, paper in state["papers"].items():
        included = paper["screening"] == "include"
        data = inventory(paper, project)
        if included:
            lines.extend([f"## {label(key)}　{label(paper['title'])}", ""])
            main_url = source_link(paper)
            if main_url:
                lines.extend([f"[在线题录或全文](<{main_url}>)", ""])
        if "local_pdf" in paper:
            paper["local_pdf"] = ""
        for identifier, version in data["versions"].items():
            path = version.get("local_path")
            version["local_path"] = ""
            if not included:
                continue
            links = []
            if path and version["format"] == "pdf":
                original = local_file(project, path)
                if original.is_file() and not original.is_symlink() and not original.name.startswith("."):
                    archived = archive_pdf(original, folder, key, paper["title"], version.get("sha256"))
                    if version.get("upload_rights", paper.get("upload_rights")) == "local_only":
                        warnings.append(f"{key} 的版本 {identifier} 标为 local_only，仅供本地归档，对外请用 --share。")
                    files.add(archived)
                    relative = "../Papers/" + archived.name
                    version["local_path"] = relative
                    if identifier == data["cited_version"] or "versions" not in paper:
                        paper["local_pdf"] = relative
                    links.append(f"[本地 PDF]({quote(archived.name)})")
                else:
                    warnings.append(f"{key} 的 {version['label']} 文件不可用，需重新核对。")
            url = source_link(version)
            if url and url != main_url:
                links.append(f"[版本来源](<{url}>)")
            role = "主引版本" if identifier == data["cited_version"] else "其他版本"
            lines.append(f"- {role} · {label(version['label'])}　" + "　".join(links))
        if "versions" in paper:
            paper["versions"] = data["versions"]
        if included:
            lines.append("")
    (folder / "论文索引.md").write_text("\n".join(lines), encoding="utf-8")
    return len(files)


def build(project, output, draft, pdf, warnings, *, share=False):
    from export_word import export_document

    research = output / "Research"
    research.mkdir(parents=True)
    for name in ("matrix.md", "references.json", "state.json", "draft.md", *OPTIONAL):
        source = project / name
        if source.is_symlink():
            raise ValueError(f"请为 {name} 提供项目内的实际文件")
        if name in ("matrix.md", "references.json") or source.is_file():
            shutil.copyfile(source, research / name)
    manuscript = research / "manuscript.md"
    shutil.copyfile(draft, manuscript)
    if not (research / "draft.md").is_file():
        shutil.copyfile(manuscript, research / "draft.md")
    state = read_state(research / "state.json")
    papers = state["papers"]
    count = collect_papers(state, project, output / "Papers", warnings)
    (research / "state.json").write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    def read(name, default):
        path = research / name
        if not path.is_file():
            return default
        return read_json(path)

    if (research / "synthesis.json").exists():
        # Verify the relocated evidence as well, including excerpts bound to a specific PDF page.
        claims = validate_sources(state, read("synthesis.json", {}), research)
        clean, _ = compile_draft((research / "draft.md").read_text(encoding="utf-8-sig"), claims)
        if clean.strip() != manuscript.read_text(encoding="utf-8-sig").strip():
            raise ValueError("交付清稿与打包的论断、工作稿不一致，请重新核查")
    comparisons = build_report(read("experiments.json", {"claims": {}, "groups": {}, "comparisons": []}),
                               papers, research)
    if comparisons["comparisons"]:
        (research / "experiment-comparisons.md").write_text(markdown(comparisons), encoding="utf-8")
    else:
        warnings.append(NO_COMPARISONS)
    source_text = manuscript.read_text(encoding="utf-8-sig")
    references = read("references.json", {})
    doc = parse_manuscript(source_text, references, (research / "matrix.md").read_text(encoding="utf-8-sig"))
    if not share:
        workbook(output / BOOK, papers, doc.rows, comparisons, read("search_results.json", []))
    purpose = read("review.json", {}).get("purpose")
    profile = "academic" if purpose in ("chapter", "review") else "default"
    export_document(doc, research, output / WORD, profile=profile, strict_text=True, share=share)
    if share:
        check_share_links(output / WORD)
    if pdf:
        render_pdf(output / WORD, output.parent)
    if share:
        return count
    representative, _ = paper_identities(papers)
    stats = included_status(papers, research, representative)
    coverage = stats["fulltext_coverage"]
    links = [f"[综述 Word 稿]({WORD})", f"[文献证据矩阵]({BOOK})", "[论文索引](Papers/论文索引.md)"]
    if purpose == "review":
        (output / MARKDOWN).write_text(render(source_text, references, include_keys=False), encoding="utf-8")
        links.append(f"[综述 Markdown 成稿]({MARKDOWN})")
        from bibliography import export_library
        export_library(output, doc.keys, state, warnings)
        links.extend(["[RIS](references.ris)", "[BibTeX](references.bib)"])
        # Optional companions are written for this audience by the assistant. Never include them in --share.
        for name, title in (("learning.md", "学习导读"), ("manual.md", "实践手册"), ("exercises.md", "练习与自测")):
            item = project / name
            if item.is_symlink():
                raise ValueError(f"补充材料须为课题内的实际文件 {name}")
            if item.is_file():
                companion = output / "03_补充学习材料"
                companion.mkdir(exist_ok=True)
                shutil.copyfile(item, companion / name)
                links.append(f"[{title}]({companion.name}/{name})")
    if pdf:
        links.append(f"[综述 PDF]({Path(WORD).with_suffix('.pdf').name})")
    lines = ["# 文献综述与研究材料", "", "完整本地归档含工作区和研究记录。对外提供成稿请用 --share。",
             "", " · ".join(links), "",
             f"纳入 {stats['total']} 篇，已核读全文 {coverage['numerator']} 篇，"
             f"平台已有 PDF {stats['remote_pdf']['available']} 篇，本地收录 {count} 份 PDF。", "",
             "续写时打开 Research/draft.md。Research/manuscript.md 用于复核本次 Word 导出，"
             "正文与版本的依据见 Research/matrix.md 及 Research/state.json。"]
    if comparisons["comparisons"]:
        lines.extend(["", count_text(comparisons["counts"])])
    for warning in warnings:
        lines.extend(["", label(warning)])
    if purpose == "review":
        assessment = read("review-audit.json", {}).get("assessment", {})
        report = ["# 定稿复核记录", "", f"书目 {len(doc.keys)} 条，已核读全文 {coverage['numerator']} 篇。", ""]
        for field, title in (("methods", "来源与方法"), ("synthesis", "综合"), ("evidence", "证据"),
                             ("gap", "局限与空白"), ("presentation", "成文")):
            if assessment.get(field):
                report.extend(["## " + title, "", label(str(assessment[field])), ""])
        (research / "review-report.md").write_text("\n".join(report), encoding="utf-8")
    (output / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return count


def check_share_links(document):
    """Prevent local paths and non-web targets in the final Word file."""
    with ZipFile(document) as docx:
        for name in docx.namelist():
            if name.startswith("word/") and name.endswith(".xml"):
                root = ElementTree.fromstring(docx.read(name))
                if root.find(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}vanish") is not None:
                    raise ValueError("分享稿含隐藏信息或本地路径，请重新导出分享版")
                text = "".join(root.itertext())
                if re.search(r"(?:file://|/home/|/Users/|[a-zA-Z]:\\Users\\)", text, re.I):
                    raise ValueError("分享稿含本机路径")
                for uri in re.findall(r"https?://[^\s<>，。]+", text):
                    if sensitive_url(uri) or urlsplit(uri).username is not None:
                        raise ValueError("分享稿含临时凭据，请改用稳定链接")
            if not name.endswith(".rels"):
                continue
            for rel in ElementTree.fromstring(docx.read(name)):
                if rel.get("TargetMode") != "External":
                    continue
                target = urlsplit(rel.get("Target", ""))
                if (target.scheme not in ("https", "http") or not target.hostname
                        or target.username is not None or sensitive_url(rel.get("Target", ""))):
                    raise ValueError("分享成稿含本地路径或非公开链接，请改用稳定的公开网址后重新审读")


def build_verified(project, output, draft, pdf, warnings, expected_digest, *, share=False):
    count = build(project, output, draft, pdf, warnings, share=share)
    if expected_digest:
        verified, _ = check(output / "Research")
        if (verified["digest"] != expected_digest or verified["audit"] != "pass"
                or verified.get("formal_review", {}).get("blockers")):
            raise ValueError("交付副本与已审稿件不同，需核对变动并重新发布")
    return count


def publish(project: Path, destination: Path, draft: Path, *, pdf=False, expected_digest=None, share=False) -> dict:
    """Stage all outputs on the destination filesystem. Publish only after verification."""
    project = Path(project).resolve()
    destination = Path(destination).expanduser().absolute()
    if not destination.name or destination.name.startswith(".") or "\\" in destination.name:
        raise ValueError("请使用清晰可见的交付目录名称")
    archive = destination.with_name(destination.name + ".zip")

    def check_unused():
        if os.path.lexists(destination) or os.path.lexists(archive):
            raise FileExistsError(f"交付目录或同名 ZIP 已存在，请指定新名称：{destination}")

    check_unused()
    destination.parent.mkdir(parents=True, exist_ok=True)
    warnings = []
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".publish-") as staging:
        work = Path(staging)
        output = work / "bundle"
        if share:
            if not expected_digest:
                raise ValueError("分享成稿需要经审读的项目指纹")
            # No private files, even temporarily, in the destination directory.
            with tempfile.TemporaryDirectory(prefix="review-private-") as local:
                private = Path(local) / "bundle"
                build_verified(project, private, Path(draft), pdf, [], expected_digest, share=True)
                output.mkdir()
                shutil.copyfile(private / WORD, output / WORD)
                if pdf:
                    filename = Path(WORD).with_suffix(".pdf")
                    shutil.copyfile(private / filename, output / filename)
            count = 0
        else:
            count = build_verified(project, output, Path(draft), pdf, warnings, expected_digest)
        packaged = work / "bundle.zip"
        with ZipFile(packaged, "w", compression=ZIP_DEFLATED) as package:
            for path in sorted(output.rglob("*")):
                name = path.relative_to(output)
                if any(part.startswith((".", "~")) for part in name.parts) or path.is_symlink():
                    raise ValueError(f"交付临时目录中出现意外文件：{name}")
                if path.is_file():
                    package.write(path, destination.name + "/" + name.as_posix())
        with ZipFile(packaged) as package:
            if package.testzip() is not None:
                raise ValueError("ZIP 校验未通过")
        with directory_lock(destination.parent):
            check_unused()
            os.link(packaged, archive)
            try:
                output.rename(destination)
            except BaseException:
                if archive.samefile(packaged):
                    archive.unlink()
                raise
    return {"directory": str(destination), "zip": str(archive), "word": str(destination / WORD),
            "markdown": str(destination / MARKDOWN) if (destination / MARKDOWN).is_file() else None,
            "workbook": None if share else str(destination / BOOK),
            "pdf": str((destination / WORD).with_suffix(".pdf")) if pdf else None,
            "papers": count, "warnings": warnings, "mode": "share" if share else "local"}
