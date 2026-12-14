"""Export the optional Scholar mail service. No working-directory files enter the ZIP."""

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/scholar-service"))
from payload import NAME, PATHS, SOURCE, checksum, manifest


def build(folder, root=ROOT):
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root)

    if git("status", "--porcelain"):
        raise ValueError("Commit changes before building")
    commit = git("rev-parse", "HEAD").decode().strip()
    config = ".codex-plugin/plugin.json"
    files = {}
    tree = git(
        "ls-tree",
        "-r",
        "-z",
        commit,
        "--",
        SOURCE,
        config,
        *[k for k in PATHS if not k.startswith(SOURCE)],
    )
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        path = name.decode()
        if mode != b"100644" or kind != b"blob" or path not in {*PATHS, config}:
            raise ValueError("Unexpected service file or mode")
        files[path] = git("cat-file", "blob", oid)
    if set(files) != {*PATHS, config}:
        raise ValueError("Incomplete service source")
    version = json.loads(files[config])["version"]
    data = {k: files[p] for p, k in PATHS.items()}
    data["PACKAGE.json"] = manifest(data, version)
    stream = BytesIO()
    with ZipFile(stream, "w") as z:
        for name, content in sorted(data.items()):
            info = ZipInfo(NAME + "/" + name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, content, compress_type=ZIP_DEFLATED)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{NAME}-{version}-{commit[:12]}.zip"
    with path.open("xb") as f:
        f.write(stream.getvalue())
    digest = checksum(stream.getvalue()) + "  " + path.name
    with path.with_suffix(".zip.sha256").open("x", encoding="utf8") as f:
        f.write(digest + "\n")
    return digest


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 -BS tools/build_scholar_service.py OUTPUT_DIRECTORY")
    print(build(Path(sys.argv[1])))
