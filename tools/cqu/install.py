"""Install only the verified local review skill, using its normal installer."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
from zipfile import BadZipFile

ROOT = Path(__file__).resolve().parent
NAME = "undermind-literature-review"


def main():
    parser = argparse.ArgumentParser(description="重庆大学同学包 · 安装综述技能，浏览器服务另选")
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    parser.add_argument("--target", type=Path, default=home / "skills" / NAME,
                        help="技能目录，末级须为 undermind-literature-review")
    parser.add_argument("--preview", action="store_true", help="仅核对和预览")
    parser.add_argument("--expect", help="升级前预览得到的 before.digest")
    args = parser.parse_args()
    os.umask(0o077)
    archive = ROOT / "skill.zip"
    if archive.is_symlink() or not archive.is_file():
        sys.exit("缺少配套的 skill.zip，请重新解压完整安装包。")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest + "  skill.zip" not in (ROOT / "SHA256SUMS").read_text().splitlines():
        sys.exit("skill.zip 校验失败，未安装。请重新取得可信的安装包。")

    # Import the exact release's installer without extracting executable files into the target.
    sys.path.insert(0, str(archive) + "/" + NAME + "/scripts")
    from distribution import install
    from releases import read_archive, verify

    metadata = verify(read_archive(archive))
    if metadata["kind"] != "skill":
        sys.exit("请使用技能包。")
    target = args.target.expanduser()
    if target.name != NAME or target.resolve().is_relative_to(ROOT):
        sys.exit("请将技能安装到解压目录外的独立技能目录。")
    if not args.preview:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    elif not target.parent.exists():
        print(json.dumps(dict(action="install", target=str(target), after=metadata, applied=False),
                         ensure_ascii=False, indent=2))
        return
    plan = install(archive, target, apply=not args.preview, expect=args.expect)
    print(json.dumps(plan, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ImportError, BadZipFile, ValueError) as error:
        sys.exit(str(error))
