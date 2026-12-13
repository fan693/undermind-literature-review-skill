"""Preview, install or roll back a local release without modifying a research directory."""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from pdf_archive import directory_lock
from releases import (MANIFEST, NAME, PLUGIN, ROOT, build, digest, directory, encode, hashes,
                      identify, marked_entry, node_root, read_archive, verify, verify_marketplace)
from review_io import read_json

BACKUP = f".{NAME}-backup-"


def runtime(*, apply=False):
    """Install locked Markdown dependencies once. npm ci only sees fresh staging."""
    identify(ROOT)
    target = node_root()
    plan = dict(target=str(target), action="install", applied=False)
    if target.exists():
        marked_entry(target)
        return {**plan, "action": "unchanged"}
    if not apply:
        return plan
    if not shutil.which("npm") or not shutil.which("node"):
        raise ValueError("请先安装 Node.js 22.12 以上的 22.x 和 npm")
    target.parent.mkdir(parents=True, exist_ok=True)
    with directory_lock(target.parent):
        if target.exists() or target.is_symlink():
            raise ValueError("依赖目录已变化，请重新预览")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".review-node-") as tmp:
            stage = Path(tmp) / "node"
            stage.mkdir()
            for name in ("package.json", "package-lock.json"):
                shutil.copyfile(ROOT / name, stage / name)
            result = subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                                    cwd=stage, stdout=subprocess.DEVNULL)
            if result.returncode:
                raise ValueError("npm ci 失败，请核对 Node.js 版本、网络和软件源")
            marked_entry(stage)
            stage.rename(target)
    return {**plan, "applied": True}


def snapshot(root):
    files = directory(root)
    if MANIFEST in files:
        info = verify(files)
    else:
        if ("scripts/ledger.py" not in files or not re.search(
                rf"(?m)^name:\s*{NAME}\s*$", files.get("SKILL.md", b"").decode("utf-8"))):
            raise ValueError("无法识别旧安装")
        info = {"kind": "plugin" if PLUGIN in files else "skill", "version": None}
    return {**info, "digest": digest(encode(hashes(files)))}


def target_path(path):
    path = path.expanduser()
    if path.name != NAME or path.is_symlink():
        raise ValueError(f"目标须为名为 {NAME} 的独立目录，不能使用符号链接")
    path = path.parent.resolve(strict=True) / NAME
    if ROOT == path or (path / ".git").exists():
        raise ValueError("请从独立源目录运行，不能替换仓库根目录")
    for parent in path.parents:
        marker = parent / ".git"
        if marker.is_symlink():
            raise ValueError("Git 标记为符号链接，请先核对仓库位置")
        # A truly empty ancestor marker is not a checkout. Keep walking so
        # that it cannot mask files tracked by a repository farther up.
        empty = marker.is_dir() and not any(marker.iterdir())
        if not empty and marker.exists():
            tracked = subprocess.run(["git", "-C", path.parent, "ls-files", "--", NAME], capture_output=True)
            if tracked.returncode or tracked.stdout:
                raise ValueError("无法排除 Git 管理的副本，请走仓库分支")
            break
        if parent.is_mount():
            break
    return path


def replace(target, staged, previous):
    """Use same-filesystem renames. Restore the previous tree on a failed second rename."""
    if previous:
        target.rename(previous)
    try:
        staged.rename(target)
    except BaseException:
        if previous:
            previous.rename(target)
        raise


def install(archive, target, *, apply=False, expect=None):
    target = target_path(target)
    files = read_archive(archive)
    release = verify(files)
    with directory_lock(target.parent):
        old = snapshot(target) if target.exists() else None
        new = {**release, "digest": digest(encode(hashes(files)))}
        if old and old["kind"] != new["kind"]:
            raise ValueError("技能包和插件包不能互相覆盖")
        if expect is not None and (not old or expect != old["digest"]):
            raise ValueError("当前安装与预览指纹不符")
        action = "unchanged" if old == new else ("upgrade" if old else "install")
        plan = dict(target=str(target), action=action, before=old, after=new, applied=False)
        if not apply or old == new:
            return plan
        if old and not expect:
            raise ValueError("覆盖前请预览并用 --expect 指定 before.digest")
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".review-install-") as tmp:
            staged = Path(tmp) / "next"
            for key, data in files.items():
                path = staged / key
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            if snapshot(staged) != new or (snapshot(target) if target.exists() else None) != old:
                raise ValueError("写入期间文件发生变化")
            previous = None
            if old:
                backup = Path(tempfile.mkdtemp(dir=target.parent, prefix=BACKUP))
                previous = backup / "previous"
                (backup / "receipt.json").write_bytes(encode(plan))
                plan["backup"] = str(backup)
            replace(target, staged, previous)
        return {**plan, "applied": True}


def rollback(target, backup, *, apply=False):
    target = target_path(target)
    backup = backup.expanduser()
    if (not backup.name.startswith(BACKUP) or backup.is_symlink()
            or backup.parent.resolve(strict=True) != target.parent):
        raise ValueError("请指定本次升级生成的同级备份目录")
    with directory_lock(target.parent):
        previous, receipt = backup / "previous", backup / "receipt.json"
        if receipt.is_symlink() or not previous.is_dir():
            raise ValueError("无可用的升级备份")
        saved = read_json(receipt)
        current, old = snapshot(target), snapshot(previous)
        if (not isinstance(saved, dict) or saved.get("target") != str(target)
                or current != saved.get("after") or old != saved.get("before")):
            raise ValueError("安装或备份已变化，无法回滚")
        if apply:
            removed = backup / "replaced"
            if removed.exists() or removed.is_symlink():
                raise ValueError("备份目录已使用")
            replace(target, previous, removed)
        return dict(target=str(target), action="rollback", before=current, after=old, applied=apply)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="review.py dist", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build").add_argument("destination", type=Path)
    check = commands.add_parser("verify")
    check.add_argument("path", type=Path)
    check.add_argument("--marketplace", action="store_true", help="注册前检查插件目录，拒绝依赖和缓存")
    node = commands.add_parser("runtime", help="在安装目录外准备锁定的 Markdown 依赖")
    upgrade = commands.add_parser("install")
    upgrade.add_argument("archive", type=Path)
    upgrade.add_argument("target", type=Path)
    upgrade.add_argument("--expect", help="预览返回的 before.digest")
    restore = commands.add_parser("rollback")
    restore.add_argument("target", type=Path)
    restore.add_argument("backup", type=Path)
    for command in (upgrade, restore, node):
        command.add_argument("--apply", action="store_true", help="执行变更，默认只预览")
    args = parser.parse_args(argv)
    if args.command == "build":
        result = build(args.destination.expanduser())
    elif args.command == "verify":
        path = args.path.expanduser()
        if args.marketplace:
            result = verify_marketplace(path)
        else:
            result = verify(directory(path, allow_dependencies=True) if path.is_dir() else read_archive(path))
    elif args.command == "runtime":
        result = runtime(apply=args.apply)
    elif args.command == "install":
        result = install(args.archive.expanduser(), args.target, apply=args.apply, expect=args.expect)
    else:
        result = rollback(args.target, args.backup, apply=args.apply)
    print(json.dumps(result, ensure_ascii=False, indent=2))
