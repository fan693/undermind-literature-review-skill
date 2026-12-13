"""Opt-in Linux desktop service for a dedicated Chrome DevTools MCP instance."""

import argparse
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time

NAME = "undermind-review-chrome"
UNIT = NAME + ".service"
SOURCE = Path(__file__).resolve().parent
SOCKET = Path("/run/user") / str(os.getuid()) / NAME / "mcp.sock"
CONFIG = (Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "config.toml").resolve()
UNIT_FILE = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user" / UNIT
HEADER = "[mcp_servers.chrome-devtools]"
FILES = ("bridge.mjs", "package.json", "package-lock.json", "manage.py")


def check(condition, message):
    if not condition:
        raise ValueError(message)


def system(*args, required=True):
    return subprocess.run(["systemctl", "--user", *args], check=required,
                          timeout=45).returncode == 0


def atomic(path, data, mode=0o600, expected=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(data)
    temp = Path(stream.name)
    try:
        temp.chmod(mode)
        if expected is not None:
            check(not path.is_symlink() and path.read_bytes() == expected,
                  "File changed. Keeping current settings.")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def settings(text):
    try:
        import tomllib as parser
    except ImportError:
        try:
            import tomli as parser
        except ImportError:
            import toml as parser
    return parser.loads(text)


def server_settings(text):
    return settings(text).get("mcp_servers", {}).get("chrome-devtools")


def configure(raw, command):
    """Record only the original command line. Never copy the rest of config.toml."""
    text = raw.decode()
    old = server_settings(text)
    replacement = "command = " + json.dumps(str(command), ensure_ascii=False)
    if old is None:
        added = "\n" + HEADER + "\n" + replacement + "\n"
        result = text + added
        state = {"added": added}
        expected = {}
    else:
        check(not old.get("args") and not old.get("url") and old.get("enabled", True)
              and isinstance(old.get("command"), str),
              "Custom MCP arguments or disabled entry. Configure the launcher manually.")
        match = re.search(r"(?ms)^\[mcp_servers\.chrome-devtools\][ \t]*\n(.*?)(?=^\[|\Z)", text)
        check(match, "Expected one ordinary chrome-devtools section")
        line = re.search(r"(?m)^command[ \t]*=[^\r\n]*", match[1])
        check(line, "Expected one command line")
        pos = match.start(1) + line.start()
        result = text[:pos] + replacement + text[pos + len(line[0]):]
        state = {"original": line[0], "replacement": replacement}
        expected = old
    target = settings(text)
    target.setdefault("mcp_servers", {})["chrome-devtools"] = {**expected, "command": str(command)}
    check(settings(result) == target, "Config verification failed")
    return result.encode(), state


def restore(raw, state):
    text = raw.decode()
    if "added" in state:
        block = state["added"]
        check(text.count(block) == 1, "Codex section changed. Review it manually.")
        tail = text.split(block, 1)[1].lstrip()
        check(not tail or tail.startswith("["), "Additional Codex settings. Review them manually.")
        result = text.replace(block, "", 1)
        check(server_settings(result) is None, "Codex section changed")
    else:
        previous = server_settings(text)
        managed = state["replacement"]
        check(previous and text.count(managed) == 1 and managed in text.splitlines()
              and previous.get("command") == json.loads(managed.split("=", 1)[1]),
              "Codex command changed. Review it manually.")
        result = text.replace(managed, state["original"], 1)
        check(server_settings(result) and not server_settings(result).get("args")
              and server_settings(result).get("command") != previous.get("command"),
              "Codex arguments changed. Review them manually.")
    return result.encode()


def quote(value):
    text = str(value)
    check(not any(ord(c) < 32 for c in text) and "$" not in text, "Unsupported unit path")
    return json.dumps(text.replace("%", "%%"), ensure_ascii=False)


def unit_text(root, node, chrome):
    cmd = " ".join(map(quote, (node, root / "bridge.mjs", "serve", chrome)))
    return f"""[Unit]
Description=Undermind research Chrome MCP (private pipe)
PartOf=graphical-session.target
After=graphical-session-pre.target
StartLimitIntervalSec=90
StartLimitBurst=4

[Service]
Type=simple
ExecStart={cmd}
RuntimeDirectory={NAME}
RuntimeDirectoryMode=0700
UMask=0077
LimitCORE=0
Restart=on-failure
RestartSec=3
KillMode=mixed
TimeoutStopSec=12

[Install]
WantedBy=graphical-session.target
""".encode()


def ready():
    for _ in range(120):
        try:
            with socket.socket(socket.AF_UNIX) as peer:
                peer.settimeout(2)
                peer.connect(str(SOCKET))
                peer.sendall(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
                if json.loads(peer.makefile("rb").readline(4096)).get("result") == {}:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(.2)
    raise ValueError("MCP not ready. Check systemctl --user status " + UNIT)


def check_root(root):
    for folder in (root, *root.parents):
        marker = folder / ".git"
        check(not marker.is_symlink(), "Unsafe Git marker")
        # Empty markers in a parent home directory do not identify a checkout.
        if folder != root and marker.is_dir() and not any(marker.iterdir()):
            continue
        check(not marker.exists(), "Store the browser profile outside Git checkouts")
    check(root.resolve() == root, "Use a canonical directory without symlinks")
    if root.exists():
        for item in [root, root / "profile", root / "workspace"]:
            check(not item.is_symlink(), "Symlink in the installation directory")
            if item.exists():
                check(item.is_dir() and item.stat().st_uid == os.getuid()
                      and not (item.stat().st_mode & 0o077), "Private directories required")


def install(root, codex):
    check_root(root)
    if UNIT_FILE.exists() or UNIT_FILE.is_symlink():
        state = owned(root)
        check(bool(state["codex"]) == codex, "Existing installation has different Codex settings")
        if codex:
            check(str(CONFIG) == state["config"] and (server_settings(CONFIG.read_text()) or {}).get("command") == str(root / "connect"),
                  "Codex command changed")
        check(all((root / file).read_bytes() == (SOURCE / file).read_bytes() for file in FILES),
              "Service files differ. Uninstall first to retain the profile, then install this version.")
        system("enable", "--now", UNIT)
        ready()
        print("Already installed", root)
        return
    check(not system("is-active", "--quiet", UNIT, required=False), "Another service is active")
    system("is-active", "--quiet", "graphical-session.target")
    node, chrome = shutil.which("node"), shutil.which("google-chrome")
    check(node and chrome and shutil.which("npm"), "Install Node.js, npm and Google Chrome first")
    major, minor, *_ = map(int, subprocess.check_output([node, "-p", "process.versions.node"],
                                                       text=True).strip().split("."))
    check((major == 20 and minor >= 19) or (major, minor) >= (22, 12), "Use Node.js 22.12 or newer")
    unit = unit_text(root, node, chrome)
    state = {"unit": unit.decode(), "codex": None}
    if codex:
        check(CONFIG.is_file() and not CONFIG.is_symlink() and CONFIG.stat().st_uid == os.getuid()
              and not CONFIG.stat().st_mode & 0o022, "Expected an owned Codex config.toml")
        raw = CONFIG.read_bytes()
        patched, state["codex"] = configure(raw, root / "connect")
        state["config"] = str(CONFIG)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(all(p.name in {"profile", "workspace"} and p.is_dir() and not p.is_symlink()
              for p in root.iterdir()), "Choose an empty installation directory")
    written = False
    try:
        for file in FILES:
            shutil.copyfile(SOURCE / file, root / file)
        subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                       cwd=root, check=True, timeout=150)
        launcher = "#!/bin/sh\nexec " + shlex.join([node, str(root / "bridge.mjs"), "connect"]) + "\n"
        atomic(root / "connect", launcher.encode(), 0o700)
        atomic(root / "installed.json", json.dumps(state).encode())
        UNIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        with UNIT_FILE.open("xb") as handle:
            written = True
            handle.write(unit)
        system("daemon-reload")
        system("enable", "--now", UNIT)
        ready()
        if codex:
            atomic(CONFIG, patched, expected=raw)
    except BaseException:
        if written and UNIT_FILE.read_bytes() == unit:
            system("disable", "--now", UNIT, required=False)
            UNIT_FILE.unlink()
            system("daemon-reload")
        remove_files(root)
        raise
    print("Installed", root / "connect")


def owned(root):
    check_root(root)
    state = json.loads((root / "installed.json").read_text())
    check(not UNIT_FILE.is_symlink() and UNIT_FILE.read_bytes() == state["unit"].encode()
          and quote(root / "bridge.mjs") in state["unit"], "Service has changed or belongs to a different installation")
    return state


def remove_files(root):
    for path in (*FILES, "connect", "installed.json"):
        (root / path).unlink(missing_ok=True)
    modules = root / "node_modules"
    if modules.is_dir() and not modules.is_symlink():
        shutil.rmtree(modules)


def uninstall(root):
    state = owned(root)
    if state["codex"]:
        check(str(CONFIG) == state["config"], "Different CODEX_HOME")
        raw = CONFIG.read_bytes()
        updated = restore(raw, state["codex"])
        atomic(CONFIG, updated, expected=raw)
    system("disable", "--now", UNIT)
    UNIT_FILE.unlink()
    system("daemon-reload")
    remove_files(root)
    print("Uninstalled. Retained private profile and workspace in", root)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "status", "uninstall"])
    parser.add_argument("--codex", action="store_true", help="Switch the user's chrome-devtools command during install")
    default = SOURCE if (SOURCE / "installed.json").exists() else Path.home() / ".local/share" / NAME
    parser.add_argument("--root", type=Path, default=default)
    args = parser.parse_args()
    check(sys.platform == "linux" and os.getuid() != 0, "Use a Linux desktop session as a regular user")
    root = args.root.expanduser().absolute()
    check(root.resolve() == root, "Use a canonical directory without symlinks")
    if args.action == "install":
        install(root, args.codex)
    elif args.action == "uninstall":
        uninstall(root)
    else:
        state = owned(root)
        system("is-enabled", UNIT)
        system("is-active", UNIT)
        ready()
        if state["codex"]:
            check((server_settings(CONFIG.read_text()) or {}).get("command") == str(root / "connect"),
                  "Check Codex configuration")
        print("Ready", root / "connect")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, ImportError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
