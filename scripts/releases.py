"""Build and verify the two distributions from one committed source tree."""

from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile, ZipInfo
import zlib

from review_io import read_json, unique_keys

ROOT = Path(__file__).resolve().parents[1]
NAME = "undermind-literature-review"
PLUGIN = ".codex-plugin/plugin.json"
MARKETPLACE = ".agents/plugins/marketplace.json"
MARKETPLACE_TEMPLATE = ".codex-plugin/marketplace.template.json"
MANIFEST = "RELEASE.json"
# Older installers only accept Markdown under references/. Keep one source
# of truth in the checkout and translate the paths when building a package.
PROJECT_DOCS = {
    "LICENSE": "references/LICENSE.md",
    "THIRD_PARTY_NOTICES.md": "references/THIRD_PARTY_NOTICES.md",
    "SECURITY.md": "references/SECURITY.md",
    "CONTRIBUTING.md": "references/CONTRIBUTING.md",
}
PLUGIN_FILES = {PLUGIN, ".mcp.json", MARKETPLACE, f"skills/{NAME}/SKILL.md", "README.md"}
CORE = {"SKILL.md", "agents/openai.yaml", "package.json", "package-lock.json",
        "requirements.txt", "requirements-dev.txt", "requirements-check.txt"}
MODULES = {
    "catalogue", "distribution", "experiment_evidence", "export_pdf", "export_word", "export_workbook",
    "ledger", "manuscript", "match_downloads", "paper_identity", "paper_versions", "pdf_archive",
    "publish_review", "releases", "render_ieee", "review", "review_checks", "review_io", "review_project",
    "search_audit", "synthesis", "verify_word", "version_report",
}
REQUIRED = CORE | {f"scripts/{name}.py" for name in MODULES} | {"references/workflow.md"}
ONLINE = {"scripts/search_sources.py", "scripts/search_online.py", "scripts/scholar.py"}
V25 = {"scripts/discovery.py", "scripts/review_quality.py", "scripts/bibliography.py",
       "references/formal-review.md", "references/automation.md"}
MAX_BYTES = 16 * 1024 * 1024


def allowed(path):
    return path in REQUIRED | ONLINE | V25 | PLUGIN_FILES or bool(re.fullmatch(
        r"(?:references/[\w.-]+\.md|scripts/tests/test_[\w-]+\.py)", path))


def digest(data):
    return sha256(data).hexdigest()


def node_root():
    """Keep npm outside the release tree, including Codex's plugin cache."""
    override = os.environ.get("UNDERMIND_NODE_ROOT")
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute():
            raise ValueError("UNDERMIND_NODE_ROOT 须为绝对路径")
    else:
        lock = digest((ROOT / "package-lock.json").read_bytes())
        path = Path.home() / ".local/share" / NAME / "node" / lock[:16]
    if path.is_symlink() or path.resolve().is_relative_to(ROOT):
        raise ValueError("请在技能目录外使用独立的 Node 依赖目录")
    return path.resolve()


def marked_entry(path):
    module = path / "node_modules/marked"
    entry = module / "lib/marked.esm.js"
    expected = read_json(ROOT / "package-lock.json")["packages"]["node_modules/marked"]["version"]
    if entry.is_file() and (module / "package.json").is_file() and entry.resolve().is_relative_to(path):
        package = read_json(module / "package.json")
        if isinstance(package, dict) and package.get("name") == "marked" and package.get("version") == expected:
            return entry
    raise ValueError(f"{path} 缺少匹配的 marked {expected}，请指定新的外部目录并运行 review.py dist runtime --apply")


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys)


def hashes(files):
    return {key: digest(data) for key, data in files.items()}


def version_of(config):
    if not isinstance(config, dict) or config.get("name") != NAME or not re.fullmatch(
            r"\d+\.\d+\.\d+", str(config.get("version", ""))):
        raise ValueError("分发名称或版本号无效")
    return config["version"]


def identify(root):
    if (root / MANIFEST).exists():
        return verify(directory(root, allow_dependencies=True))
    if (root / PLUGIN).is_file():
        return {"kind": "source", "version": version_of(read_json(root / PLUGIN))}
    return {"kind": "legacy", "version": None}


def verify(files):
    if MANIFEST not in files:
        raise ValueError("缺少 RELEASE.json")
    meta = decode(files[MANIFEST])
    version_of(meta)
    kind = meta.get("kind")
    if meta.get("schema") != 1 or kind not in ("skill", "plugin") or not re.fullmatch(
            r"(?:[0-9a-f]{40}|[0-9a-f]{64})", str(meta.get("commit", ""))):
        raise ValueError("无效的分发清单")
    payload = {k: v for k, v in files.items() if k != MANIFEST}
    names = set(payload)
    if tuple(map(int, meta["version"].split("."))) >= (2, 2, 2):
        for required in PROJECT_DOCS.values():
            if not payload.get(required, b"").strip():
                raise ValueError(f"分发包缺少项目说明文件或文件为空 {required}")
    if tuple(map(int, meta["version"].split("."))) >= (2, 5, 0) and not V25 <= names:
        raise ValueError("V2.5 检索、模板或书目模块缺失")
    modern = tuple(map(int, meta["version"].split("."))) >= (2, 3, 0)
    if (modern and not ONLINE <= names) or (not modern and names & ONLINE):
        raise ValueError("在线检索模块与分发版本不一致")
    if (not REQUIRED <= names or not all(map(allowed, names))
            or names & PLUGIN_FILES != (PLUGIN_FILES if kind == "plugin" else set())):
        raise ValueError("分发内容缺失、混用或含额外文件")
    if kind == "plugin" and version_of(decode(payload[PLUGIN])) != meta["version"]:
        raise ValueError("插件与分发版本不一致")
    if meta.get("files") != hashes(payload):
        raise ValueError("分发文件的 SHA-256 与清单不一致")
    return {key: meta[key] for key in ("kind", "version", "commit")}


def directory(root, *, allow_dependencies=False, marketplace=False):
    """Reject unknown files on replacement, even if another copy of this skill has them."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"需要实际目录 {root}")
    result = {}

    def fail(error):
        raise error

    for folder, dirs, files in os.walk(root, onerror=fail):
        for name in dirs[:] + files:
            path = Path(folder) / name
            key = path.relative_to(root).as_posix()
            if path.is_symlink():
                raise ValueError(f"安装目录含符号链接 {key}")
            if name in dirs:
                if marketplace and name == "__pycache__":
                    raise ValueError(f"注册目录含缓存 {key}，请在新目录准备插件包")
                if key in (".venv", "node_modules") and allow_dependencies and not marketplace:
                    dirs.remove(name)
                elif key not in ("agents", "references", "scripts", "scripts/tests", "scripts/__pycache__",
                                 "scripts/tests/__pycache__", ".agents", ".agents/plugins", ".codex-plugin",
                                 "skills", f"skills/{NAME}"):
                    raise ValueError(f"安装目录含额外目录 {key}，请保留原目录并分开安装")
                continue
            if not path.is_file():
                raise ValueError(f"安装目录含非常规文件 {key}")
            if not marketplace and path.parent.name == "__pycache__" and path.suffix == ".pyc":
                continue
            if not allowed(key) and key != MANIFEST:
                raise ValueError(f"安装目录含额外文件 {key}")
            result[key] = path.read_bytes()
    return result


def verify_marketplace(root):
    """Codex copies the entire marketplace source, including ignored files."""
    files = directory(root, marketplace=True)
    release = verify(files)
    if release["kind"] != "plugin":
        raise ValueError("注册市场需要独立的插件包目录")
    validate_marketplace(files[MARKETPLACE])
    return release


def validate_marketplace(data):
    config = decode(data)
    plugins = config.get("plugins") if isinstance(config, dict) else None
    if (not isinstance(plugins, list) or len(plugins) != 1 or not isinstance(plugins[0], dict)
            or plugins[0].get("name") != NAME
            or plugins[0].get("source") != {"source": "local", "path": "./"}):
        raise ValueError("插件市场只允许引用当前分发目录内的单个插件")


def read_archive(path):
    files = {}
    total = 0
    try:
        with ZipFile(path) as archive:
            for info in archive.infolist():
                key = info.filename.removeprefix(NAME + "/")
                mode = stat.S_IFMT(info.external_attr >> 16)
                total += info.file_size
                if (key == info.filename or info.orig_filename != info.filename or key in files
                        or mode not in (0, stat.S_IFREG) or total > MAX_BYTES
                        or (key != MANIFEST and not allowed(key))):
                    raise ValueError(f"安装包条目无效 {info.filename}")
                files[key] = archive.read(info)
    except (BadZipFile, RuntimeError, zlib.error, EOFError) as exc:
        raise ValueError(f"无法读取安装包 {path}") from exc
    verify(files)
    return files


def pack(source, kind, commit):
    version = version_of(decode(source[PLUGIN]))
    files = {k: v for k, v in source.items() if kind == "plugin" or k not in PLUGIN_FILES}
    files[MANIFEST] = encode(dict(schema=1, kind=kind, name=NAME, version=version,
                                  commit=commit, files=hashes(files)))
    verify(files)
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for name in sorted(files):
            info = ZipInfo(f"{NAME}/{name}")
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | 0o644) << 16
            archive.writestr(info, files[name], compress_type=ZIP_DEFLATED, compresslevel=9)
    data = buffer.getvalue()
    read_archive(BytesIO(data))
    return f"{NAME}-{version}-{kind}.zip", data


def build(destination, root=ROOT):
    def git(*args):
        result = subprocess.run(["git", "-C", root, *args], capture_output=True)
        if result.returncode:
            raise ValueError(result.stderr.decode(errors="replace"))
        return result.stdout

    if not (root / ".git").exists() or git("status", "--porcelain"):
        raise ValueError("请从独立仓库的干净提交构建")
    commit = git("rev-parse", "HEAD").decode().strip()
    source = {}
    with ZipFile(BytesIO(git("archive", "--format=zip", commit))) as archive:
        for info in archive.infolist():
            # Never ship a registerable marketplace at the checkout root.
            if info.filename == MARKETPLACE:
                raise ValueError("源码根目录不能含可直接注册的市场清单")
            if info.filename in PROJECT_DOCS.values():
                raise ValueError(f"保留的分发路径 {info.filename}，请编辑根目录中的原件")
            key = PROJECT_DOCS.get(info.filename, info.filename)
            if key == MARKETPLACE_TEMPLATE:
                key = MARKETPLACE
            if allowed(key):
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise ValueError(f"不得打包符号链接 {info.filename}")
                source[key] = archive.read(info)
    if PLUGIN not in source or MARKETPLACE not in source:
        raise ValueError("当前提交缺少插件版本配置或市场模板")
    validate_marketplace(source[MARKETPLACE])
    if "README.md" in source:
        for original, target in PROJECT_DOCS.items():
            source["README.md"] = source["README.md"].replace(
                f"]({original})".encode(), f"]({target})".encode())
    outputs = dict(pack(source, kind, commit) for kind in ("skill", "plugin"))
    sums = {name: digest(data) for name, data in outputs.items()}
    outputs["SHA256SUMS"] = "".join(f"{value}  {name}\n" for name, value in sums.items()).encode()
    destination.mkdir(parents=True, exist_ok=True)
    for name, data in outputs.items():
        path = destination / name
        if path.is_symlink() or (path.exists() and path.read_bytes() != data):
            raise ValueError(f"拒绝覆盖已有发布文件 {path}")
    for name, data in outputs.items():
        path = destination / name
        if not path.exists():
            with path.open("xb") as stream:
                stream.write(data)
    return {"commit": commit, "sha256": sums}
