"""Reproducible student bundle from the same clean commit as the two distributions."""

from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "tools")]
import build_chrome_service
import releases


def build(output, root=ROOT):
    with TemporaryDirectory() as temp:
        result = releases.build(Path(temp), root)
        skill = next(Path(temp).glob("*-skill.zip")).read_bytes()
    files = releases.read_archive(BytesIO(skill))
    metadata = releases.verify(files)
    commit, browser = build_chrome_service.package(root)
    if result["commit"] != commit or metadata["commit"] != commit:
        raise ValueError("Source changed while packaging")
    if not files.get("references/cqu.md", b"").strip():
        raise ValueError("Missing library instructions")
    payload = {"skill.zip": skill}
    with ZipFile(BytesIO(browser)) as service:
        for name in service.namelist():
            payload[name] = service.read(name)
    # Only these two public files may be added outside the two verified packages.
    for name in ("README.md", "install.py"):
        path = "tools/cqu/" + name
        tree = subprocess.check_output(["git", "--no-replace-objects", "ls-tree", commit,
                                        "--", path], cwd=root)
        if not tree.startswith(b"100644 blob "):
            raise ValueError("Missing or unsafe " + path)
        payload[name] = subprocess.check_output(["git", "--no-replace-objects", "show",
                                                 commit + ":" + path], cwd=root)
    payload["SHA256SUMS"] = "".join(
        f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(payload.items())
    ).encode()
    stream = BytesIO()
    with ZipFile(stream, "w") as archive:
        for name, data in sorted(payload.items()):
            info = ZipInfo("undermind-cqu/" + name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, data, compress_type=ZIP_DEFLATED)
    output.mkdir(parents=True, exist_ok=True)
    path = output / f"undermind-cqu-{metadata['version']}-{commit[:12]}.zip"
    data = stream.getvalue()
    digest = sha256(data).hexdigest()
    sums = path.with_suffix(".zip.sha256")
    if sums.exists() or sums.is_symlink():
        raise ValueError("Choose an unused destination")
    with path.open("xb") as package:
        package.write(data)
    with sums.open("x", encoding="ascii") as checksum:
        checksum.write(digest + "  " + path.name + "\n")
    return dict(file=path.name, sha256=digest, commit=commit)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 -BS tools/build_cqu_bundle.py OUTPUT_DIRECTORY")
    try:
        print(json.dumps(build(Path(sys.argv[1]))))
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
