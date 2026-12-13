#!/usr/bin/env python3
"""Export a checked IEEE Word review or recheck its final edited copy."""

import argparse
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Mm, Pt, RGBColor

from manuscript import (HEADINGS, MARK, cited_body_paragraphs, markdown_parts, matrix_row_keys,
                        matrix_rows, parse_manuscript, source_text, visible_text)
from render_ieee import reference_marker
from verify_word import validate_docx


def prepare(draft, refs, matrix, *, with_rows=False):
    """Keep the pre-2.2 tuple API for existing callers."""
    doc = parse_manuscript(draft, refs, matrix)
    return doc.body, doc.entries, doc.keys, doc.rows if with_rows else set(doc.rows), doc.trace, doc.cited_cells


def xml(tag, **attrs):
    element = OxmlElement("w:" + tag)
    for attr, value in attrs.items():
        element.set(qn("w:" + attr), str(value))
    return element


def link_target(url, source_dir, output_dir):
    parts = urlsplit(url)
    if parts.scheme or parts.netloc or not parts.path:
        return url
    path = source_dir / unquote(parts.path)
    relative = os.path.relpath(path, output_dir)
    return urlunsplit(("", "", quote(relative, safe="/:"), parts.query, parts.fragment))


def fill_paragraph(p, node, paths):
    def add_text(value, styles, hyperlink):
        for part in re.split(r"(\ue000\d+\ue001)", value or ""):
            if not part:
                continue
            cite = MARK.fullmatch(part)
            if cite and hyperlink is not None:
                raise ValueError("请将引用标记放在外部链接文字之外")
            run = p.add_run(f"[{cite[1]}]" if cite else part.replace("\n", " "))
            if "strong" in styles:
                run.bold = True
            if "em" in styles:
                run.italic = True
            if "del" in styles:
                run.font.strike = True
            if "code" in styles:
                run.style = "ReviewInlineCode"
            if "sup" in styles:
                run.font.superscript = True
            if "sub" in styles:
                run.font.subscript = True
            if cite:
                run.font.superscript = True
                anchor = xml("hyperlink", anchor="ref_" + cite[1])
                p._p.append(anchor)
                anchor.append(run._r)
            elif hyperlink is not None:
                run.font.color.rgb = RGBColor.from_string("254C69")
                run.underline = True
                hyperlink.append(run._r)

    def walk(parent, styles=(), link=None):
        add_text(parent.text, styles, link)
        for child in parent:
            tag = child.tag
            if not isinstance(tag, str):
                pass
            elif tag == "a":
                target = child.get("href", "")
                if not target:
                    raise ValueError("遇到目标为空的超链接")
                link_el = xml("hyperlink")
                link_el.set(qn("r:id"), p.part.relate_to(link_target(target, *paths), RT.HYPERLINK, True))
                p._p.append(link_el)
                walk(child, styles, link_el)
            elif tag == "br":
                run = p.add_run()
                run.add_break()
                if link is not None:
                    link.append(run._r)
            elif tag in ("strong", "em", "del", "code", "span", "sup", "sub"):
                walk(child, (*styles, tag), link)
            else:
                raise ValueError(f"Word 导出暂未支持行内元素 <{tag}>，请使用基础 Markdown 或按模板排版后复核")
            add_text(child.tail, styles, link)
    walk(node)


def configure(document):
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = Cm(2.5)
    section.top_margin = section.bottom_margin = Cm(2.25)
    for name in ("Normal", "Title", *(f"Heading {n}" for n in range(1, 7))):
        style = document.styles[name]
        style.font.name = "Times New Roman"
        style.font.color.rgb = RGBColor.from_string("191919")
        fonts = style.element.get_or_add_rPr().rFonts
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme"):
            fonts.attrib.pop(qn("w:" + attr), None)
        fonts.set(qn("w:eastAsia"), "Noto Serif CJK SC" if name == "Normal" else "Noto Sans CJK SC")
        if name == "Title":
            style.font.size = Pt(21)
            style.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
            ppr = style.element.get_or_add_pPr()
            border = ppr.find(qn("w:pBdr"))
            if border is not None:
                ppr.remove(border)
    code_style = document.styles.add_style("ReviewInlineCode", WD_STYLE_TYPE.CHARACTER)
    code_style.font.name = "Consolas"
    normal = document.styles["Normal"]
    normal.font.size = Pt(11)
    normal.paragraph_format.space_after = Pt(5)
    normal.paragraph_format.line_spacing = 1.25
    footer = section.footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer._p.append(xml("fldSimple", instr="PAGE"))


def academic_layout(document, title):
    section = document.sections[0]
    section.left_margin = section.right_margin = Cm(2.55)
    section.top_margin = Cm(2.45)
    section.header_distance = Cm(1)
    section.footer_distance = Cm(.95)
    normal = document.styles["Normal"]
    normal.font.size = Pt(11.5)
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    heading = document.styles["Heading 1"]
    heading.font.size = Pt(14)
    heading.paragraph_format.keep_with_next = True
    heading.paragraph_format.space_before = Pt(12)
    heading.paragraph_format.space_after = Pt(5)
    title_style = document.styles["Title"]
    title_style.font.size = Pt(20)
    title_style.paragraph_format.space_before = Pt(4)
    title_style.paragraph_format.space_after = Pt(17)
    reference = document.styles.add_style("ReviewReference", WD_STYLE_TYPE.PARAGRAPH)
    reference.base_style = normal
    reference.font.size = Pt(10.5)
    reference.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    reference.paragraph_format.line_spacing = 1.12
    if title:
        section.different_first_page_header_footer = True
        first_footer = section.first_page_footer.paragraphs[0]
        first_footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
        first_footer._p.append(xml("fldSimple", instr="PAGE"))
        header = section.header.paragraphs[0]
        header.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        label = header.add_run(title)
        label.font.size = Pt(8.5)
        label.font.color.rgb = RGBColor.from_string("5A686C")


def write_word(path, body, entries, keys, paths, *, profile="default", share=False):
    doc = Document()
    configure(doc)
    title = MARK.sub("", body.xpath("string(.//h1[1])")).strip()
    if profile == "academic":
        academic_layout(doc, title)

    def paragraph(node, style=None):
        p = doc.add_paragraph(style=style)
        fill_paragraph(p, node, paths)
        return p

    def table(node):
        rows = node.xpath("./thead/tr|./tbody/tr")
        if not rows or not len(rows[0]):
            raise ValueError("无法导出没有表头和单元格的表格")
        t = doc.add_table(rows=0, cols=len(rows[0]))
        t.style = "Table Grid"
        for i, row in enumerate(rows):
            cells = t.add_row().cells
            if len(cells) != len(row):
                raise ValueError("表格各行列数不一致")
            if i == 0:
                t.rows[i]._tr.get_or_add_trPr().append(xml("tblHeader"))
            t.rows[i]._tr.get_or_add_trPr().append(xml("cantSplit"))
            for cell, raw in zip(cells, row):
                p = cell.paragraphs[0]
                p.paragraph_format.space_after = Pt(2)
                fill_paragraph(p, raw, paths)
                if i == 0:
                    cell._tc.get_or_add_tcPr().append(xml("shd", fill="EAF0F3"))
                    for run in p.runs:
                        run.bold = True

    first_title = True
    for node in body:
        tag = node.tag
        if not isinstance(tag, str):
            continue
        if tag in HEADINGS:
            if tag == "h1" and first_title:
                paragraph(node, "Title")
                first_title = False
            else:
                level = max(1, int(tag[1]) - (0 if first_title else 1))
                paragraph(node, "Heading " + str(level))
        elif tag == "p":
            p = paragraph(node)
            p.paragraph_format.first_line_indent = Pt(22)
        elif tag == "table":
            table(node)
        elif tag in ("ul", "ol"):
            for j, item in enumerate(node, int(node.get("start", "1"))):
                p = doc.add_paragraph(style="List Bullet" if tag == "ul" else "List Paragraph")
                if tag == "ol":
                    p.add_run(f"{j}. ")
                fill_paragraph(p, item, paths)
        elif tag == "blockquote":
            for child in node:
                if child.tag != "p":
                    raise ValueError("请将嵌套引用块转为普通正文")
                paragraph(child, "Quote")
        elif tag == "hr":
            doc.add_paragraph()
        else:
            raise ValueError(f"Word 导出暂未支持段落 <{tag}>，请改用基础 Markdown 或按模板排版后复核")
    bibliography = doc.add_heading("参考文献", level=1)
    if profile == "academic":
        bibliography.paragraph_format.page_break_before = True
    for n, (key, entry) in enumerate(zip(keys, entries), 1):
        p = doc.add_paragraph(style="ReviewReference" if profile == "academic" else None)
        p.paragraph_format.left_indent = Cm(.85)
        p.paragraph_format.first_line_indent = Cm(-.85)
        p.paragraph_format.tab_stops.add_tab_stop(Cm(.85))
        p.paragraph_format.keep_together = True
        p._p.append(xml("bookmarkStart", id=n, name=f"ref_{n}"))
        p.add_run(f"[{n}]")
        p._p.append(xml("bookmarkEnd", id=n))
        p.add_run("\t")
        fill_paragraph(p, entry, paths)
        if not share:
            p.add_run(reference_marker(key)).font.hidden = True
    doc.core_properties.title = title
    doc.core_properties.author = ""
    doc.core_properties.comments = ""
    doc.save(path)


def export_document(doc, source_dir, destination, *, profile="default", strict_text=False, verify_only=False, share=False):
    """Write or verify the same parsed manuscript used for matrix export."""
    dest = Path(destination).resolve()
    paths = (Path(source_dir).resolve(), dest.parent)
    body, entries, keys = doc.body, doc.entries, doc.keys
    matrix_keys, trace, cited_cells = set(doc.rows), doc.trace, doc.cited_cells

    def check(file):
        validate_docx(file, keys, matrix_keys, expected_citations=trace, share=share,
                      expected_cells=cited_cells,
                      expected_paragraphs=None if strict_text else cited_body_paragraphs(body),
                      expected_text=source_text(body) if strict_text else None,
                      expected_entries=[visible_text(entry) for entry in entries],
                      expected_reference_links=[[link_target(url, *paths) for url in entry.xpath(".//a/@href")]
                                                for entry in entries])

    if verify_only:
        check(dest)
        return
    if dest.suffix.lower() != ".docx":
        raise ValueError("目标文件须使用 .docx 扩展名")
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".review-word-") as work:
        staged = Path(work) / "review.docx"
        write_word(staged, body, entries, keys, paths, profile=profile, share=share)
        check(staged)
        os.replace(staged, dest)


def main(argv=None):
    from review_io import read_json

    parser = argparse.ArgumentParser(prog="review.py word" if argv is not None else None,
                                     description=__doc__)
    for arg in ("draft", "references", "matrix"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--strict-text", action="store_true", help="同时核对全部非空正文段落和表格单元格的文字")
    parser.add_argument("--profile", choices=("default", "academic"), default="default",
                        help="academic 使用中文学术正文和独立参考文献页")
    outputs = parser.add_mutually_exclusive_group(required=True)
    outputs.add_argument("-o", "--output", type=Path, help="输出可编辑 Word，全部核验成功后替换")
    outputs.add_argument("--check-docx", type=Path, help="只读复核已有 Word")
    args = parser.parse_args(argv)
    try:
        draft = args.draft.read_text(encoding="utf-8-sig")
        references = read_json(args.references)
        matrix = args.matrix.read_text(encoding="utf-8-sig")
        doc = parse_manuscript(draft, references, matrix)
        dest = (args.check_docx or args.output).resolve()
        if args.output and dest in (args.draft.resolve(), args.references.resolve(), args.matrix.resolve()):
            raise ValueError("输出路径不能与输入路径相同")
        export_document(doc, args.draft.resolve().parent, dest, profile=args.profile,
                        strict_text=args.strict_text, verify_only=bool(args.check_docx))
        if args.check_docx:
            print(f"已核对 {len(doc.keys)} 条书目和 {len(doc.trace)} 处引用。")
        else:
            print(f"已生成 {dest}（{len(doc.keys)} 条书目，{len(doc.trace)} 处引用）。")
    except (ValueError, OSError) as exc:
        parser.exit(1, f"{parser.prog}: {exc}\n")


if __name__ == "__main__":
    main()
