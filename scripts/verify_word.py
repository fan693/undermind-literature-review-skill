"""Check the actual Word body, table citations and bibliography before delivery."""

from collections import Counter
from itertools import zip_longest
import re
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile

from render_ieee import MANUAL_CITATION, reference_marker


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_R = "{http://schemas.openxmlformats.org/package/2006/relationships}"
NUMBER = re.compile(r"\[([0-9]+)\]")
ENTRY = re.compile(r"^\[([1-9][0-9]*)\]\s+(?=\S)")
UNFINISHED = re.compile(r"\{\{?\s*cite\b|\{\{\s*(?:c|ci|cit)?\s*$|<!--\s*(?:Undermind|Review):", re.I)


def paragraphs(element, inside_table=False):
    """Read top-level content and nested table cells in document order."""
    if element.tag == W + "p":
        yield element, inside_table
        return
    if element.tag in (W + "del", W + "moveFrom"):
        return
    for child in element:
        yield from paragraphs(child, inside_table or element.tag == W + "tbl")


def table_addresses(body):
    """Map paragraphs to physical cells, including a repeated citation's row."""
    cells = {}
    for table_index, table in enumerate(body.iter(W + "tbl"), 1):
        for row_index, row in enumerate(table.findall(W + "tr"), 1):
            for column_index, cell in enumerate(row.findall(W + "tc"), 1):
                for paragraph in cell.iter(W + "p"):
                    cells[paragraph] = (table_index, row_index, column_index)
    return cells


def text_fragments(element, hidden=False, mask_citations=False):
    if mask_citations and element.tag == W + "hyperlink" and element.get(W + "anchor", "").startswith("ref_"):
        yield " ", False
        return
    if element.tag in (W + "del", W + "moveFrom", W + "rPr", W + "pPr"):
        return
    if element.tag == W + "r":
        style = element.find(W + "rPr/" + W + "rStyle")
        if mask_citations and style is not None and style.get(W + "val") == "ReviewInlineCode":
            yield " ", False
            return
        vanish = element.find(W + "rPr/" + W + "vanish")
        hidden = vanish is not None and vanish.get(W + "val", "true") not in ("0", "false", "off")
    if element.tag == W + "t":
        yield element.text or "", hidden
    elif element.tag in (W + "tab", W + "br", W + "cr"):
        yield " ", hidden
    else:
        for child in element:
            yield from text_fragments(child, hidden, mask_citations)


def paragraph_text(paragraph, mask_citations=False):
    visible, hidden = [], []
    for fragment, is_hidden in text_fragments(paragraph, mask_citations=mask_citations):
        (hidden if is_hidden else visible).append(fragment)
    return "".join(visible), "".join(hidden)


def citation_links(paragraph, location, highest):
    for link in paragraph.iter(W + "hyperlink"):
        anchor = link.get(W + "anchor", "")
        label = paragraph_text(link)[0].strip()
        number = NUMBER.fullmatch(label)
        if number or anchor.startswith("ref_"):
            if not number or anchor != "ref_" + number[1] or link.get(R + "id"):
                raise ValueError(f"{location}的引文链接错位：{label!r} 指向 {anchor!r}")
            n = int(number[1])
            if not 1 <= n <= highest or str(n) != number[1]:
                raise ValueError(f"{location}的 [{number[1]}] 无对应的有效书目编号")
            yield n


def check_text(expected, actual):
    """Compare the reading order as well as the text inside each cell or paragraph."""
    for want, got in zip_longest(expected, actual):
        if want == got and expected[want].split() == actual[got].split():
            continue
        address = want if want is not None else got
        if isinstance(address, tuple):
            table, row, column = address
            location = f"表 {table} 第 {row} 行第 {column} 列"
        else:
            location = f"正文第 {address} 个非空段落"
        raise ValueError(f"{location}的文字或位置与源稿不符")


def validate_docx(path, expected_keys, matrix_keys, *, expected_citations=None,
                  expected_entries=None, expected_reference_links=None, expected_cells=None,
                  expected_paragraphs=None, expected_text=None, share=False):
    """Return None on success; raise ValueError on a citation or DOCX error.

    expected_keys is the source's bibliography order. expected_citations, when
    supplied, is the source's sequence of ('body' or 'table', citation number),
    including repeats. It detects lost, swapped and relocated citations.
    expected_entries lists the source bibliography's visible text (no numeric
    prefix). expected_reference_links lists external targets per reference.
    expected_cells maps 1-based (table, row, cell) to that cell's citations.
    expected_paragraphs maps cited nonempty body paragraph positions to their visible text.
    expected_text maps all nonempty body positions and cell addresses to visible text.
    """
    keys = list(expected_keys)
    if not keys or len(set(keys)) != len(keys):
        raise ValueError("源稿须有引文，期望书目键不可重复")
    missing = set(keys).difference(matrix_keys)
    if missing:
        raise ValueError("书目与证据矩阵无法对应：" + ", ".join(sorted(missing)))
    try:
        with ZipFile(path) as archive:
            document = ET.fromstring(archive.read("word/document.xml"))
            targets = {}
            rels_path = "word/_rels/document.xml.rels"
            if expected_reference_links is not None and rels_path in archive.namelist():
                rels = ET.fromstring(archive.read(rels_path))
                targets = {rel.get("Id"): rel.get("Target") for rel in rels.findall(PKG_R + "Relationship")
                           if rel.get("Type") == R[1:-1] + "/hyperlink" and rel.get("TargetMode") == "External"}
    except (BadZipFile, KeyError, ET.ParseError, OSError) as error:
        raise ValueError(f"无法读取 Word 主文档：{error}") from error
    body = document.find(W + "body")
    if body is None:
        raise ValueError("Word 文件缺少正文")
    for values in (expected_entries, expected_reference_links):
        if values is not None and len(values) != len(keys):
            raise ValueError("源稿题录、链接或书目键的条数不一致")

    addresses = table_addresses(body) if expected_cells is not None or expected_text is not None else {}
    actual_cells = {}
    actual_text = {}
    body_position = 0
    seen_heading = False
    numbered_entries = 0
    occurrences = []
    reference_ids = set()
    for index, (paragraph, table) in enumerate(paragraphs(body), start=1):
        context = "表格" if table else "正文"
        location = f"{context}第 {index} 个段落"
        visible, hidden = paragraph_text(paragraph)
        visible = visible.strip()
        if UNFINISHED.search(visible):
            raise ValueError(f"{location}含未转换的引用标记")
        if not table and visible == "参考文献":
            if seen_heading:
                raise ValueError("文末参考文献标题重复")
            seen_heading = True
            continue
        bookmarks = [b for b in paragraph.iter(W + "bookmarkStart")
                     if b.get(W + "name", "").startswith("ref_")]
        if not seen_heading:
            if bookmarks:
                raise ValueError(f"{location}含应当位于文末书目的 ref_ 书签")
            manual = MANUAL_CITATION.search(paragraph_text(paragraph, mask_citations=True)[0])
            if manual:
                raise ValueError(f"{location}含手写编号或缺少书目链接：{manual[0]}")
            numbers = list(citation_links(paragraph, location, len(keys)))
            occurrences.extend(("table" if table else "body", n) for n in numbers)
            if not table and visible:
                body_position += 1
                if expected_text is not None:
                    actual_text[body_position] = visible
                if expected_paragraphs is not None:
                    cited_text = visible if numbers else ""
                    if "".join(cited_text.split()) != "".join(expected_paragraphs.get(body_position, "").split()):
                        raise ValueError(f"正文第 {body_position} 个非空段落的引文或所引文字与源稿不符")
            if table and (expected_text is not None or (numbers and expected_cells is not None)):
                if paragraph not in addresses:
                    raise ValueError(f"{location}的表格单元位置无法识别")
                address = addresses[paragraph]
                if expected_text is not None:
                    actual_text[address] = actual_text.get(address, "") + " " + visible
                if numbers:
                    actual_cells.setdefault(address, []).extend(numbers)
            continue
        if not visible and not hidden and not bookmarks:
            continue
        entry = ENTRY.match(visible)
        numbered_entries += 1
        if not entry or int(entry[1]) != numbered_entries or numbered_entries > len(keys):
            raise ValueError(f"文后第 {numbered_entries} 条书目编号、顺序或内容有误")
        i = numbered_entries - 1
        key = keys[i]
        if expected_entries is not None and visible[entry.end():].split() != expected_entries[i].split():
            raise ValueError(f"文后 [{numbered_entries}] 的题录文本与源书目不符")
        if expected_reference_links is not None:
            urls = [targets.get(link.get(R + "id")) for link in paragraph.iter(W + "hyperlink")]
            if urls != list(expected_reference_links[i]):
                raise ValueError(f"文后 [{numbered_entries}] 的链接目标与源书目不符")
        if share and hidden.strip():
            raise ValueError("分享稿含隐藏的书目信息")
        if not share and hidden.strip() not in (reference_marker(key), f"Undermind: {key}"):
            raise ValueError(f"文后 [{numbered_entries}] 的隐藏引用键与源稿 {key!r} 不符")
        if len(bookmarks) != 1 or bookmarks[0].get(W + "name") != f"ref_{numbered_entries}":
            raise ValueError(f"文后 [{numbered_entries}] 缺少对应的唯一书签")
        bookmark_id = bookmarks[0].get(W + "id")
        if bookmark_id is None or bookmark_id in reference_ids:
            raise ValueError(f"文后 [{numbered_entries}] 书签标识缺失或重复")
        reference_ids.add(bookmark_id)

    if not seen_heading or numbered_entries != len(keys):
        raise ValueError(f"文末书目不全，期望 {len(keys)} 条，读到 {numbered_entries} 条")
    if expected_text is not None:
        check_text(expected_text, actual_text)
    starts = Counter(b.get(W + "id") for b in body.iter(W + "bookmarkStart"))
    ends = Counter(b.get(W + "id") for b in body.iter(W + "bookmarkEnd"))
    if any(starts[i] != 1 or ends[i] != 1 for i in reference_ids):
        raise ValueError("文末书目的书签重复或缺少结束位置")
    if list(dict.fromkeys(n for _, n in occurrences)) != list(range(1, len(keys) + 1)):
        raise ValueError("正文和表格引文的首次出现次序与文末书目不一致，或有未引用的书目")
    if expected_citations is not None:
        expected = list(expected_citations)
        if occurrences != expected:
            index = next((i for i, pair in enumerate(zip(expected, occurrences))
                          if pair[0] != pair[1]), min(len(expected), len(occurrences)))
            want = expected[index] if index < len(expected) else "结束"
            got = occurrences[index] if index < len(occurrences) else "结束"
            raise ValueError(f"第 {index + 1} 处引文与源稿不符：期望 {want}，Word 中为 {got}")
    if expected_cells is not None:
        for cell in sorted(actual_cells.keys() | expected_cells.keys()):
            if actual_cells.get(cell, []) != list(expected_cells.get(cell, [])):
                t, r, c = cell
                raise ValueError(f"表 {t} 第 {r} 行第 {c} 列的引用位置或编号与源稿不符")
