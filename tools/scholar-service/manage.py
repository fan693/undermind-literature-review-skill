"""Opt-in Scholar mail service. No units are created until enable."""

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import payload
import schedule
import watch
from ledger import read_state, write_state
from merge import digest, normalized, project_path, validate
from review_io import check_binding, read_json
from search_audit import open_audit, scope

DEFAULT = Path.home() / ".local/share" / payload.NAME
OWNER = "SCHOLAR-SERVICE.json"


class Problem(Exception):
    """Operator-safe message. Never interpolate mail, credentials or uncontrolled paths."""


def need(ok, message):
    if not ok:
        raise Problem(message)


def private(path):
    return (
        path.is_dir()
        and path.resolve() == path
        and path.stat().st_uid == os.getuid()
        and not path.stat().st_mode & 0o077
    )


def in_repo(path):
    # An empty .git guard in a home directory is not a working tree.
    for directory in (path, *path.parents):
        git = directory / ".git"
        if git.is_file() or (git / "HEAD").exists():
            return True
    return False


def location(arg):
    root = Path(os.path.abspath(arg.expanduser()))
    need(
        root.resolve() == root
        and root != Path.home()
        and not root.is_relative_to(HERE)
        and not any(c in str(root) for c in "\r\n\0"),
        "请选择源目录外独立的非符号链接目录",
    )
    need(not in_repo(root), "请把私有配置保存在 Git 仓库之外")
    return root


def instance(root):
    need(private(root), "请先安装，目录权限应为 0700")
    marker = root / OWNER
    need(not marker.is_symlink() and marker.is_file(), "无法识别此服务安装")
    info = read_json(marker)
    need(
        info.get("name") == payload.NAME
        and info.get("schema") == 1
        and re.fullmatch("[a-z][a-z0-9-]{0,30}", info["instance"]),
        "安装标识异常",
    )
    return payload.NAME + ("" if info["instance"] == "default" else "-" + info["instance"])


@contextmanager
def locked(root):
    need(private(root), "安装目录不安全")
    with open(
        root / "manage.lock", "a", opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW, 0o600)
    ) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Problem("已有运行或配置操作，请稍后再试") from None
        for name in [
            "program",
            "routes.json",
            "data",
            "data/status.json",
            "data/receipts.json",
            "data/running.lock",
        ]:
            need(not (root / name).is_symlink(), "安装中有非预期符号链接")
        yield


def install(root, ident):
    need(re.fullmatch("[a-z][a-z0-9-]{0,30}", ident), "实例名须为小写字母开头的简短标识")
    files = payload.source_files(HERE)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    need(private(root), "安装目录权限应为 0700")
    fresh = not any(root.iterdir())
    if not fresh:
        instance(root)
        need(read_json(root / OWNER)["instance"] == ident, "实例名不符")
    with locked(root):
        if not fresh:
            require_disabled(root)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            stage = Path(tmp) / "program"
            for name, data in files.items():
                p = stage / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
            version = payload.checked(stage)
            target = root / "program"
            if target.exists():
                payload.checked(target)
                if (stage / "PACKAGE.json").read_bytes() == (target / "PACKAGE.json").read_bytes():
                    return dict(action="unchanged", version=version)
            if fresh:
                watch.save(root / OWNER, dict(name=payload.NAME, schema=1, instance=ident))
                watch.save(root / "routes.json", dict(hours=24, notify=False, routes=[]))
                (root / "data").mkdir()
            backup = None
            if target.exists():
                backup = "backup-" + uuid.uuid4().hex[:12]
                target.rename(root / backup)
            try:
                stage.rename(target)
            except BaseException:
                if backup:
                    (root / backup).rename(target)
                raise
            return dict(action="installed", version=version, backup=backup)


def rollback(root, name):
    require_disabled(root)
    need(re.fullmatch(r"backup-[0-9a-f]{12}", name), "回退目录名错误")
    backup = root / name
    version = payload.checked(backup)
    current = root / "program"
    payload.checked(current)
    saved = "backup-" + uuid.uuid4().hex[:12]
    current.rename(root / saved)
    try:
        backup.rename(current)
    except BaseException:
        (root / saved).rename(current)
        raise
    return dict(version=version, backup=saved)


def unit_dir():
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "systemd/user"


def units(root):
    name = instance(root)
    return [unit_dir() / (name + suffix) for suffix in (".service", ".timer")]


def require_disabled(root):
    need(
        not any(p.exists() or p.is_symlink() for p in units(root)),
        "请先 disable，修改完成后重新 enable。若是其他实例，请选不同实例名",
    )


def ctl(*args):
    return subprocess.run(
        ["systemctl", "--user", *args], check=True, capture_output=True, text=True, timeout=45
    )


def quote(s):
    value = str(s)
    need(not any(ord(c) < 32 for c in value), "路径含控制字符")
    return (
        '"'
        + value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
        + '"'
    )


def unit_text(root, hours):
    marker = "# " + payload.NAME + " " + digest(str(root)) + "\n"
    cmd = " ".join(
        [
            quote(Path(sys.executable).absolute()),
            "-IBS",
            quote(root / "program/manage.py"),
            "--root",
            quote(root),
            "run",
        ]
    )
    return [
        marker
        + f"""[Unit]
Description=Read authorized Google Scholar alerts
StartLimitIntervalSec=45min
StartLimitBurst=3

[Service]
Type=oneshot
ExecStart={cmd}
UMask=0077
NoNewPrivileges=true
LimitCORE=0
TimeoutStartSec=8min
Restart=on-failure
RestartSec=10min
""",
        marker
        + f"""[Unit]
Description=Check Google Scholar mail every {hours} hours

[Timer]
OnStartupSec=2min
OnUnitInactiveSec={hours}h
AccuracySec=5s

[Install]
WantedBy=timers.target
""",
    ]


def enable(root, config):
    need("mailbox" in config and config["routes"], "请先绑定邮箱和课题")
    watch.preflight(config["routes"])
    require_disabled(root)
    unit_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    created = []
    try:
        for path, text in zip(units(root), unit_text(root, config["hours"])):
            with path.open("x") as out:
                created.append(path)
                out.write(text)
        ctl("daemon-reload")
        ctl("enable", units(root)[1].name)
    except BaseException:
        for p in created:
            p.unlink(missing_ok=True)
        raise


def disable(root, config):
    service, timer = units(root)
    if not any(p.exists() or p.is_symlink() for p in [service, timer]):
        return
    for p, text in zip((service, timer), unit_text(root, config["hours"])):
        need(
            not p.is_symlink()
            and p.is_file()
            and p.read_text().splitlines()[0] == text.splitlines()[0],
            "仅允许管理属于当前安装的定时器和服务",
        )
    ctl("disable", "--now", timer.name)
    ctl("stop", service.name)
    for path in [timer, service]:
        path.unlink()
    ctl("daemon-reload")


def safe_text(value):
    need(
        0 < len(value.strip()) <= 500 and not any(ord(c) < 32 for c in value),
        "名称和查询须为单行文本",
    )
    return value.strip()


def add_route(config, args, root):
    name = safe_text(args.name)
    query = safe_text(args.query)
    term = safe_text(args.filter)
    need(
        normalized(query) and not any(c in name + query for c in "<>\n`"),
        "请检查名称或检索式中的特殊字符",
    )
    need(
        re.fullmatch(r"[\w][\w .-]*", term)
        and normalized(term)
        and normalized(term) in normalized(query),
        "filter 应为检索式中一段连续文字，不加引号和搜索运算符",
    )
    folder = Path(os.path.abspath(args.project.expanduser()))
    need(
        folder.resolve() == folder
        and not folder.is_relative_to(root)
        and not root.is_relative_to(folder),
        "课题与服务目录必须独立，不可使用符号链接",
    )
    routes = config["routes"]
    for r in routes:
        need(
            r["name"] != name
            and normalized(r["query"]) != normalized(query)
            and r["project"] != str(folder),
            "课题名、查询或台账已绑定",
        )
    path = project_path({"project": str(folder)})
    if args.init:
        need(not folder.exists(), "--init 只允许创建新目录")
        ident = str(uuid.uuid4())
        plan = dict(
            schema_version=2,
            id=ident,
            question=name,
            purpose="rd",
            selection="purposeful",
            scope="Google Scholar Alerts 增量待筛",
            questions=[dict(id="Q1", text=name, queries=[query])],
        )
        state = dict(schema_version=1, workspace_id="local", source="keys:" + ident, papers={})
        scope(state, "new-topic", False)
        folder.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
            stage = Path(tmp) / "new"
            stage.mkdir()
            watch.save(stage / "review.json", plan)
            write_state(stage / "state.json", state)
            stage.rename(folder)
    plan = read_json(folder / "review.json")
    state = read_state(path)
    check_binding(plan, state)
    open_audit(state)
    ident = plan["id"]
    need(
        isinstance(ident, str) and ident and all(r["project_id"] != ident for r in routes),
        "课题 ID 已绑定或无效",
    )
    route = dict(
        name=name,
        query=query,
        filter=term,
        project=str(folder),
        project_id=ident,
        binding=digest(json.dumps([state["workspace_id"], state["source"]])),
    )
    validate(route, path)
    routes.append(route)


def bind(config, opts):
    with watch.reader({"reader": opts}) as reader:
        identity = reader.connect()
    need(
        not config["routes"] or config.get("mailbox", identity) == identity,
        "切换邮箱前请先移除旧绑定或另建实例",
    )
    config.update(mailbox=identity, reader=opts)


def settings(root):
    config = read_json(root / "routes.json")
    need(type(config["hours"]) is int and 1 <= config["hours"] <= 8760, "周期须为 1 至 8760 小时")
    return config


def probe(config):
    need("mailbox" in config, "请先绑定邮箱")
    watch.preflight(config["routes"])
    with watch.reader(config) as client:
        client.connect(config["mailbox"])
        seen = set()
        counts = dict(matched=0, administrative=0, eligible=0, other=0)
        for r in config["routes"]:
            for mid in client.ids(r["filter"]):
                if mid in seen:
                    continue
                seen.add(mid)
                meta = client.metadata(mid)
                result, _ = watch.classify(
                    meta, mid, config["routes"], config["reader"]["auth_server"]
                )
                counts["matched"] += 1
                counts[
                    {"match": "eligible", "administrative": "administrative"}.get(result, "other")
                ] += 1
        return counts


def execute(root, args):
    cmd = args.command
    if cmd == "install":
        return install(root, args.instance)
    unit = instance(root)
    with locked(root):
        config = settings(root)
        if cmd == "disable":
            disable(root, config)
            return {"action": "disabled"}
        if cmd == "rollback":
            return rollback(root, args.backup)
        if cmd == "uninstall":
            disable(root, config)
            payload.checked(root / "program")
            shutil.rmtree(root / "program")
            return {
                "action": "removed program and units",
                "retained": "private settings, receipts, backups, ledgers",
            }
        version = payload.checked(root / "program")
        if cmd == "status":
            fp = root / "data/status.json"
            return dict(
                version=version,
                unit=unit,
                units_installed=all(p.is_file() for p in units(root)),
                provider=config.get("reader", {}).get("kind"),
                hours=config["hours"],
                projects=[r["name"] for r in config["routes"]],
                last=read_json(fp) if fp.exists() else None,
            )
        if cmd == "probe":
            return probe(config)
        if cmd == "run":
            need("mailbox" in config and config["routes"], "请先绑定邮箱和课题")
            active = units(root)[1].is_file()

            def arm(at):
                if active:
                    schedule.arm(at, unit)

            return schedule.tick(
                root / "data", int(time.time()), lambda: watch.main(root, config), arm
            )
        if cmd == "enable":
            enable(root, config)
        else:
            require_disabled(root)
            if cmd == "bind-gmail":
                binary = shutil.which(args.codex)
                need(binary, "请指定可用的 Codex 可执行文件")
                opts = dict(
                    kind="gmail",
                    executable=os.path.abspath(binary),
                    auth_server="mx.google.com",
                    codex_home=str(args.codex_home.expanduser().resolve()),
                )
                bind(config, opts)
            elif cmd == "bind-imap":
                for value in (args.host, args.auth_server):
                    need(
                        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}", value),
                        "请填写有效域名",
                    )
                need(re.fullmatch(r"[A-Za-z0-9._ /-]+", args.folder), "请使用简单 ASCII 文件夹名称")
                file = Path(os.path.abspath(args.account_file.expanduser()))
                need(
                    not file.is_relative_to(root) and not in_repo(file),
                    "请在安装及 Git 目录以外保存账户文件",
                )
                bind(
                    config,
                    dict(
                        kind="imap",
                        host=args.host,
                        auth_server=args.auth_server,
                        account_file=str(file),
                        folder=args.folder,
                    ),
                )
            elif cmd == "add":
                add_route(config, args, root)
            elif cmd == "remove":
                found = [r for r in config["routes"] if r["name"] == args.name]
                need(len(found) == 1, "未找到课题")
                config["routes"].remove(found[0])
            elif cmd == "interval":
                need(1 <= args.hours <= 8760, "请输入 1 至 8760 之间的整数小时")
                config["hours"] = args.hours
                fp = root / "data/status.json"
                if fp.is_file():
                    last = read_json(fp)
                    schedule.schedule_result(last, args.hours)
                    watch.save(fp, last)
                    db = root / "data/receipts.json"
                    watch.render(
                        root / "data",
                        last,
                        config,
                        read_json(db) if db.exists() else dict(first={}, last={}),
                    )
            elif cmd == "notify":
                config["notify"] = args.mode == "on"
            watch.save(root / "routes.json", config)
            return dict(action=cmd, projects=len(config["routes"]), hours=config["hours"])
    # Release the lock before the first systemd activation.
    try:
        ctl("start", unit + ".timer")
        ctl("start", "--no-block", unit + ".service")
    except (OSError, subprocess.SubprocessError):
        with locked(root):
            disable(root, config)
        raise
    return dict(action="enabled", unit=unit)


def parser():
    p = argparse.ArgumentParser(
        description="Optional Scholar alert service · Linux + systemd --user"
    )
    p.add_argument("--root", type=Path, default=DEFAULT)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("install").add_argument("--instance", default="default")
    g = sub.add_parser("bind-gmail")
    g.add_argument("--codex", default="codex")
    g.add_argument(
        "--codex-home",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")),
    )
    m = sub.add_parser("bind-imap")
    m.add_argument("--host", required=True)
    m.add_argument("--auth-server", required=True)
    m.add_argument("--account-file", required=True, type=Path)
    m.add_argument("--folder", default="INBOX")
    a = sub.add_parser("add")
    for key in ("name", "query", "filter"):
        a.add_argument("--" + key, required=True)
    a.add_argument("--project", type=Path, required=True)
    a.add_argument("--init", action="store_true")
    sub.add_parser("remove").add_argument("--name", required=True)
    sub.add_parser("interval").add_argument("--hours", type=int, required=True)
    sub.add_parser("notify").add_argument("mode", choices=["on", "off"])
    sub.add_parser("rollback").add_argument("backup")
    for cmd in ("enable", "disable", "uninstall", "status", "probe", "run"):
        sub.add_parser(cmd)
    return p


def main():
    os.umask(0o077)
    args = parser().parse_args()
    try:
        result = execute(location(args.root), args)
        if isinstance(result, int):
            return result
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except Problem as e:
        print(str(e), file=sys.stderr)
    except watch.Unavailable as e:
        print("邮箱连接不可用", str(e), file=sys.stderr)
    except Exception as e:
        print(
            "操作失败，请核对配置、权限、课题可扩检状态和运行环境。",
            type(e).__name__,
            file=sys.stderr,
        )
    return 1


if __name__ == "__main__":
    sys.exit(main())
