#!/usr/bin/python3
"""One pass, driven by the user timer. State has no mail text, links or raw Gmail identifiers."""

import copy
import fcntl
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
from gmail_reader import Reader, Unavailable
from imap_reader import ImapReader
from merge import digest, known, match, merge, normalized, project_path, stamp, validate


def write(path, text):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        temp = Path(f.name)
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def save(path, value):
    write(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def notify(summary):
    try:
        subprocess.run(
            ["/usr/bin/notify-send", "-a", "文献快讯", "Google 学术快讯", summary],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def preflight(routes, *, isolate=False):
    broken = set()
    if not routes or len(set(r["project_id"] for r in routes)) != len(routes):
        raise ValueError("routes")
    if len(set(r["project"] for r in routes)) != len(routes):
        raise ValueError("duplicate ledger")
    if len(set(normalized(r["query"]) for r in routes)) != len(routes):
        raise ValueError("queries")
    for r in routes:
        term = r["filter"]
        if (
            not normalized(r["query"])
            or not normalized(term)
            or not re.fullmatch(r'(?:[\w][\w .-]*|"[\w][\w .-]*"(?: [\w-]+)*)', term)
            or normalized(term) not in normalized(r["query"])
        ):
            raise ValueError("empty or unsafe filter")
        try:
            validate(r, project_path(r))
        except (ValueError, KeyError, OSError, TypeError):
            if not isolate:
                raise
            broken.add(r["project_id"])
    return broken


def classify(meta, mid, routes, auth_server):
    if meta.get("id") != mid or {"SPAM", "TRASH"} & set(meta.get("label_ids") or []):
        return "untrusted", None
    return match(meta["payload"]["headers"], routes, auth_server)


def scan(client, config, cache, save_cache, counters):
    routes = config["routes"]
    broken = config.get("unavailable", set())
    auth_server = config["reader"]["auth_server"]
    client.connect(config["mailbox"])
    visited = set()
    pending = []
    for r in routes:
        if r["project_id"] in broken:
            continue
        try:
            mids = list(client.ids(r["filter"]))
        except (Unavailable, ValueError, KeyError, TypeError):
            counters["errors"] += 1
            continue
        for mid in mids:
            if mid in visited:
                continue
            visited.add(mid)
            counters["messages"] += 1
            ref = digest(config["mailbox"] + ":" + mid)
            previous = cache["seen"].get(ref)
            if previous:
                owner = next((v for v in routes if v["project_id"] == previous["project"]), None)
                if owner and owner["project_id"] in broken:
                    continue
                try:
                    if (
                        owner
                        and previous["query"] == digest(owner["query"])
                        and known(owner, previous["event"])
                    ):
                        counters["already_checked"] += 1
                        continue
                except (ValueError, OSError, KeyError, TypeError):
                    counters["errors"] += 1
                    continue
            try:
                meta = client.metadata(mid)
                reason, route = classify(meta, mid, routes, auth_server)
                if reason != "match":
                    counters[reason] += 1
                    continue
                if route["project_id"] in broken:
                    continue
                pending.append((int(meta.get("internal_date") or 0), mid, ref, route))
            except (ValueError, KeyError, TypeError, Unavailable):
                counters["errors"] += 1
    for _, mid, ref, route in sorted(pending, key=lambda row: row[0]):
        try:
            result = merge(client.raw(mid), routes, route, auth_server)
        except (ValueError, KeyError, TypeError, LookupError, OSError, Unavailable, RecursionError):
            counters["errors"] += 1
            continue
        counters["verified"] += 1
        for k in ("added", "skipped", "needs_review"):
            counters[k] += result[k]
        pid = route["project_id"]
        # Never mark a partially parsed mail complete. Revisit when the parser improves.
        if not result["skipped"]:
            cache["seen"][ref] = dict(
                project=pid, event=result["event"], query=digest(route["query"])
            )
        cache["first"].setdefault(pid, result)
        cache["last"][pid] = result
        save_cache()


def first_receipt(data, r, first):
    import csv
    import io

    from merge import state_lock

    path = project_path(r)
    with state_lock(path):
        saved = validate(r, path)["search_audit"]["events"].get(first["event"])
    if not saved or saved.get("provider") != "Google Scholar Alerts":
        return None
    dest = "首封快讯-" + digest(r["project_id"])[:12] + ".csv"
    buf = io.StringIO(newline="")
    rows = csv.writer(buf)
    rows.writerow(["题名", "DOI", "稳定落地页", "处理", "匹配引文键", "待核候选键", "事件"])
    labels = {"added": "新增待筛", "existing": "已有记录", "needs_review": "身份待核"}

    def safe(x):
        text = " ".join(str(x or "").split())
        return "'" + text if text.startswith(("=", "+", "-", "@")) else text

    for h in saved["hits"]:
        rows.writerow(
            list(
                map(
                    safe,
                    [
                        h["title"],
                        h.get("doi"),
                        h.get("url"),
                        labels[h["action"]],
                        h.get("matched_key"),
                        ", ".join(h.get("possible_keys", [])),
                        saved["id"],
                    ],
                )
            )
        )
    write(data / dest, "\ufeff" + buf.getvalue())
    return dest


def render(data, status, config, cache):
    c = status["counts"]
    lines = ["# Google 学术快讯后台检查", "", f"最近一次检查时间为 {status['checked_at']}。", ""]
    if status.get("next_local"):
        lines.extend(
            [
                f"每 {config['hours']} 小时检查一次。下次计划于 {status['next_local']}，关机期间错过则开机后补查。",
                "",
            ]
        )
    if status["result"] != "ok":
        lines.extend([f"**本次检查未完整完成**（{status['result']}）。未确认的邮件留待重试。", ""])
    lines.extend(
        [
            f"本次匹配 {c['messages']} 封，排除验证及管理邮件 {c['administrative']} 封，已核过 {c['already_checked']} 封。新核验 {c['verified']} 封，新增题录 {c['added']} 条。",
            f"无法归属 {c['unassigned']} 封，未通过来源检查 {c['untrusted']} 封，读取或合账出错 {c['errors']} 封，跳过链接 {c['skipped']} 条，身份待核 {c['needs_review']} 条。",
            "",
        ]
    )
    for r in config["routes"]:
        pid = r["project_id"]
        lines.extend(["## " + r["name"], ""])
        relative = os.path.relpath(Path(r["project"]) / "state.json", data)
        lines.extend([f"[打开增量台账]({quote(relative)}) · 订阅检索式为 `{r['query']}`", ""])
        if pid in config.get("unavailable", set()):
            lines.extend(["本课题台账不可用或范围已变，本次停止写入该课题。", ""])
            continue
        try:
            state = validate(r, project_path(r))
            events = [
                e
                for e in state["search_audit"]["events"].values()
                if e.get("provider") == "Google Scholar Alerts"
            ]
            total = sum(1 for e in events for h in e["hits"] if h["action"] == "added")
            lines.extend(
                [
                    f"台账共 {len(state['papers'])} 条，已记录快讯事件 {len(events)} 次，由快讯新增 {total} 条题录。",
                    "",
                ]
            )
        except (ValueError, OSError, KeyError, TypeError):
            lines.append("暂时无法读取此课题的统计。")
        first = cache["first"].get(pid)
        if not first:
            lines.extend(["尚无已成功解析并完成合账复验的真实论文快讯。验证信不计入。", ""])
            continue
        lines.extend(
            [
                f"首封真实快讯在 {first['verified_at']} 完成复验。解析出 {first['raw_hits']} 条，新增 {first['added']} 条，命中已有 {first['matched_existing']} 条，身份待核 {first['needs_review']} 条，跳过 {first['skipped']} 条。",
                f"台账从 {first['before']} 条变为 {first['after']} 条。原有记录不变，重放新增 {first['replay_added']} 条。",
                f"对应台账事件为 `{first['event']}`。",
                "",
            ]
        )
        try:
            receipt = first_receipt(data, r, first)
        except (ValueError, KeyError, OSError):
            receipt = None
        lines.append(
            f"[首封论文快讯逐条合账结果]({receipt})"
            if receipt
            else "首封事件在当前台账中不可复核，请核对台账版本。"
        )
        lines.append("")
        last = cache["last"][pid]
        if last != first:
            lines.extend(
                [
                    f"最近一次合账时间为 {last['verified_at']}，事件为 `{last['event']}`，新增 {last['added']} 条。",
                    "",
                ]
            )
    lines.extend(
        ["运行时只读已绑定邮箱。新题录仅进入课题增量台账的待筛区，身份有歧义时保留待核记录。", ""]
    )
    write(data / "监听状态.md", "\n".join(lines))


def reader(config):
    options = config["reader"]
    return {"gmail": Reader, "imap": ImapReader}[options["kind"]](options)


def main(root, config):
    os.umask(0o077)
    data = root / "data"
    data.mkdir(mode=0o700, exist_ok=True)
    with (data / "running.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        config = copy.deepcopy(config)
        db = data / "receipts.json"
        cache = json.loads(db.read_text()) if db.exists() else dict(first={}, last={}, seen={})
        first_before = set(cache["first"])
        counters = dict.fromkeys(
            [
                "messages",
                "administrative",
                "unassigned",
                "untrusted",
                "already_checked",
                "errors",
                "verified",
                "added",
                "skipped",
                "needs_review",
            ],
            0,
        )
        result = "ok"
        try:
            config["unavailable"] = preflight(config["routes"], isolate=True)
            counters["errors"] += len(config["unavailable"])
            with reader(config) as client:
                scan(client, config, cache, lambda: save(db, cache), counters)
            if counters["errors"]:
                result = "mail_or_import"
            elif counters["unassigned"] or counters["untrusted"] or counters["skipped"]:
                result = "review"
        except Unavailable as e:
            result = str(e)
        except Exception:
            result = "local_or_format"
        status = dict(checked_at=stamp(), result=result, counts=counters)
        from schedule import schedule_result

        schedule_result(status, config["hours"])
        fp = data / "status.json"
        prior = json.loads(fp.read_text()) if fp.exists() else {}
        save(fp, status)
        render(data, status, config, cache)
        print(json.dumps(status), flush=True)
        if not config.get("notify", False):
            return 0 if result in ("ok", "review") else 1
        if set(cache["first"]) - first_before:
            notify("首封论文通知已完成合账复验。")
        elif counters["added"]:
            notify("已在课题增量台账中加入 %s 条待筛题录。" % counters["added"])
        elif result != "ok" and result != prior.get("result"):
            notify("后台检查遇到未完成项，已保留重试。请查看本机监听状态。")
        return 0 if result in ("ok", "review") else 1
