#!/usr/bin/env python3
"""Check experiment comparisons against an Undermind ledger and report distinct groups."""

import argparse
import html
import json
from pathlib import Path

from ledger import nonempty_text, read_state
from paper_identity import paper_identities
from paper_versions import edition_evidence, inventory
from review_io import read_json


COMPARISON_FIELDS = ("sample", "conditions", "metric", "baseline", "result")
STATUSES = {"confirmed": "confirmed_groups", "unresolved": "unresolved_groups"}
BASIS_LABELS = {"fulltext": "全文", "abstract": "据摘要", "excerpt": "已核片段"}


def mapping(value, where):
    if not isinstance(value, dict):
        raise ValueError(f"{where} 应为 JSON 对象")
    return value


def known_key(record, name, choices, where):
    key = nonempty_text(record.get(name), f"{where}.{name}")
    if key not in choices:
        raise ValueError(f"{where}.{name} 无对应记录：{key}")
    return key


def build_report(evidence, papers, directory):
    mapping(evidence, "实验对照")
    claims = mapping(evidence.get("claims"), "claims")
    groups = mapping(evidence.get("groups"), "groups")
    for key, title in claims.items():
        nonempty_text(key, "claim ID")
        nonempty_text(title, f"claims.{key}")
    for key, group in groups.items():
        nonempty_text(key, "group ID")
        mapping(group, f"groups.{key}")
        nonempty_text(group.get("identity"), f"groups.{key}.identity")
        known_key(group, "status", STATUSES, f"groups.{key}")
    rows = evidence.get("comparisons")
    if not isinstance(rows, list):
        raise ValueError("comparisons 应为数组")

    # Count only groups and papers used by an actual comparison, including on partial runs.
    by_claim = {key: {field: set() for field in ("papers", *STATUSES.values())}
                for key in claims}
    representative, _ = paper_identities(papers)
    versions = {}
    assigned = {}
    comparisons = []
    for index, row in enumerate(rows):
        where = f"comparisons[{index}]"
        mapping(row, where)
        claim_id = known_key(row, "claim_id", claims, where)
        group_id = known_key(row, "group_id", groups, where)
        status = groups[group_id]["status"]
        for field in COMPARISON_FIELDS:
            nonempty_text(row.get(field), f"{where}.{field}")
        if not isinstance(row.get("sources"), list) or not row["sources"]:
            raise ValueError(f"{where}.sources 需含至少一处原文依据")
        summary = by_claim[claim_id]
        sources = []
        for i, source in enumerate(row["sources"]):
            location = f"{where}.sources[{i}]"
            mapping(source, location)
            key = known_key(source, "cite_key", papers, location)
            if papers[key].get("screening") != "include":
                raise ValueError(f"{location} 只能使用纳入论文：{key}")
            if key not in versions:
                versions[key] = inventory(papers[key], directory)
            view = versions[key]
            version = known_key(source, "version_id", view["versions"], location)
            edition = view["versions"][version]
            level = edition_evidence(papers[key], view, version)
            # V2 allowed located supplementary editions without an explicit reading level.
            if "evidence" not in edition and version != view["cited_version"] and edition.get("locator"):
                level = papers[key].get("evidence")
            basis = source.get("basis", level)
            if not isinstance(basis, str) or basis not in BASIS_LABELS:
                raise ValueError(f"{location} 缺少已核阅读依据：{key}。若实际读到原文片段，请标记 excerpt 并给出位置。")
            if ((basis == "fulltext" and level != "fulltext")
                    or (basis == "abstract" and level not in ("abstract", "fulltext"))):
                raise ValueError(f"{location} 的依据 {basis} 超出台账中 {key} 的阅读等级 {level}")
            if version != view["cited_version"] and basis != "excerpt" and not edition.get("locator"):
                raise ValueError(f"{location} 补证版本没有阅读定位，需核读后登记或标明 excerpt")
            nonempty_text(source.get("locator"), f"{location}.locator")
            ref = nonempty_text(source.get("experiment_ref"), f"{location}.experiment_ref").strip()
            if status == "confirmed":
                previous = assigned.setdefault((representative[key], ref), group_id)
                if previous != group_id:
                    raise ValueError(f"{key} 的 {ref} 同时属于两个已确认实验组：{previous}、{group_id}")
            sources.append({**source, "basis": basis, "version_label": edition["label"]})
            summary["papers"].add(key)
        summary[STATUSES[status]].add(group_id)
        comparisons.append({**row, "sources": sources})

    totals = {field: set() for field in ("papers", *STATUSES.values())}
    for summary in by_claim.values():
        for field, all_values in totals.items():
            all_values.update(summary[field])
            summary[field] = sorted(summary[field])
        summary["counts"] = {field: len(summary[field]) for field in totals}
        summary["counts"]["papers"] = len({representative[key] for key in summary["papers"]})
    totals["papers"] = {representative[key] for key in totals["papers"]}
    return {"counts": {field: len(values) for field, values in totals.items()},
            "by_claim": by_claim, "claims": claims, "groups": groups,
            "comparisons": comparisons}


def cell(value):
    """Keep literal measurements, identifiers and source text inside one Markdown cell."""
    escaped = html.escape(value, quote=False)
    for char in ("\\", "|", "`", "*", "_", "[", "]", "~"):
        escaped = escaped.replace(char, f"&#{ord(char)};")
    return "<br>".join(escaped.splitlines())


def count_text(counts):
    return (f"涉及论文 {counts['papers']} 篇，已确认实验 {counts['confirmed_groups']} 组，"
            f"独立性待核 {counts['unresolved_groups']} 组。")


def markdown(report):
    lines = ["## 关键结论的实验对照", "", count_text(report["counts"])]
    rows_by_claim = {key: [] for key in report["claims"]}
    for row in report["comparisons"]:
        rows_by_claim[row["claim_id"]].append(row)

    for claim_id, title in report["claims"].items():
        lines.extend(["", f"### {cell(claim_id)}　{cell(title)}", "",
                      count_text(report["by_claim"][claim_id]["counts"])])
        rows = rows_by_claim[claim_id]
        for status, heading in (("confirmed", "已确认实验"), ("unresolved", "独立性待核")):
            selected = [row for row in rows if report["groups"][row["group_id"]]["status"] == status]
            if not selected:
                continue
            lines.extend(["", f"**{heading}**", "",
                          "| 实验组 | 样本 | 条件 | 指标 | 基线 | 结果 | 原文依据 |",
                          "| --- | --- | --- | --- | --- | --- | --- |"])
            for row in selected:
                cells = [cell(row["group_id"]), *(cell(row[field]) for field in COMPARISON_FIELDS)]
                sources = []
                for src in row["sources"]:
                    label = src["version_label"]
                    sources.append(cell(f"{src['cite_key']} · {src['experiment_ref']} · "
                                        f"{src['version_id']}（{label}） · {BASIS_LABELS[src['basis']]} · {src['locator']}"))
                cells.append("<br>".join(sources))
                lines.append("| " + " | ".join(cells) + " |")

    used = dict.fromkeys(row["group_id"] for row in report["comparisons"])
    if used:
        lines.extend(["", "### 实验分组依据", "", "| 实验组 | 状态 | 核对依据 |",
                      "| --- | --- | --- |"])
    for group_id in used:
        group = report["groups"][group_id]
        status = "已确认" if group["status"] == "confirmed" else "独立性待核"
        lines.append(f"| {cell(group_id)} | {status} | {cell(group['identity'])} |")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="review.py experiments" if argv is not None else None,
                                     description="从已核原文的实验对照复算独立实验组数")
    parser.add_argument("state", type=Path, help="项目 state.json")
    parser.add_argument("experiments", type=Path, help="实验对照 JSON")
    parser.add_argument("--format", choices=("markdown", "json"), default="markdown")
    args = parser.parse_args(argv)
    try:
        evidence = read_json(args.experiments)
        state = read_state(args.state)
        report = build_report(evidence, state["papers"], args.state.parent)
        print(markdown(report) if args.format == "markdown"
              else json.dumps(report, ensure_ascii=False, indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
