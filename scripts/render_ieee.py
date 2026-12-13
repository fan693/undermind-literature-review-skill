#!/usr/bin/env python3
"""Render {{cite:Key,OtherKey}} markers against verified IEEE bibliography text."""

import argparse
import re
import sys
from pathlib import Path


# Canonical IEEE groups use separate linked numbers. A numeric interval such
# as [0, 1] is prose, not a citation. Literal indices use the exporter’s ReviewInlineCode style.
_POS = r"[1-9][0-9]*"
_BRACKET_LIST = rf"{_POS}(?:\s*[-–—;；、,，]\s*{_POS})*"
MANUAL_CITATION = re.compile(
    rf"\[[0-9]+\]|\[\s*{_BRACKET_LIST}\s*\]|"
    rf"［\s*{_BRACKET_LIST}\s*］|【\s*{_BRACKET_LIST}\s*】"
)

CITATION = re.compile(r"\{\{cite:([^{}\n]*)\}\}")
INCOMPLETE_CITATION = re.compile(r"\{\{?\s*cite\b|\{\{\s*(?:c|ci|cit)?\s*$", re.I | re.M)


def reference_marker(key):
    """Label generated local keys without assigning them to a remote library."""
    source = "Review" if re.fullmatch(r"Ext[0-9a-f]{20}", key) else "Undermind"
    return f"{source}: {key}"


def number_citations(draft, references, format_group):
    """Format each group of cited numbers, returning the body and first-use key order."""
    if not isinstance(references, dict):
        raise ValueError("references.json 应为以台账引用键为键的 JSON 对象")
    for key, entry in references.items():
        if not key.strip() or not isinstance(entry, str) or not entry.strip():
            raise ValueError(f"参考文献条目为空或格式有误：{key!r}")

    numbers = {}

    def replace(match):
        citation_numbers = set()
        for raw_key in match[1].split(","):
            key = raw_key.strip()
            if not key:
                raise ValueError(f"引用标记中有空键：{match[0]}")
            if key not in references:
                raise ValueError(f"缺少引用键 {key!r} 对应的书目信息")
            if key not in numbers:
                numbers[key] = len(numbers) + 1
            citation_numbers.add(numbers[key])
        return format_group(sorted(citation_numbers))

    body = CITATION.sub(replace, draft).rstrip()
    malformed = INCOMPLETE_CITATION.search(body)
    if malformed:
        line = body.count("\n", 0, malformed.start()) + 1
        raise ValueError(f"正文第 {line} 行有未闭合或格式错误的引用标记")

    return body, list(numbers)


def render(draft, references, *, include_keys=True):
    body, keys = number_citations(draft, references, lambda group: ", ".join(f"[{n}]" for n in group))
    entries = [
        f"[{number}] {references[key].strip()}" + (f" <!-- {reference_marker(key)} -->" if include_keys else "")
        for number, key in enumerate(keys, 1)
    ]
    return "\n\n".join([body, "## 参考文献", *entries]) + "\n"


def main(argv=None):
    from review_io import read_json

    parser = argparse.ArgumentParser(prog="review.py ieee" if argv is not None else None,
                                     description=__doc__)
    parser.add_argument("draft", type=Path)
    parser.add_argument("references", type=Path)
    args = parser.parse_args(argv)
    try:
        draft = args.draft.read_text(encoding="utf-8")
        references = read_json(args.references)
        result = render(draft, references)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")
    sys.stdout.write(result)


if __name__ == "__main__":
    main()
