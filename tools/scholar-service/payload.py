"""Allowlisted service payload shared by the Git exporter and installer."""

import hashlib
import json

NAME = "undermind-scholar-mail"
SOURCE = "tools/scholar-service/"
CORE = (
    "ledger",
    "paper_identity",
    "paper_versions",
    "pdf_archive",
    "review_io",
    "scholar",
    "search_audit",
    "search_online",
    "search_sources",
)
FILES = (
    "manage.py",
    "payload.py",
    "merge.py",
    "gmail_reader.py",
    "imap_reader.py",
    "schedule.py",
    "watch.py",
    "README.md",
)
DOCS = ("LICENSE", "SECURITY.md", "THIRD_PARTY_NOTICES.md")
PATHS = {
    **{SOURCE + k: k for k in FILES},
    **{k: k for k in DOCS},
    **{f"scripts/{k}.py": f"core/{k}.py" for k in CORE},
}


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def manifest(files, version):
    return (
        json.dumps(
            dict(name=NAME, version=version, files={k: checksum(v) for k, v in files.items()}),
            sort_keys=True,
            indent=2,
        )
        + "\n"
    ).encode()


def checked(root):
    record = root / "PACKAGE.json"
    if record.is_symlink() or not record.is_file():
        raise ValueError("missing package")
    expected = set(PATHS.values()) | {"PACKAGE.json"}
    paths = list(root.rglob("*"))
    if (
        root.is_symlink()
        or any(p.is_symlink() or (not p.is_file() and p != root / "core") for p in paths)
        or {p.relative_to(root).as_posix() for p in paths if p.is_file()} != expected
    ):
        raise ValueError("unexpected service files")
    files = {k: (root / k).read_bytes() for k in expected - {"PACKAGE.json"}}
    version = json.loads(record.read_bytes())["version"]
    if manifest(files, version) != record.read_bytes():
        raise ValueError("package checksum")
    return version


def source_files(location):
    if (location / "PACKAGE.json").exists():
        checked(location)
        return {k: (location / k).read_bytes() for k in [*PATHS.values(), "PACKAGE.json"]}
    repo = location.parents[1]
    files = {}
    for path, key in PATHS.items():
        p = repo / path
        if p.is_symlink() or p.resolve() != p or not p.is_file():
            raise ValueError("source file")
        files[key] = p.read_bytes()
    v = json.loads((repo / ".codex-plugin/plugin.json").read_bytes())["version"]
    files["PACKAGE.json"] = manifest(files, v)
    return files
