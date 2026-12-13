"""Read raw commit and tag metadata without printing names, messages or addresses."""

import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = re.compile(rb"^(author|committer|tagger) .*<([^<>]*)> [0-9]+ [+-][0-9]{4}$", re.M)
ADDRESS = re.compile(rb"[a-z0-9_.+%-]+@[a-z0-9.-]+\.[a-z]{2,}", re.I)


def private_address(address):
    return not re.fullmatch(rb"(?:[\w+-]+@users\.noreply\.github\.com|noreply@github\.com)",
                            address, re.I)


def findings(kind, data):
    header, _, message = data.partition(b"\n\n")
    identities = IDENTITY.findall(header)
    fields = {field for field, _ in identities}
    if kind == "commit" and fields != {b"author", b"committer"}:
        yield "identity"
    for field, email in identities:
        if private_address(email):
            yield field.decode()
    if any(private_address(email) for email in ADDRESS.findall(message)):
        yield "message"


def inspect(root):
    def git(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=root, input=data)

    if git("rev-parse", "--is-shallow-repository").strip() == b"true":
        raise ValueError("请从具有完整历史的仓库检查")
    ids = git("rev-list", "--objects", "--all", "--no-object-names")
    objects = git("cat-file", "--batch-check=%(objectname) %(objecttype)", data=ids)
    counts = {"commit": 0, "tag": 0}
    issues = []
    for line in objects.splitlines():
        oid, kind = line.decode().split()
        if kind not in counts:
            continue
        counts[kind] += 1
        for field in findings(kind, git("cat-file", kind, oid)):
            issues.append({"object": oid[:12], "field": field})
    if not counts["commit"]:
        raise ValueError("尚无可检查的提交")
    return {"checked": counts, "review": issues}


if __name__ == "__main__":
    try:
        report = inspect(ROOT)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
    print(json.dumps(report, indent=2))
    sys.exit(1 if report["review"] else 0)
