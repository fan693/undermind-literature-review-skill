#!/usr/bin/env python3
"""Print the included papers' versions, selected sources, and figure/table evidence as Markdown."""

import argparse
from pathlib import Path
import sys

from ledger import read_state
from paper_identity import paper_identities
from paper_versions import inventory


def row(*cells):
    def cell(value):
        return " ".join(str(value).splitlines()).replace("\\", "\\\\").replace("|", "\\|")
    return "| " + " | ".join(cell(value) for value in cells) + " |"


def report(state, directory):
    versions = []
    gaps = []
    representative, _ = paper_identities(state["papers"])
    included, cited = set(), set()
    pending = verified = 0
    papers = sorted(state["papers"].items(),
                    key=lambda item: (item[1].get("rank") or float("inf"), item[0]))
    for key, paper in papers:
        if paper["screening"] != "include":
            continue
        included.add(representative[key])
        view = inventory(paper, directory)
        selected = view["cited_version"]
        if selected:
            cited.add(representative[key])
        paper_name = f'{key} · {paper["title"]}'
        if not view["versions"]:
            versions.append(row(paper_name, "尚未登记", "—", "尚未选版", "—", "—"))
        for version_id, version in view["versions"].items():
            source = " · ".join(filter(None, (version.get("local_path"), version.get("source_url"))))
            usage = "尚未选版" if selected is None else ("选用" if selected == version_id else "—")
            versions.append(row(paper_name, version_id, version["label"], usage,
                                source or "—", version.get("locator") or "—"))
        for gap_id, gap in view["figure_table_gaps"].items():
            is_verified = gap["status"] == "verified"
            verified += is_verified
            pending += not is_verified
            gaps.append(row(key, gap_id, gap["label"], gap.get("detail") or "—",
                            ", ".join(gap.get("missing_in", [])) or "—", "已核" if is_verified else "待核",
                            gap.get("version_id") or "—", gap.get("locator") or "—"))

    lines = [
        "# 纳入论文的版本与图表记录", "",
        f"纳入 {len(included)} 篇，已登记综述引用版本 {len(cited)} 篇。已登记的图表缺口中，"
        f"{pending} 项待核，{verified} 项已有补证位置。", "",
        "## 各篇版本与综述选用情况", "",
        row("论文", "版本 ID", "版本说明", "综述引用", "本地位置或来源", "原文位置"),
        row(*(["---"] * 6)), *versions, "",
        "## 图表核读记录", "",
    ]
    if gaps:
        lines.extend([row("引用键", "缺口 ID", "图表", "缺少的内容", "已核实缺失的版本 ID", "状态", "补证版本 ID", "补证位置"),
                      row(*(["---"] * 8)), *gaps])
    else:
        lines.append("当前没有登记具体图表缺口。仍可在核读时补登记。")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="review.py versions" if argv is not None else None,
                                     description=__doc__)
    parser.add_argument("state", type=Path, help="本次综述的 state.json")
    args = parser.parse_args(argv)
    try:
        path = args.state.resolve()
        print(report(read_state(path), path.parent))
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
