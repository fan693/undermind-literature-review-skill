"""Shared manuscript preflight. Independent of the Word and Excel libraries."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from lxml import html

from render_ieee import MANUAL_CITATION, number_citations


@dataclass
class Manuscript:
    body: html.HtmlElement
    entries: list
    keys: list
    rows: dict
    trace: list
    cited_cells: dict


MARK = re.compile(r"\ue000(\d+)\ue001")
HEADINGS = tuple("h" + str(i) for i in range(1, 7))


def markdown_runtime():
    """Resolve from the installation, never from a research directory."""
    executable = shutil.which("node")
    skill = Path(__file__).resolve().parents[1]
    # Older standalone exports also work with only the four Word scripts.
    if (skill / "package-lock.json").is_file():
        from releases import marked_entry, node_root
        external = node_root()
        if external.exists() or os.environ.get("UNDERMIND_NODE_ROOT"):
            if not executable:
                raise ValueError("请将 Node.js 22.12 以上的 22.x 加入 PATH")
            return executable, marked_entry(external).as_uri(), external
    if not (skill / ".agents/plugins/marketplace.json").exists():
        for parent in Path(__file__).resolve().parents:
            if executable and (parent / "node_modules/marked/package.json").is_file():
                return executable, "marked", parent
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    for runtime in (Path(sys.prefix).parent / "node", cache / "codex-runtimes/codex-primary-runtime/dependencies/node"):
        node = runtime / "bin/node"
        module = runtime / "node_modules/marked/lib/marked.esm.js"
        if node.is_file() and module.is_file():
            return str(node), module.as_uri(), runtime
    raise ValueError("请安装 Node.js 22.12 以上的 22.x，并运行 python3 scripts/review.py dist runtime --apply")


def markdown_parts(draft, matrix, entries):
    """Parse GFM as data without fetching linked resources."""
    executable, package, node_cwd = markdown_runtime()
    program = """
import fs from 'node:fs';
const {marked} = await import(process.argv[1]);
const [draft,matrix,refs] = JSON.parse(fs.readFileSync(0,'utf8'));
const options = {gfm:true};
console.log(JSON.stringify([marked.parse(draft,options),marked.parse(matrix,options),
                            refs.map(ref => marked.parseInline(ref,options))]));
"""
    try:
        result = subprocess.run(
            [executable, "--input-type=module", "-e", program, package],
            input=json.dumps([draft, matrix, entries], ensure_ascii=False), text=True,
            cwd=node_cwd, capture_output=True, timeout=60,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("Markdown 解析超时") from None
    if result.returncode:
        raise ValueError(f"Markdown 解析失败，检查 {node_cwd} 下的 marked。\n" + result.stderr.strip())
    body, matrix_html, refs = json.loads(result.stdout)

    def fragment(raw):
        return html.fragment_fromstring(raw, create_parent="div")

    return fragment(body), fragment(matrix_html), [fragment(raw) for raw in refs]


def matrix_rows(root):
    """Yield each paper's original key and columns, skipping comparison tables."""
    locations = {}
    found = False
    for table_number, table in enumerate(root.iter("table"), 1):
        headings = table.findall("./thead/tr/th")
        cols = []
        for i, heading in enumerate(headings):
            label = re.sub(r"[\s_`-]+", "", heading.text_content()).casefold()
            if any(word in label for word in ("引用键", "引文键", "原始键", "citekey", "citationkey")):
                cols.append(i)
        if not cols:
            continue
        if len(cols) != 1:
            raise ValueError("请在证据矩阵中保留一个明确的引用键列")
        found = True
        labels = [visible_text(heading).strip() for heading in headings]
        for row_number, row in enumerate(table.findall("./tbody/tr"), 1):
            cells = row.findall("./td")
            if cols[0] >= len(cells):
                raise ValueError("矩阵行缺少引用键单元格")
            cell = cells[cols[0]]
            value = cell.text_content().strip()
            # Legacy format: [1] [Key](DOI) · Paper title. Dedicated column: Key or [Key].
            name = re.fullmatch(r"(?:\[([^\[\]\s]+)\]|([^\[\]\s]+))", value)
            if name is None:
                name = re.match(r"^\[\d+\]\s*\[?([\w.:-]+)\]?(?=\s|$|·)", value)
            if name is None:
                raise ValueError(f"矩阵引用键不明确：{value!r}。请将该列写成单个原键，如 Smith24")
            key = next(key for key in name.groups() if key)
            location = f"表 {table_number} 数据行 {row_number}"
            if key in locations:
                raise ValueError(f"证据矩阵引用键 {key} 重复出现在{locations[key]}、{location}。每篇纳入论文保留一行。")
            locations[key] = location
            yield key, {name: visible_text(cell).strip() for name, cell in zip(labels, cells)}
    if not found:
        raise ValueError("证据矩阵中缺少带“引用键”或 cite_key 表头的 Markdown 表格")


def matrix_row_keys(root):
    return {key for key, _ in matrix_rows(root)}


def parse_manuscript(draft, refs, matrix):
    if "\ue000" in draft or "\ue001" in draft:
        raise ValueError("草稿含保留的私用区引用字符")
    source_numbers = []

    def marker(group):
        source_numbers.extend(group)
        return ", ".join(f"\ue000{n}\ue001" for n in group)

    marked_body, keys = number_citations(draft, refs, marker)
    if not keys:
        raise ValueError("综述未提交引用标记。请在正文或表格中使用 {{cite:原键}}")
    body, matrix_html, entries = markdown_parts(marked_body, matrix, [refs[k] for k in keys])
    rows = dict(matrix_rows(matrix_html))
    matrix_keys = set(rows)
    missing = [k for k in keys if k not in matrix_keys]
    if missing:
        raise ValueError("证据矩阵缺少引用键行：" + ", ".join(missing))
    trace = []
    for block in body:
        if not isinstance(block.tag, str):
            continue
        if block.tag in HEADINGS and block.text_content().strip() == "参考文献":
            raise ValueError("工作稿请只含正文；参考文献区由导出器统一生成")
        for match in MARK.finditer(block.text_content()):
            trace.append(("table" if block.tag == "table" else "body", int(match[1])))
        # Remove generated markers first; any surviving numeric citation is handwritten.
        for paragraph in ([block] if block.tag != "table" else block.xpath(".//th|.//td")):
            visible = "".join(paragraph.xpath(".//text()[not(ancestor::code)]"))
            for link in paragraph.iter("a"):
                if MARK.search(link.text_content()):
                    raise ValueError("请将引用标记放在外部链接文字之外")
            for code in paragraph.iter("code"):
                if MARK.search(code.text_content()):
                    raise ValueError("请将引用标记放在行内代码之外")
            raw = MANUAL_CITATION.search(MARK.sub(" ", visible))
            if raw:
                raise ValueError(f"{'表格' if block.tag == 'table' else '正文'}出现手写引文 {raw[0]}，请改成 {{{{cite:原键}}}}")
    if source_numbers != [number for _, number in trace]:
        raise ValueError("有引用位于不可见的 Markdown 内容中；请将引用移到普通正文或表格单元格")
    cited_cells = {}
    for table_index, table in enumerate(body.iter("table"), 1):
        for row_index, row in enumerate(table.xpath("./thead/tr|./tbody/tr"), 1):
            for col_index, cell in enumerate(row, 1):
                numbers = [int(n) for n in MARK.findall(cell.text_content())]
                if numbers:
                    cited_cells[table_index, row_index, col_index] = numbers
    return Manuscript(body, entries, keys, rows, trace, cited_cells)


def visible_text(node):
    return "".join(" " if hasattr(x, "tag") else x for x in node.xpath(".//text() | .//br"))


def source_text(body, *, cited_only=False):
    """Map paragraph numbers and physical cell addresses to text, in reading order."""
    expected = {}
    position = table_index = 0
    for block in body:
        if not isinstance(block.tag, str) or block.tag == "hr":
            continue
        if block.tag == "table":
            if not cited_only:
                table_index += 1
                for row, tr in enumerate(block.xpath("./thead/tr|./tbody/tr"), 1):
                    for column, cell in enumerate(tr, 1):
                        expected[table_index, row, column] = MARK.sub(r"[\1]", visible_text(cell))
            continue
        items = block if block.tag in ("ul", "ol", "blockquote") else (block,)
        for number, node in enumerate(items, int(block.get("start", "1")) if block.tag == "ol" else 1):
            text = visible_text(node)
            if block.tag == "ol":
                text = f"{number}. {text}"
            if text.strip():
                position += 1
                if not cited_only or MARK.search(text):
                    expected[position] = MARK.sub(r"[\1]", text)
    return expected


def cited_body_paragraphs(body):
    return source_text(body, cited_only=True)
