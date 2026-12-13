"""Render the checked Word file with LibreOffice, isolating its native fallback."""

import os
from pathlib import Path
import shutil
import subprocess
import sys

from pdf_archive import office_command, read_pdf_info


def render_with_kit(library, profile, document, output):
    """LibreOfficeKit's stable C API can render locally without a desktop IPC service."""
    import ctypes

    pointer = ctypes.c_void_p
    string = ctypes.c_char_p

    class Handle(ctypes.Structure):
        _fields_ = [("methods", ctypes.POINTER(pointer))]

    handle = ctypes.POINTER(Handle)
    kit = ctypes.CDLL(str(library))
    init = kit.libreofficekit_hook_2
    init.argtypes = [string, string]
    init.restype = handle
    office = init(os.fsencode(library.parent), profile.as_uri().encode())
    if not office:
        return False
    # Both public method tables start with size and destroy, then documentLoad / saveAs.
    load = ctypes.CFUNCTYPE(handle, handle, string)(office.contents.methods[2])
    doc = load(office, document.as_uri().encode())
    if not doc:
        return False
    save = ctypes.CFUNCTYPE(ctypes.c_int, handle, string, string, string)(doc.contents.methods[2])
    return bool(save(doc, output.as_uri().encode(), b"pdf", None))


def render_pdf(document, work):
    program = office_command()
    output = document.with_suffix(".pdf")
    # LibreOffice may leave a document lock beside its input; keep all such files outside the bundle.
    document = Path(shutil.copyfile(document, work / document.name))
    profile = work / "profile"
    environment = dict(os.environ, SAL_USE_VCLPLUGIN="svp", XDG_RUNTIME_DIR=str(work), GSETTINGS_BACKEND="memory")
    options = dict(env=environment, capture_output=True, timeout=90)
    try:
        result = subprocess.run([program, "-env:UserInstallation=" + profile.as_uri(), "--headless",
                                 "--convert-to", "pdf", "--outdir", str(work), str(document)], **options)
        converted = work / output.name
        if result.returncode or not converted.is_file():
            library = Path(program).resolve().with_name("libmergedlo.so")
            if library.is_file():
                # Run the native renderer in a separate process with its own temporary profile.
                result = subprocess.run([sys.executable, __file__, "--kit", str(library),
                                         str(work / "kit"), str(document), str(converted)], **options)
        if result.returncode or not converted.is_file():
            reason = result.stderr.decode("utf-8", "replace").strip()[:250]
            raise ValueError(f"{program} 无法生成 PDF，退出码 {result.returncode} {reason}")
        read_pdf_info(converted)
        converted.rename(output)
    except subprocess.TimeoutExpired:
        raise ValueError("LibreOffice 转换 PDF 超时") from None


if __name__ == "__main__" and sys.argv[1:2] == ["--kit"]:
    # The isolated worker exits immediately after saveAs, before Python unloads native code.
    os._exit(0 if render_with_kit(*map(Path, sys.argv[2:])) else 1)
