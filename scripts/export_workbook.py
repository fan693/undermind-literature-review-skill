"""Render the checked matrix, experiments, and screening decisions to XLSX."""

import math

from experiment_evidence import COMPARISON_FIELDS
from ledger import sync_papers
from paper_identity import source_link

NO_COMPARISONS = "本次未登记结构化实验对照。逐篇记录见核心文献证据表。"


def add_sheet(book, title, headers, rows, *, links=None):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    sheet = book.create_sheet(title)
    sheet.freeze_panes = "B2"
    sheet.sheet_view.showGridLines = False
    widths = []
    for col, heading in enumerate(headers, 1):
        width = 18 if heading in ("引用键", "首轮排名", "年份", "相关分", "筛选结果", "原文链接") else 37
        widths.append(width)
        sheet.column_dimensions[get_column_letter(col)].width = width

    def write_row(index, row):
        height = 26
        for column, value in enumerate(row, 1):
            cell = sheet.cell(index, column)
            if isinstance(value, str):
                if len(value) > 32767:
                    raise ValueError(f"{title} {cell.coordinate} 的文本超过 Excel 单元格上限")
                # Import literal data even if a source title starts with a formula prefix.
                cell.value = value
                cell.data_type = "s"
                lines = sum(max(1, math.ceil(len(line.encode("utf-8")) / (widths[column - 1] * 1.25)))
                            for line in value.splitlines())
                height = max(height, 16 * lines + 10)
            else:
                cell.value = value
            if index == 1:
                cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="184758")
            elif index % 2 == 0:
                cell.fill = PatternFill("solid", fgColor="EFF5F8")
            if links and column == len(row) and index > 1 and links.get(row[0]):
                cell.hyperlink = links[row[0]]
                cell.font = Font(color="165A8A", underline="single")
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        sheet.row_dimensions[index].height = min(409, height)

    write_row(1, headers)
    for index, row in enumerate(rows, 2):
        write_row(index, row)
    sheet.auto_filter.ref = sheet.dimensions


def screening_rows(papers, snapshot):
    sync_papers({"papers": {}}, snapshot, snapshot=True)
    seen = set()
    decisions = {"include": "纳入", "exclude": "排除", "candidate": "待筛选"}
    pdf_status = {True: "有", False: "无", None: "未知"}
    for row in snapshot:
        key = row["cite_key"]
        if key not in papers or key in seen:
            raise ValueError(f"检索快照含台账外或重复的引用键 {key}")
        seen.add(key)
        paper = papers[key]
        yield [key, row.get("rank"), row["title"], row.get("year"), row.get("relevance"),
               pdf_status[row.get("remote_pdf")], decisions[paper["screening"]], paper.get("reason")]
    for key, paper in papers.items():
        if key not in seen:
            yield [key, paper.get("rank"), paper["title"], paper.get("year"), paper.get("relevance"),
                   pdf_status[paper.get("remote_pdf")], decisions[paper["screening"]], paper.get("reason")]


def workbook(path, papers, rows, comparisons, snapshot):
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)
    columns = list(dict.fromkeys(name for cells in rows.values() for name in cells
                                 if name not in ("引用键", "cite_key", "原文链接")))
    links = {}
    core = []
    for key, cells in rows.items():
        if key not in papers or papers[key]["screening"] != "include":
            raise ValueError(f"矩阵中的 {key} 未登记为纳入论文")
        links[key] = source_link(papers[key])
        core.append([key, *(cells.get(name) for name in columns), "打开原文" if links[key] else ""])
    add_sheet(book, "核心文献证据", ["引用键", *columns, "原文链接"], core, links=links)

    experiments = []
    for row in comparisons["comparisons"]:
        sources = row["sources"]
        group = comparisons["groups"][row["group_id"]]
        positions = [f"{s['cite_key']} · {s['version_id']} · {s['experiment_ref']} · {s['basis']} · {s['locator']}"
                     for s in sources]
        experiments.append([", ".join(s["cite_key"] for s in sources), row["claim_id"],
                            comparisons["claims"][row["claim_id"]], row["group_id"],
                            "已确认" if group["status"] == "confirmed" else "待核",
                            *(row[k] for k in COMPARISON_FIELDS), "\n".join(positions), group["identity"]])
    if experiments:
        add_sheet(book, "实验对照", ["引用键", "结论编号", "结论", "实验组", "独立性", "样本", "条件",
                                    "指标及单位", "基线", "结果", "版本与位置", "分组依据"], experiments)
    else:
        add_sheet(book, "实验对照", ["记录范围"], [[NO_COMPARISONS]])
    add_sheet(book, "原始排名与筛选", ["引用键", "首轮排名", "论文题名", "年份", "相关分", "平台 PDF",
                                        "筛选结果", "筛选理由"], screening_rows(papers, snapshot))
    book.save(path)
