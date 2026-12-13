"""User-browsable, content-checked PDF copies grouped by Undermind collection."""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unicodedata
from contextlib import contextmanager


def signature(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns


def office_command():
    """Use the first runnable LibreOffice installation, even with broken PATH shims."""
    errors = []
    seen = set()
    for name in ("soffice", "libreoffice"):
        program = shutil.which(name)
        if not program or Path(program).resolve() in seen:
            continue
        seen.add(Path(program).resolve())
        try:
            probe = subprocess.run([program, "--version"], capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(f"{program} {exc}")
            continue
        if not probe.returncode:
            return program
        message = probe.stderr.decode("utf-8", "replace").strip()[:250]
        errors.append(f"{program} 退出码 {probe.returncode} {message}")
    raise ValueError("生成 PDF 需要可运行的 LibreOffice " + " / ".join(errors))


def poppler(tool, *arguments):
    # Prefer matching binaries when the PATH also contains a different Poppler build.
    text_bin = shutil.which("pdftotext")
    sibling = Path(text_bin).with_name(tool) if text_bin else None
    program = str(sibling) if sibling and sibling.is_file() else shutil.which(tool)
    if not program:
        raise ValueError(f"缺少 Poppler 的 {tool}")
    try:
        result = subprocess.run([program, *arguments], capture_output=True, timeout=30,
                                env={**os.environ, "LC_ALL": "C"})
    except subprocess.TimeoutExpired:
        raise ValueError(f"{tool} 读取 PDF 超时") from None
    if result.returncode:
        reason = result.stderr.decode("utf-8", "replace").strip()[:160]
        raise ValueError(f"{tool} 无法读取该 PDF：{reason}")
    return result.stdout.decode("utf-8", "replace")


def check_pdf_structure(path):
    """Cheap header and trailer check, also available when inspecting an old ledger."""
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError(f"文件未识别为 PDF：{path}")
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 4096))
        if b"%%EOF" not in stream.read():
            raise ValueError(f"缺少 PDF 文件结束标记：{path}")


def read_pdf_info(path):
    """Confirm a complete PDF with readable pages; scanned pages need no text layer."""
    check_pdf_structure(path)
    info = poppler("pdfinfo", str(path.resolve()))
    if not re.search(r"^Pages:\s+[1-9]\d*\s*$", info, re.M):
        raise ValueError(f"无法确认 PDF 页数：{path}")
    return info


def file_digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def readable_name(value, limit, fallback):
    value = unicodedata.normalize("NFC", value)
    value = "".join(" " if unicodedata.category(char).startswith("C") else char for char in value)
    value = re.sub(r'[<>:"/\\|?*]+', " ", value)
    value = " ".join(value.split()).encode("utf-8")[:limit].decode("utf-8", "ignore")
    return value.strip(" .") or fallback


def existing_project(root, suffix):
    if not root.is_dir():
        return None
    matches = [path for path in root.iterdir() if path.name.endswith(suffix)]
    if len(matches) > 1 or any(path.is_symlink() or not path.is_dir() for path in matches):
        raise ValueError(f"文献目录中的课题标识有冲突，请核对：{root} 中的 {suffix.strip()}")
    return matches[0] if matches else None


def literature_root():
    return Path(os.environ.get("UNDERMIND_PDF_ROOT") or Path.home() / "bigdata" / "文献").expanduser().resolve()


def project_directory(state, directory, root=None):
    """Find the collection's absolute folder without creating it (also used by dry runs)."""
    root = Path(root).expanduser().resolve() if root else literature_root()
    identity = json.dumps([state["workspace_id"], state["source"]], ensure_ascii=False).encode("utf-8")
    suffix = " [" + hashlib.sha256(identity).hexdigest()[:12] + "]"
    previous = existing_project(root, suffix)
    directory = Path(directory).resolve()
    # A question-first project keeps its own archive even if another review
    # later binds the same collection. Retain an already linked V2 archive.
    if (directory.name == "Research" and directory.parent.parent == root
            and (directory / "review.json").is_file() and (directory / "state.json").is_file()):
        if previous is not None and previous != directory.parent:
            for paper in state["papers"].values():
                paths = [paper.get("local_pdf")]
                paths.extend(v.get("local_path") for v in paper.get("versions", {}).values())
                if any(path and (directory / Path(path).expanduser()).resolve().parent == previous
                       for path in paths):
                    return previous
        return directory.parent
    if previous is not None:
        return previous
    name = directory.name
    if name.casefold() in ("", "review", "reviews", "project", "综述", "项目"):
        collection = state["source"].split(":", 1)[-1].strip("/")
        name = collection.rsplit("/", 1)[-1] or name
    return root / (readable_name(name, 140, "文献集") + suffix)


@contextmanager
def directory_lock(folder):
    descriptor = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def create_project(folder):
    # Two ledger copies with different local names may first import the same collection concurrently.
    folder.parent.mkdir(parents=True, exist_ok=True)
    with directory_lock(folder.parent):
        identifier = re.search(r" \[[0-9a-f]{12}\]$", folder.name)
        if identifier:
            folder = existing_project(folder.parent, identifier.group()) or folder
        if folder.is_symlink():
            raise ValueError(f"文献课题目录是符号链接：{folder}")
        folder.mkdir(exist_ok=True)
    return folder


def archive_pdf(source, folder, key, title, digest=None):
    """Copy validated bytes, retaining the source and any previously archived edition."""
    source = Path(source).expanduser()
    if not source.is_file():
        raise ValueError(f"PDF 文件不存在：{source}")
    initial = signature(source)
    read_pdf_info(source)
    actual = file_digest(source)
    if signature(source) != initial:
        raise ValueError(f"核对期间 PDF 已变化，请重新登记：{source}")
    if digest and actual != digest.lower():
        raise ValueError(f"SHA-256 与实际文件不一致：{source}")
    folder = create_project(Path(folder))
    suffix = f" [{actual[:16]}].pdf"
    # A later title correction or a renamed download must reuse the original archive.
    def matching_copy():
        for path in folder.iterdir():
            if path.name.endswith(suffix) and not path.is_symlink() and path.is_file() and file_digest(path) == actual:
                return path
        return None

    prior = matching_copy()
    if prior:
        return prior
    name = readable_name(title or key, 170, "论文") + " — " + readable_name(key, 48, "论文")
    target = folder / (name + suffix)
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".pdf-", suffix=".part") as tmp:
        with source.open("rb") as stream:
            shutil.copyfileobj(stream, tmp)
        tmp.flush()
        os.fsync(tmp.fileno())
        if file_digest(Path(tmp.name)) != actual:
            raise ValueError(f"复制过程中 PDF 已变化，请重新核对：{source}")
        with directory_lock(folder):
            prior = matching_copy()
            if prior:
                return prior
            try:
                os.link(tmp.name, target)
            except FileExistsError:
                raise ValueError(f"归档目标已有其他内容：{target}") from None
    return target
