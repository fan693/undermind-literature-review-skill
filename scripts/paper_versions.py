"""Per-paper material, the cited edition and independently verifiable figure/table gaps."""

import hashlib
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from pdf_archive import archive_pdf, file_digest, read_pdf_info

MIRRORS = {"version": "label", "source_url": "source_url", "locator": "locator",
           "upload_rights": "upload_rights", "rights_basis": "rights_basis"}
RIGHTS = ("unknown", "permitted", "local_only")
FORMATS = ("pdf", "html")
EVIDENCE = ("none", "metadata", "abstract", "fulltext")


def edition_evidence(paper, view, identifier):
    """A V2 ledger only recorded the reading level of the current edition."""
    edition = view["versions"].get(identifier, {})
    fallback = paper.get("evidence", "none") if identifier == view["cited_version"] else "none"
    return edition.get("evidence", fallback)


def work_evidence(paper):
    levels = [paper.get("evidence", "none"), paper.get("unassigned_evidence", "none")]
    levels.extend(v.get("evidence", "none") for v in paper.get("versions", {}).values())
    return max(levels, key=EVIDENCE.index)


def local_file(directory, value):
    return directory / Path(value).expanduser()


def legacy_version(paper):
    path = paper.get("local_pdf") or ""
    source = paper.get("source_url") or ""
    # A URL in a candidate's metadata alone does not establish which edition was read.
    if not (path or paper.get("version") or (source and paper.get("locator"))):
        return None
    return {
        "label": paper.get("version") or "历史阅读版本（版次待核）",
        "format": "pdf" if path else "unknown",
        "local_path": path, "source_url": source, "sha256": "",
        "locator": paper.get("locator") or "",
        "upload_rights": paper.get("upload_rights", "unknown"),
        "rights_basis": paper.get("rights_basis") or "",
    }


def inventory(paper, directory, *, hash_legacy=False):
    """Compatibility view. Reading a pre-inventory ledger never writes a migration."""
    if "versions" in paper:
        versions = {key: version.copy() for key, version in paper["versions"].items()}
        cited = paper.get("cited_version")
    else:
        legacy = legacy_version(paper)
        versions = {"legacy": legacy} if legacy else {}
        locator = (paper.get("locator") or "").strip().casefold()
        read = paper.get("evidence")
        traceable = (read == "fulltext" and bool(locator or paper.get("version"))
                     or read == "abstract" and ("摘要" in locator or "abstract" in locator))
        cited = "legacy" if legacy and traceable else None
    if hash_legacy:
        for version in versions.values():
            if version.get("local_path") and not version.get("sha256"):
                try:
                    path = local_file(directory, version["local_path"])
                    if path.is_file():
                        version["sha256"] = file_digest(path)
                except (OSError, ValueError, RuntimeError):
                    pass  # The historical path may be offline; retain its bibliographic record.
    gaps = {k: {**v, "missing_in": list(v.get("missing_in", []))}
            for k, v in paper.get("figure_table_gaps", {}).items()}
    return {"versions": versions, "cited_version": cited, "figure_table_gaps": gaps}


def hydrate(paper, directory, *, hash_legacy=False):
    paper.update(inventory(paper, directory, hash_legacy=hash_legacy))


def version_for(paper, version_id):
    try:
        return paper["versions"][version_id]
    except KeyError:
        raise ValueError(f"版本不存在：{version_id}") from None


def mirror_cited(paper):
    version = version_for(paper, paper["cited_version"])
    for flat, field in MIRRORS.items():
        paper[flat] = version.get(field, "unknown" if field == "upload_rights" else "")
    paper["local_pdf"] = version.get("local_path", "") if version.get("format") == "pdf" else ""


def register_version(paper, directory, *, label, local_path="", source_url="", format="pdf",
                     sha256="", locator="", upload_rights="unknown", rights_basis="", prefer_local=False):
    """Register a verified material; returns its durable ID, never selects new content."""
    if not label.strip() or format not in FORMATS or upload_rights not in RIGHTS:
        raise ValueError("请提供版本名称、有效格式（pdf/html）和许可状态")
    if not local_path and not source_url.strip():
        raise ValueError("版本至少需要本地文件或稳定来源链接")
    if sha256 and not local_path:
        raise ValueError("校验 SHA-256 需要实际本地文件")
    digest = ""
    if local_path:
        local_path = str(local_path)
        path = local_file(directory, local_path)
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"版本文件不存在或为空：{path}")
        if format == "pdf":
            read_pdf_info(path)
        digest = file_digest(path)
        if sha256 and sha256.lower() != digest:
            raise ValueError("SHA-256 与实际版本文件不一致")
    hydrate(paper, directory, hash_legacy=True)
    versions = paper["versions"]
    if digest:
        root = directory.resolve()
        actual_path = path.resolve()
        for identifier, version in versions.items():
            old_path = local_file(directory, version["local_path"]) if version.get("local_path") else None
            if version.get("sha256") != digest:
                if old_path and old_path.resolve() == actual_path:
                    raise ValueError("已登记路径上的文件内容发生变化；将新增版本归档到独立路径并核对旧文件")
                continue
            try:
                current = (old_path is not None and old_path.is_file() and
                           (old_path.resolve() == actual_path or file_digest(old_path) == digest))
            except (OSError, ValueError, RuntimeError):
                current = False
            prefer_archived = (current and root not in old_path.resolve().parents
                               and root in actual_path.parents)
            if not current or prefer_archived or prefer_local:
                version["local_path"] = local_path
                if identifier == paper.get("cited_version"):
                    mirror_cited(paper)
            return identifier
        identifier = "sha256-" + digest
    else:
        def stable_url(value):
            parts = urlsplit(value.strip())
            return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), parts.path or "/",
                               parts.query, parts.fragment))

        material = (format, stable_url(source_url), label.strip())
        for identifier, version in versions.items():
            if not version["local_path"] and material == (
                    version["format"], stable_url(version["source_url"]), version["label"]):
                return identifier
        identity = "\n".join(material).encode("utf-8")
        base = "url-" + hashlib.sha256(identity).hexdigest()
        identifier = base
        suffix = 1
        while identifier in versions:  # A prior edit may have renamed the original label.
            suffix += 1
            identifier = f"{base}-{suffix}"
    versions[identifier] = {
        "label": label.strip(), "format": format, "local_path": local_path, "sha256": digest,
        "evidence": "none",
        "source_url": source_url.strip(), "locator": locator.strip(), "upload_rights": upload_rights,
        "rights_basis": rights_basis.strip(),
    }
    return identifier


def edit_version(paper, identifier, updates):
    version = version_for(paper, identifier)
    if not updates or any(not value.strip() for value in updates.values()):
        raise ValueError("请提供要补正的非空版本字段")
    if set(updates) - set(MIRRORS.values()):
        raise ValueError("补正版本仅接受版次、来源、原文位置和许可字段")
    if "upload_rights" in updates and updates["upload_rights"] not in RIGHTS:
        raise ValueError("未知的许可状态")
    version.update({k: v.strip() for k, v in updates.items()})
    if identifier == paper.get("cited_version"):
        mirror_cited(paper)


def select_version(paper, identifier, locator, evidence=None):
    version = version_for(paper, identifier)
    if not locator.strip():
        raise ValueError("选定综述引用版本时须填写该版本的原文位置")
    if evidence is not None and evidence not in EVIDENCE:
        raise ValueError("无效的版本阅读等级")
    previous = paper.get("cited_version")
    if previous:
        prior = version_for(paper, previous)
        prior.setdefault("evidence", paper.get("evidence", "none"))
    elif paper.get("evidence", "none") != "none":
        # Some legacy records have a work-level reading but no named edition.
        paper["unassigned_evidence"] = paper["evidence"]
    version["locator"] = locator.strip()
    version["evidence"] = evidence or version.get("evidence", "none")
    paper["evidence"] = version["evidence"]
    paper["cited_version"] = identifier
    mirror_cited(paper)


def update_selected_fields(paper, before, directory, changed):
    """Keep flat progress updates compatible and avoid changing a stored file's identity."""
    if "versions" not in paper:
        return
    selected = paper.get("cited_version")
    if selected and "evidence" in changed:
        version_for(paper, selected)["evidence"] = paper["evidence"]
    fields = set(changed) & (set(MIRRORS) | {"local_pdf"})
    if not fields:
        return
    if not paper["versions"]:
        # An early missing-figure entry may exist before the first local or online edition.
        flat = {key: val for key, val in paper.items() if key != "versions"}
        paper.update(inventory(flat, directory))
        return
    if not selected:
        if any(paper.get(field) != before.get(field) for field in fields):
            raise ValueError("请先用 version-select 选定引用版本，再记录其原文位置或许可")
        return
    version = version_for(paper, selected)
    if "local_pdf" in fields and paper.get("local_pdf", "") != before.get("local_pdf", ""):
        path = paper["local_pdf"]
        if not (path and version.get("format") == "pdf" and version.get("sha256")
                and file_digest(local_file(directory, path)) == version["sha256"]):
            raise ValueError("更换引用文件请先 version-add，再 version-select，保留原版和页码")
        version["local_path"] = path
    for flat, field in MIRRORS.items():
        if flat in fields:
            version[field] = paper[flat]


def gap_action(paper, args):
    gaps = paper["figure_table_gaps"]
    gap_id = args.gap_id
    if not gap_id.strip():
        raise ValueError("缺口 ID 不能为空")
    gap = gaps.get(gap_id)
    if args.command == "gap-add":
        if not args.label.strip():
            raise ValueError("缺口须注明实际图号或表号")
        for identifier in args.missing_in:
            version_for(paper, identifier)
            if gap and gap["status"] == "verified" and gap["version_id"] == identifier:
                raise ValueError("该版已有该图表的核实记录；如原判断有误，请先 gap-reopen")
        if gap:
            if (gap["kind"], gap["label"]) != (args.kind, args.label.strip()):
                raise ValueError("缺口 ID 已指向另一项图表，请核对或另取 ID")
            if args.detail is not None:
                gap["detail"] = args.detail.strip()
        else:
            gaps[gap_id] = {"kind": args.kind, "label": args.label.strip(),
                            "detail": (args.detail or "").strip(), "status": "pending",
                            "version_id": "", "locator": "", "missing_in": []}
        gap = gaps[gap_id]
        gap["missing_in"] = list(dict.fromkeys([*gap["missing_in"], *args.missing_in]))
        return
    if not gap:
        raise ValueError(f"没有对应的缺口：{gap_id}")
    if args.command == "gap-reopen":
        gap.update(status="pending", version_id="", locator="")
        if args.detail is not None:
            gap["detail"] = args.detail.strip()
        return
    version_for(paper, args.version_id)
    if not args.locator.strip():
        raise ValueError("核实图表后须写明该版本的实际原文位置")
    gap.update(status="verified", version_id=args.version_id, locator=args.locator.strip())
    gap["missing_in"] = [identifier for identifier in gap["missing_in"] if identifier != args.version_id]


def configure_cli(commands):
    cmd = commands.add_parser("versions", help="列出单篇的版本、引用版和逐项图表缺口")
    cmd.add_argument("cite_key")
    for op in ("version-add", "version-edit"):
        cmd = commands.add_parser(op, help="登记文件/在线版本" if op.endswith("add") else "补正版本元数据")
        cmd.add_argument("cite_key")
        if op.endswith("edit"):
            cmd.add_argument("version_id")
        else:
            cmd.add_argument("--file", default="", dest="local_path", help="本地路径，相对于台账或绝对路径")
            cmd.add_argument("--format", choices=FORMATS, default="pdf")
            cmd.add_argument("--sha256", default="", help="可选的预期文件摘要")
        cmd.add_argument("--label", required=op.endswith("add"))
        cmd.add_argument("--source-url")
        cmd.add_argument("--locator")
        cmd.add_argument("--upload-rights", choices=RIGHTS)
        cmd.add_argument("--rights-basis")
    cmd = commands.add_parser("version-select", help="明确选择综述实际引用版本并更新其页码")
    cmd.add_argument("cite_key")
    cmd.add_argument("version_id")
    cmd.add_argument("--locator", required=True)
    cmd.add_argument("--evidence", choices=EVIDENCE, help="明确登记此版核读等级，省略时沿用该版记录")
    for op in ("gap-add", "gap-resolve", "gap-reopen"):
        cmd = commands.add_parser(op)
        cmd.add_argument("cite_key")
        cmd.add_argument("gap_id")
        if op == "gap-resolve":
            cmd.add_argument("--version", dest="version_id", required=True)
            cmd.add_argument("--locator", required=True)
        else:
            cmd.add_argument("--detail")
            if op == "gap-add":
                cmd.add_argument("--missing-in", action="append", default=[], metavar="VERSION_ID",
                                 help="已实际核对且缺这张图/表的版本，可重复")
                cmd.add_argument("--kind", choices=("figure", "table"), required=True)
                cmd.add_argument("--label", required=True)


def apply_command(paper, directory, args, *, archive_folder=None):
    if args.command == "version-add":
        identifier = register_version(paper, directory, label=args.label, local_path=args.local_path,
                                      source_url=args.source_url or "", format=args.format, sha256=args.sha256,
                                      locator=args.locator or "", upload_rights=args.upload_rights or "unknown",
                                      rights_basis=args.rights_basis or "")
        result = {"cite_key": args.cite_key, "version_id": identifier}
        if args.format == "pdf" and args.local_path and archive_folder is not None:
            version = version_for(paper, identifier)
            archive = archive_pdf(local_file(directory, args.local_path), archive_folder, args.cite_key,
                                  paper.get("title") or args.cite_key, version["sha256"])
            version["local_path"] = str(archive)
            if identifier == paper.get("cited_version"):
                mirror_cited(paper)
            result["local_path"] = str(archive)
        return result
    hydrate(paper, directory)
    if args.command == "version-select":
        select_version(paper, args.version_id, args.locator, args.evidence)
    elif args.command == "version-edit":
        changes = {name: getattr(args, name) for name in MIRRORS.values() if getattr(args, name) is not None}
        edit_version(paper, args.version_id, changes)
    else:
        gap_action(paper, args)
    return {"cite_key": args.cite_key, **inventory(paper, directory)}
