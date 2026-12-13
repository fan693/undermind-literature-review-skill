#!/usr/bin/env python3
"""Run or resume one literature review from its research directory."""

import argparse
import importlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile

if __name__ == "__main__":
    # Keep an unpacked plugin tree clean when it checks its own manifest.
    sys.dont_write_bytecode = True

from pdf_archive import file_digest, literature_root, office_command
from review_checks import PURPOSES, SELECTIONS, check, fingerprint
from review_project import init, locate_project, status  # Keep the previous import paths.
from releases import CORE, PROJECT_DOCS, identify

SKILL = Path(__file__).resolve().parents[1]


COMMANDS = {
    "ledger": ("ledger", "台账与纳排记录"),
    "search": ("search_audit", "多库在线检索、题录导入和查漏记录"),
    "match": ("match_downloads", "匹配本地论文"),
    "versions": ("version_report", "论文版本报告"),
    "experiments": ("experiment_evidence", "实验对照"),
    "ieee": ("render_ieee", "IEEE 引用编号"),
    "word": ("export_word", "从已有原稿导出 Word"),
    "dist": ("distribution", "构建、核验、安装和回滚"),
}

REQUIREMENTS = {
    "check": ("markdown", "lxml", "pdftotext", "pdfinfo"),
    "word": ("markdown", "lxml", "docx"),
}
REQUIREMENTS["publish"] = REQUIREMENTS["check"] + ("docx", "openpyxl")
REQUIREMENTS["pdf"] = REQUIREMENTS["publish"] + ("soffice",)
REQUIREMENTS["tests"] = REQUIREMENTS["pdf"] + ("reportlab", "PIL", "git")


def skill_files(root):
    files = [root / name for name in CORE]
    files.extend((root / "references").glob("*.md"))
    files.extend((root / "scripts").rglob("*.py"))
    result = {str(path.relative_to(root)): file_digest(path) for path in files if path.is_file()}
    for original, target in PROJECT_DOCS.items():
        if (root / original).is_file():
            result[target] = file_digest(root / original)
    return result


def library_access(root):
    """Report the nearest existing directory without creating the library."""
    parent = root
    while not parent.exists() and parent != parent.parent:
        parent = parent.parent
    writable = parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)
    return {"writable": writable, "literature_root_exists": root.is_dir(),
            "writable_checked_at": str(parent)}


def doctor(other=None, require=None):
    root = literature_root()
    modules = ("docx", "lxml", "openpyxl", "reportlab", "PIL")
    info = {"release": identify(SKILL), "skill": str(SKILL), "literature_root": str(root),
            **library_access(root),
            "python": {name: bool(importlib.util.find_spec(name)) for name in modules},
            "tools": {name: shutil.which(name) for name in ("node", "pdftotext", "pdfinfo", "soffice", "git")}}
    try:
        info["tools"]["soffice"] = office_command()
    except ValueError as exc:
        info["tools"]["soffice"] = None
        info["pdf_error"] = str(exc)
    try:
        from manuscript import markdown_parts, markdown_runtime
        node, _, location = markdown_runtime()
        info["tools"]["node"] = node
        info["markdown_root"] = str(location)
        markdown_parts("测试", "", [])
        info["markdown"] = "ok"
    except (ImportError, ValueError, OSError) as exc:
        info["markdown"] = str(exc)
    if require:
        available = {**info["tools"], **info["python"], "markdown": info["markdown"] == "ok"}
        info["missing"] = [name for name in REQUIREMENTS[require] if not available[name]]
    if other:
        other = other.expanduser().resolve()
        if not (other / "SKILL.md").is_file():
            raise ValueError(f"未找到技能目录 {other}")
        info["other_release"] = identify(other)
        local, remote = skill_files(SKILL), skill_files(other)
        info["different_files"] = sorted(k for k in local.keys() | remote.keys() if local.get(k) != remote.get(k))
    return info


def deliver(args):
    project = args.project.expanduser().resolve()
    report, manuscript = check(project)
    if args.command == "check":
        return report
    blockers = report.get("formal_review", {}).get("blockers", [])
    if blockers:
        raise ValueError("独立综述尚未达到定稿要求，请核对" + "、".join(blockers))
    if report["audit"] != "pass":
        raise ValueError(f"需对当前版本完成独立审读：{report['audit']}，见 review-audit.json")
    from publish_review import publish
    with tempfile.TemporaryDirectory(prefix="review-") as tmp:
        draft = Path(tmp) / "manuscript.md"
        draft.write_text(manuscript, encoding="utf-8")
        result = publish(project, args.destination.expanduser().absolute(), draft, pdf=args.pdf,
                         expected_digest=report["digest"], share=args.share)
    return {**result, "digest": report["digest"]}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    parser.add_argument("--version", action="store_true", help="显示当前版本和安装包提交")
    for name, (_, help_text) in COMMANDS.items():
        commands.add_parser(name, help=help_text)
    diagnostics = commands.add_parser("doctor")
    diagnostics.add_argument("--compare", type=Path)
    diagnostics.add_argument("--require", choices=REQUIREMENTS)
    interim = commands.add_parser("interim", help="保留核验缺口并导出带标识的本地阶段稿")
    interim.add_argument("project", type=Path)
    interim.add_argument("output", type=Path)
    style = commands.add_parser("typeset", help="用本地 CSL 和可选 Word 样式另排已审稿件")
    style.add_argument("project", type=Path)
    style.add_argument("output", type=Path)
    style.add_argument("--csl", type=Path, required=True)
    style.add_argument("--reference-doc", type=Path)
    if (SKILL / "scripts" / "discovery.py").is_file():
        from discovery import add_command
        add_command(commands)
    start = commands.add_parser("init")
    start.add_argument("project", type=Path, nargs="?")
    start.add_argument("--question", required=True)
    start.add_argument("--workspace")
    start.add_argument("--source")
    start.add_argument("--purpose", choices=PURPOSES, default="review", help="新课题默认撰写独立学术综述")
    start.add_argument("--min-references", type=int, help="独立综述实引下限，默认 40，固定清单默认不设下限")
    start.add_argument("--template", choices=("standard", "custom"), help="自定独立综述版式时选 custom")
    start.add_argument("--selection", choices=SELECTIONS, default="purposeful")
    for command in ("status", "check", "publish", "index"):
        sub = commands.add_parser(command)
        sub.add_argument("project", type=Path)
        if command == "publish":
            sub.add_argument("destination", type=Path)
            sub.add_argument("--pdf", action="store_true")
            sub.add_argument("--share", action="store_true", help="仅打包成稿，省略台账、论文原文和工作表")
        if command == "index":
            sub.add_argument("database", type=Path, nargs="?", default=literature_root() / "reviews.sqlite3")
    find = commands.add_parser("find")
    find.add_argument("database", type=Path, nargs="?", default=literature_root() / "reviews.sqlite3")
    find.add_argument("query")
    try:
        if argv == ["--version"]:
            release = identify(SKILL)
            print(release["version"] or "legacy", release.get("commit", release["kind"]))
            return 0
        if argv and argv[0] in COMMANDS:
            module, _ = COMMANDS[argv[0]]
            return importlib.import_module(module).main(argv[1:])
        args = parser.parse_args(argv)
        if args.command == "doctor":
            result = doctor(args.compare, args.require)
        elif args.command == "interim":
            from bibliography import interim
            result = interim(args)
        elif args.command == "typeset":
            from bibliography import typeset
            result = typeset(args)
        elif args.command == "discover":
            from discovery import discover
            result = discover(args)
        elif args.command == "init":
            result = init(args)
        elif args.command == "status":
            result = status(args.project.expanduser().resolve())
        elif args.command in ("index", "find"):
            import catalogue
            if args.command == "index":
                result = catalogue.sync(args.project, args.database)
            else:
                result = catalogue.find(args.database, args.query)
        else:
            result = deliver(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.command == "discover" and result["outcome"] == "incomplete":
            return 2
        if args.command == "doctor" and result.get("missing"):
            return 1
    except (ValueError, OSError, ImportError, sqlite3.Error) as exc:
        parser.exit(1, f"review: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
