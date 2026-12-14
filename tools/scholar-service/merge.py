"""Match explicit subscriptions, then use the same V2.6 event keys as discovery."""

import collections
import copy
import hashlib
import json
import re
import sys
import unicodedata
from datetime import datetime
from email import policy
from email.parser import BytesHeaderParser
from email.utils import getaddresses
from pathlib import Path

# The standalone archive carries a pinned subset of the review modules.
HERE = Path(__file__).resolve().parent
CORE = HERE / "core" if (HERE / "core").is_dir() else HERE.parents[1] / "scripts"
sys.path.insert(0, str(CORE))
from ledger import read_state, state_lock, write_state
from review_io import check_binding, read_json
from scholar import alert_bytes
from search_audit import open_audit, record, unique_hits
from search_online import event_id

SENDER = "scholaralerts-noreply@google.com"


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def digest(s):
    return hashlib.sha256(s.encode()).hexdigest()


def normalized(s):
    return " ".join(re.findall(r"[\w]+", unicodedata.normalize("NFKC", s).casefold()))


def match(headers, routes, auth_server="mx.google.com"):
    def values(k):
        return [h["value"] for h in headers if h["name"].lower() == k]

    addresses = [v.lower() for _, v in getaddresses(values("from"))]
    if addresses != [SENDER] or len(values("subject")) != 1:
        return "untrusted", None
    subj = values("subject")[0]
    if re.search(
        "确认|验证|確認|驗證|verify|verification|confirm|activat|unsubscribe|退订", subj, re.I
    ):
        return "administrative", None
    # Trust only the top result stamped by the configured receiving MTA.
    auths = values("authentication-results")
    if not auths:
        return "untrusted", None
    auth = " ".join(auths[0].split())
    if auth.partition(";")[0].strip().lower() != auth_server.lower():
        return "untrusted", None
    signed = re.search(
        r"(?:^|;)\s*dkim=pass\b[^;]*\bheader\.(?:i=@|d=)(?:[\w-]+\.)*google\.com(?:\s|;|$)",
        auth,
        re.I,
    )
    aligned = re.search(
        r"(?:^|;)\s*dmarc=pass\b[^;]*\bheader\.from=google\.com(?:\s|;|$)", auth, re.I
    )
    if not (signed and aligned):
        return "untrusted", None

    def canonical(value):
        return re.sub(r"\bmulti (dancer|person|human)\b", r"multi\1", normalized(value))

    label = canonical(subj)
    matches = [r for r in routes if " " + canonical(r["query"]) + " " in " " + label + " "]
    if not matches and re.search(r"…|\.{3}", subj):
        # Scholar can shorten long alert names. Require a unique long prefix with multiple terms.
        short = canonical(re.split(r"…|\.{3}", subj, 1)[0])
        if len(short) >= 58 and short.count(" or ") >= 2:
            matches = [r for r in routes if canonical(r["query"]).startswith(short)]
    if len(matches) != 1:
        return "unassigned", None
    return "match", matches[0]


def project_path(route):
    root = Path(route["project"])
    if not root.is_absolute() or root.resolve() != root:
        raise ValueError("directory")
    if any((root / n).is_symlink() for n in ["review.json", "state.json", "state.json.lock"]):
        raise ValueError("symlink")
    return root / "state.json"


def validate(route, path):
    state = read_state(path)
    plan = read_json(path.parent / "review.json")
    check_binding(plan, state)
    if (
        path.parent.joinpath("review-audit.json").exists()
        or plan.get("offline")
        or plan.get("selection") not in ("purposeful", "systematic")
        or plan.get("id") != route["project_id"]
        or digest(json.dumps([state["workspace_id"], state["source"]])) != route["binding"]
    ):
        raise ValueError("binding")
    open_audit(state)
    return state


def parse(raw, routes, route, observed, auth_server):
    if len(raw) > 2_000_000:
        raise ValueError("too large")
    hdr = BytesHeaderParser(policy=policy.default).parsebytes(raw)
    rows = [
        dict(name=k, value=str(v))
        for k, v in hdr.items()
        if k.lower() in ("from", "subject", "authentication-results")
    ]
    if match(rows, routes, auth_server) != ("match", route):
        raise ValueError("different headers")
    ev, skipped = alert_bytes(raw, "本课题已订阅的新增文献", observed)
    unique_hits(ev["hits"], external=True)
    ev["id"] = event_id("scholar-alerts", ev["hits"])
    return ev, skipped


def require(ok):
    if not ok:
        raise ValueError("replay mismatch")


def merge(raw, routes, route, auth_server="mx.google.com"):
    day = datetime.now().astimezone().date()
    event, skipped = parse(raw, routes, route, day, auth_server)
    replay, skip2 = parse(raw, routes, route, day, auth_server)
    require(event == replay and skipped == skip2)
    key = event["id"]
    path = project_path(route)
    with state_lock(path):
        state = validate(route, path)
        old = copy.deepcopy(state)
        events = open_audit(state)["events"]
        reused = key in events
        if not reused:
            record(state, event)
        saved = events[key]
        require(
            saved["provider"] == "Google Scholar Alerts"
            and saved["raw_count"] == len(event["hits"])
        )
        actions = collections.Counter(h["action"] for h in saved["hits"])
        n0 = len(old["papers"])
        n1 = len(state["papers"])
        require(n1 - n0 == (0 if reused else actions["added"]))
        require(all(state["papers"][k] == v for k, v in old["papers"].items()))
        require(all(events[k] == v for k, v in open_audit(old)["events"].items()))
        require(
            all(
                p["screening"] == "candidate"
                for k, p in state["papers"].items()
                if k not in old["papers"]
            )
        )
        require(
            all(
                h["action"] == "needs_review" or h.get("matched_key") in state["papers"]
                for h in saved["hits"]
            )
        )
        if not reused:
            write_state(path, state)
        persisted = validate(route, path)
        require(persisted == state)
        # Reapply using the original date, including for redeliveries on later days.
        replay["date"] = saved["date"]
        if saved.get("note") != replay["note"]:
            replay["note"] = saved.get("note")
        require(record(persisted, replay) == saved and persisted == state)
        require(read_state(path) == state)
        return dict(
            verified_at=stamp(),
            project=route["project_id"],
            event=key,
            raw_hits=saved["raw_count"],
            unique_hits=len(saved["hits"]),
            skipped=skipped,
            added=n1 - n0,
            matched_existing=actions["existing"],
            needs_review=actions["needs_review"],
            reused=reused,
            before=n0,
            after=n1,
            replay_added=0,
            prior_unchanged=True,
            sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
        )


def known(route, key):
    path = project_path(route)
    with state_lock(path):
        v = open_audit(validate(route, path))["events"].get(key)
        return bool(v and v.get("provider") == "Google Scholar Alerts" and v.get("hits"))
