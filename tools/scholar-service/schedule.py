"""Restore an elapsed-time schedule across suspend, power loss and DST."""

import json
import subprocess
from datetime import datetime, timezone


def deadline(status):
    value = status.get("next_epoch")
    return value if type(value) is int and status.get("result") in ("ok", "review") else 0


def schedule_result(status, hours):
    if type(hours) is not int or not 1 <= hours <= 8760:
        raise ValueError("hours")
    if status["result"] in ("ok", "review"):
        at = int(datetime.fromisoformat(status["checked_at"]).timestamp()) + hours * 3600
        status["next_epoch"] = at
        status["next_local"] = datetime.fromtimestamp(at, timezone.utc).astimezone().isoformat()


def arm(epoch, unit):
    # The monotonic parent timer can miss time spent asleep. This calendar
    # wake-up is bound to the same unit, lock and persistent due-time check.
    name = unit + "-due-" + str(epoch)
    opts = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)
    if (
        subprocess.run(
            ["systemctl", "--user", "is-active", "--quiet", name + ".timer"], **opts
        ).returncode
        == 0
    ):
        return
    stamp = datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    subprocess.run(
        [
            "systemd-run",
            "--user",
            "--collect",
            "--quiet",
            "--unit=" + name,
            "--on-calendar=" + stamp,
            "--timer-property=AccuracySec=2s",
            "--timer-property=PartOf=" + unit + ".timer",
            "/usr/bin/systemctl",
            "--user",
            "--no-block",
            "start",
            unit + ".service",
        ],
        check=True,
        timeout=20,
    )


def tick(data, now, check, arm_at):
    path = data / "status.json"

    def last():
        return json.loads(path.read_text()) if path.exists() else {}

    due = deadline(last())
    if due > now:
        arm_at(due)
        print("Not due. No mailbox access.")
        return 0
    code = check()
    if code:
        return code
    due = deadline(last())
    if due <= now:
        raise RuntimeError("No successful completion stamp")
    arm_at(due)
    return 0
