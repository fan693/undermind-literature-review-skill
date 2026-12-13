"""Locate, initialize and inspect a project without loading document exporters."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import uuid

from experiment_evidence import mapping
from ledger import included_status, nonempty_text, read_state, state_lock, write_state
from pdf_archive import literature_root, project_directory, readable_name
from review_checks import FILES, audit_status, fingerprint, questions_for, validate_screening
from review_io import check_binding, read_json as load
import search_audit
from synthesis import MARKER


def locate_project(question, identity):
    """Find explicit collection bindings and late-bound ledgers without moving either."""
    root = literature_root()
    title = readable_name(question, 120, "综述")
    question_hash = sha256(question.encode()).hexdigest()[:12]
    default = root / f"{title} [{question_hash}]" / "Research"
    matches = []
    for path in root.glob("*/Research/review.json"):
        project = path.parent
        if (project / "manuscript.md").exists() and (project.parent / "Papers").is_dir():
            continue
        if any(p.is_symlink() for p in (path, project, project.parent, project / "state.json")):
            continue
        try:
            plan = mapping(load(path), "review.json")
        except (ValueError, OSError):
            # A broken unrelated project must not prevent initialization.
            if project == default:
                raise
            continue
        if plan.get("question") != question:
            continue
        state_file = project / "state.json"
        binding = read_state(state_file) if state_file.exists() else plan
        check_binding(plan, binding)
        if all(binding.get(k, v) == v for k, v in identity.items()):
            matches.append(project)
    if len(matches) > 1:
        raise ValueError("存在多个匹配课题，请指定原目录：" + "、".join(map(str, sorted(matches))))
    if matches:
        return matches[0]
    if not identity:
        return default
    # Preserve the original workspace-based layout, including pre-plan projects.
    collection = project_directory(identity, Path(title)) / "Research"
    if not (collection / "review.json").exists():
        return collection
    # Different questions may legitimately share one platform collection.
    key = sha256(json.dumps([question, identity], sort_keys=True).encode()).hexdigest()[:12]
    return root / f"{title} [{key}]" / "Research"


def init(args):
    question = nonempty_text(args.question, "question").strip()
    if bool(args.workspace) != bool(args.source):
        raise ValueError("按平台项目建目录时同时提供 --workspace 和 --source")
    if args.purpose != "review" and (args.min_references is not None or args.template):
        raise ValueError("--min-references 和 --template 仅适用于独立综述")
    if args.min_references is not None and args.min_references < 0:
        raise ValueError("--min-references 须为非负整数")
    identity = {}
    if args.workspace:
        identity = {"workspace_id": str(uuid.UUID(args.workspace)), "source": nonempty_text(args.source, "source")}
    project = args.project.expanduser().resolve() if args.project else locate_project(question, identity)
    if not args.project and (project.is_symlink() or project.parent.is_symlink()):
        raise ValueError("课题目录不能是符号链接，请核对实际目录")
    project.mkdir(parents=True, exist_ok=True)
    path = project / "review.json"
    state_file = project / "state.json"
    with state_lock(path), state_lock(state_file):
        state = read_state(state_file) if state_file.exists() else None
        if state:
            check_binding(identity, state)
        if path.exists():
            plan = mapping(load(path), "review.json")
            if not identity or plan.get("question") != question:
                raise ValueError(f"已有研究计划，使用 status 续做：{path}")
            check_binding(plan, identity)
            if state is None and "workspace_id" not in plan:
                # Explicit binding before the first sync. Once a ledger exists
                # it supplies the binding and the audited plan remains untouched.
                write_state(path, {**plan, **identity})
            return {"project": str(project), "plan": str(path), "resumed": True, "next": "使用 status 续做"}
        plan = {"schema_version": 2, "id": str(uuid.uuid4()), "question": question,
                "purpose": args.purpose, "selection": args.selection, "scope": "",
                "inclusion": "", "exclusion": "", "questions": [{"id": "Q1", "text": question, "queries": []}]}
        if args.purpose == "review":
            minimum = args.min_references
            if minimum is None:
                minimum = 0 if args.selection == "fixed" else 40
            plan["formal_review"] = {"template": args.template or "standard", "min_references": minimum}
        plan.update(identity)
        template = None
        if plan.get("formal_review", {}).get("template") == "standard":
            from review_quality import scaffold
            template = scaffold()
        write_state(path, plan)
        if template:
            try:
                with (project / "draft.md").open("x", encoding="utf-8") as output:
                    output.write(template)
            except FileExistsError:
                pass  # A previous manuscript or symlink is never replaced.
    return {"project": str(project), "plan": str(path), "next": "补充范围、纳排标准和各子问题的检索式"}


def status(project):
    if not project.is_dir():
        raise ValueError(f"未找到课题目录：{project}")
    info = {"project": str(project), "files": [name for name in FILES if (project / name).exists()]}
    tasks = []
    plan = None
    if "review.json" in info["files"]:
        try:
            candidate = load(project / "review.json")
            if isinstance(candidate, dict) and candidate.get("formal_review") is not None:
                info["formal_review"] = candidate["formal_review"]
            questions_for(candidate)
            plan = candidate
        except ValueError as exc:
            tasks.append(str(exc))
    else:
        tasks.append("尚无 V2 计划，旧稿可直接沿用原导出命令")
    if "state.json" in info["files"]:
        state = read_state(project / "state.json")
        if plan:
            try:
                validate_screening(plan, state)
            except ValueError as exc:
                tasks.append(str(exc))
        papers = state["papers"]
        report = search_audit.status(state)
        info["screening"] = dict(Counter(p["screening"] for p in papers.values()))
        info["included"] = included_status(papers, project)
        info["search"] = {k: report[k] for k in ("scope", "checks", "counts", "providers") if k in report}
        if info["screening"].get("candidate"):
            tasks.append("按选文方式核对待筛候选")
        if info["included"]["gaps"]["fulltext_unread"]:
            tasks.append("核对纳入论文未读全文的原因和阅读等级")
    else:
        tasks.append("创建台账或定位原课题的 state.json")
    tasks.extend(f"准备 {name}" for name in ("matrix.md", "references.json", "synthesis.json", "draft.md")
                 if name not in info["files"])
    info["audit"] = "missing"
    if not (project / "review-audit.json").exists():
        tasks.append("运行 check 后独立审读")
    else:
        try:
            draft = project / "draft.md"
            used = set(MARKER.findall(draft.read_text(encoding="utf-8-sig"))) if draft.exists() else set()
            info["audit"] = audit_status(project, fingerprint(project), used, plan)
            if info["audit"] == "stale":
                tasks.append("审后材料有变化，重新核对 check 结果")
            elif info["audit"] != "pass":
                tasks.append("处理审稿问题并复核")
        except (OSError, ValueError) as exc:
            info["audit"] = "invalid"
            tasks.append(f"复核审读记录和输入文件，{exc}")
    info["publishable"] = None  # Status never substitutes for a full manuscript check.
    info["full_check_performed"] = False
    info["pending"] = tasks
    return info
