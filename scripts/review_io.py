"""Shared reader for user-authored project files and import pages."""

import json


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 含重复键 {key!r}")
        result[key] = value
    return result


def read_json(path):
    try:
        with path.open(encoding="utf-8-sig") as stream:
            return json.load(stream, object_pairs_hook=unique_keys)
    except ValueError as exc:
        raise ValueError(f"{path.name} 读取失败，{exc}") from exc


def check_binding(plan, state):
    if not isinstance(plan, dict):
        raise ValueError("review.json 应为对象")
    for key in ("workspace_id", "source"):
        if key in plan and plan[key] != state[key]:
            raise ValueError(f"计划与台账的 {key} 不符")
