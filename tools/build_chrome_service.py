"""Export just the optional desktop service from the current Git commit."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
SOURCE = "tools/chrome-service/"
NAME = "undermind-review-chrome"
FILES = ("README.md", "bridge.mjs", "manage.py", "package.json", "package-lock.json", "test_bridge.mjs")
DOCUMENTS = ("LICENSE", "THIRD_PARTY_NOTICES.md")


def package(root):
    def git(*args):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root)

    commit = git("rev-parse", "HEAD").strip().decode("ascii")
    paths = {SOURCE + name for name in FILES} | set(DOCUMENTS)
    tree = git("ls-tree", "-r", "-z", commit, "--", SOURCE, *DOCUMENTS)
    objects = {}
    for item in tree.split(b"\0"):
        if not item:
            continue
        meta, name = item.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if mode != b"100644" or kind != b"blob" or name.decode() not in paths:
            raise ValueError("Unexpected service file or mode. Check the tracked service directory.")
        objects[name.decode()] = oid.decode("ascii")
    if set(objects) != paths or git("diff", "--name-only", commit, "--", SOURCE, *DOCUMENTS):
        raise ValueError("Commit the required service files and documents before building.")
    data = {Path(file).name: git("cat-file", "blob", oid) for file, oid in objects.items()}
    package_json = json.loads(data["package.json"])
    if package_json["name"] != NAME or not package_json["private"]:
        raise ValueError("Unexpected service metadata")
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, content in sorted(data.items()):
            entry = ZipInfo(NAME + "/" + name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, content, compress_type=ZIP_DEFLATED)
    return commit, stream.getvalue()


def build(folder):
    commit, data = package(ROOT)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{NAME}-{commit[:12]}.zip"
    with path.open("xb") as out:
        out.write(data)
    checksum = sha256(data).hexdigest() + "  " + path.name
    with path.with_suffix(".zip.sha256").open("x", encoding="ascii") as out:
        out.write(checksum + "\n")
    print(checksum)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 -BS tools/build_chrome_service.py OUTPUT_DIRECTORY")
    try:
        build(Path(sys.argv[1]))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
