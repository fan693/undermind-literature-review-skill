"""Opt-in Linux desktop service for a dedicated Chrome DevTools MCP instance."""

import argparse
from dataclasses import dataclass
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
from urllib.parse import urlsplit

NAME = "undermind-review-chrome"
SOURCE = Path(__file__).resolve().parent
CONFIG = (Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "config.toml").resolve()
UNIT_DIR = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "systemd/user"
HEADER = "[mcp_servers.chrome-devtools]"
FILES = ("bridge.mjs", "package.json", "package-lock.json", "manage.py")
# Public homepage only. Store the same URL-only format as a custom library.
PRESETS = {"cqu": "https://lib.cqu.edu.cn/index"}


def check(condition, message):
    if not condition:
        raise ValueError(message)


@dataclass(frozen=True)
class Service:
    """A named test install must never start or stop the default desktop service."""
    instance: str = ""

    def __post_init__(self):
        check(isinstance(self.instance, str) and
              (not self.instance or re.fullmatch(r"[a-z][a-z0-9-]{0,23}", self.instance)),
              "Invalid instance name")

    @property
    def name(self):
        return NAME + ("-" + self.instance if self.instance else "")

    @property
    def unit(self):
        return self.name + ".service"

    @property
    def file(self):
        return UNIT_DIR / self.unit

    @property
    def endpoint(self):
        return Path("/run/user") / str(os.getuid()) / self.name / "mcp.sock"


def client_config(root, client):
    """Render only this entry. Never read credentials or merge existing clients."""
    command = str(root / "connect")
    entry = {"command": command, "args": []}
    stdio = {"type": "stdio", **entry}
    if client == "codex":
        return HEADER + "\ncommand = " + json.dumps(command, ensure_ascii=False)
    clients = {
        "claude": stdio,
        "vscode": {"servers": {"chrome-devtools": stdio}},
        "pi": {"servers": {"chrome": entry}},
        "generic": {"mcpServers": {"chrome-devtools": entry}},
    }
    return json.dumps(clients[client], ensure_ascii=False, indent=2)


def system(*args, required=True):
    return subprocess.run(["systemctl", "--user", *args], check=required,
                          timeout=45).returncode == 0


def atomic(path, data, mode=0o600, expected=None, *, create=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(data)
    temp = Path(stream.name)
    try:
        temp.chmod(mode)
        if expected is not None:
            check(not path.is_symlink() and path.read_bytes() == expected,
                  "File changed. Keeping current settings.")
        if create:
            os.link(temp, path)  # Exclusive creation of the fully written, private file.
        else:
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


def unit_text(root, node, chrome, service=Service()):
    cmd = " ".join(map(quote, (node, root / "bridge.mjs", "serve", chrome, service.name)))
    return f"""[Unit]
Description=Undermind research Chrome MCP (private pipe)
PartOf=graphical-session.target
After=graphical-session-pre.target
StartLimitIntervalSec=90
StartLimitBurst=4

[Service]
Type=simple
ExecStart={cmd}
RuntimeDirectory={service.name}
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


def ready(service):
    for _ in range(120):
        try:
            with socket.socket(socket.AF_UNIX) as peer:
                peer.settimeout(2)
                peer.connect(str(service.endpoint))
                peer.sendall(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
                if json.loads(peer.makefile("rb").readline(4096)).get("result") == {}:
                    return
        except (OSError, ValueError):
            pass
        time.sleep(.2)
    raise ValueError("MCP not ready. Check systemctl --user status " + service.unit)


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


def library_url(value):
    # Share the bridge's narrow URL format. Never persist a login redirect or query.
    check(isinstance(value, str) and len(value) <= 2048 and re.fullmatch(
        r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}(?:/[a-zA-Z0-9._~/-]*)?",
        value) and not {".", ".."}.intersection(value.split("/")),
        "Use a lowercase HTTPS host and a public entry path without credentials or parameters")
    return value


def read_library(root):
    path = root / "library.json"
    if not path.exists() and not path.is_symlink():
        return None
    info = path.lstat()
    check(not path.is_symlink() and path.is_file() and info.st_uid == os.getuid()
          and not info.st_mode & 0o077 and info.st_size <= 4096,
          "Expected a private, user-owned library configuration")
    data = json.loads(path.read_bytes())
    check(isinstance(data, dict) and set(data) == {"url"}, "Invalid library configuration")
    return library_url(data["url"])


def configure_library(root, url):
    path = root / "library.json"
    current = read_library(root)
    if url is None:
        if current:
            path.unlink()
    else:
        atomic(path, json.dumps({"url": library_url(url)}).encode())


def locate_library(service):
    """Use the service's own socket, regardless of the client's other browser plugins."""
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(40)
        peer.connect(str(service.endpoint))
        with peer.makefile("rb") as reader:
            def rpc(method, params, number=None):
                req = {"jsonrpc": "2.0", "method": method, "params": params}
                if number is not None:
                    req["id"] = number
                peer.sendall(json.dumps(req).encode() + b"\n")
                if number is not None:
                    response = json.loads(reader.readline(65536))
                    check(response.get("id") == number and "result" in response,
                          "Check the active library configuration and restart the service")
                    return response["result"]

            rpc("initialize", {"clientInfo": {"name": "library-check", "version": "1"},
                               "capabilities": {}, "protocolVersion": "2025-06-18"}, 1)
            rpc("notifications/initialized", {})
            result = rpc("tools/call", {"name": "locate_library_page", "arguments": {}}, 2)
            info = json.loads(result["content"][0]["text"])
            check(info.get("state") != "access_denied",
                  "馆藏入口拒绝访问或限流。请保留原页，核对学校网络和登录状态，勿重复请求。")
            check(not result.get("isError") and info.get("state") == "located",
                  "Library page unavailable. Check the research window, login or network.")
            return info


def check_location(info, entry):
    expected = "https://" + urlsplit(library_url(entry)).netloc
    check(info.get("state") == "located" and info.get("origin") == expected
          and type(info.get("pageId")) is int and info["pageId"] >= 0,
          "Unexpected library page. Confirm the active configuration and restart the service.")
    return {key: info[key] for key in ("state", "origin", "pageId")}


def install(root, codex, service=Service(), *, preset=None):
    check_root(root)
    requested = library_url(PRESETS[preset]) if preset else None
    current = read_library(root)
    if requested and current:
        check(current == requested, "An existing library is configured. Use configure-library to change it.")
    if service.file.exists() or service.file.is_symlink():
        state = owned(root, service)
        check(not requested or current == requested,
              "Already installed. Use configure-library --preset to opt in.")
        check(bool(state["codex"]) == codex, "Existing installation has different Codex settings")
        if codex:
            check(str(CONFIG) == state["config"] and (server_settings(CONFIG.read_text()) or {}).get("command") == str(root / "connect"),
                  "Codex command changed")
        check(all((root / file).read_bytes() == (SOURCE / file).read_bytes() for file in FILES),
              "Service files differ. Uninstall first to retain the profile, then install this version.")
        system("enable", "--now", service.unit)
        ready(service)
        print("Already installed", root)
        return
    check(not system("is-active", "--quiet", service.unit, required=False), "Another service is active")
    system("is-active", "--quiet", "graphical-session.target")
    node, chrome = shutil.which("node"), shutil.which("google-chrome")
    check(node and chrome and shutil.which("npm"), "Install Node.js, npm and Google Chrome first")
    major, minor, *_ = map(int, subprocess.check_output([node, "-p", "process.versions.node"],
                                                       text=True).strip().split("."))
    check((major == 20 and minor >= 19) or (major, minor) >= (22, 12), "Use Node.js 22.12 or newer")
    unit = unit_text(root, node, chrome, service)
    state = {"unit": unit.decode(), "codex": None, "instance": service.instance}
    if codex:
        check(CONFIG.is_file() and not CONFIG.is_symlink() and CONFIG.stat().st_uid == os.getuid()
              and not CONFIG.stat().st_mode & 0o022, "Expected an owned Codex config.toml")
        raw = CONFIG.read_bytes()
        patched, state["codex"] = configure(raw, root / "connect")
        state["config"] = str(CONFIG)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    check(all(p.name in {"profile", "workspace"} and p.is_dir() and not p.is_symlink()
              for p in root.iterdir() if p.name != "library.json"), "Choose an empty installation directory")
    written = False
    created_library = None
    try:
        for file in FILES:
            shutil.copyfile(SOURCE / file, root / file)
        subprocess.run(["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
                       cwd=root, check=True, timeout=150)
        launcher = "#!/bin/sh\nexec " + shlex.join([node, str(root / "bridge.mjs"), "connect", service.name]) + "\n"
        atomic(root / "connect", launcher.encode(), 0o700)
        atomic(root / "installed.json", json.dumps(state).encode())
        if requested and not current:
            # Do not overwrite a setting that appeared during npm installation.
            contents = json.dumps({"url": requested}).encode()
            atomic(root / "library.json", contents, create=True)
            created_library = contents
        service.file.parent.mkdir(parents=True, exist_ok=True)
        with service.file.open("xb") as handle:
            written = True
            handle.write(unit)
        system("daemon-reload")
        system("enable", "--now", service.unit)
        ready(service)
        if codex:
            atomic(CONFIG, patched, expected=raw)
    except BaseException:
        if written and service.file.read_bytes() == unit:
            system("disable", "--now", service.unit, required=False)
            service.file.unlink()
            system("daemon-reload")
        remove_files(root)
        path = root / "library.json"
        if (created_library and not path.is_symlink() and path.is_file()
                and path.read_bytes() == created_library):
            path.unlink()
        raise
    print("Installed", root / "connect")


def owned(root, service):
    check_root(root)
    state = json.loads((root / "installed.json").read_text())
    check(state.get("instance", "") == service.instance, "Different installation instance")
    check(not service.file.is_symlink() and service.file.read_bytes() == state["unit"].encode()
          and quote(root / "bridge.mjs") in state["unit"], "Service has changed or belongs to a different installation")
    return state


def remove_files(root):
    for path in (*FILES, "connect", "installed.json"):
        (root / path).unlink(missing_ok=True)
    modules = root / "node_modules"
    if modules.is_dir() and not modules.is_symlink():
        shutil.rmtree(modules)


def uninstall(root, service):
    state = owned(root, service)
    if state["codex"]:
        check(str(CONFIG) == state["config"], "Different CODEX_HOME")
        raw = CONFIG.read_bytes()
        updated = restore(raw, state["codex"])
        atomic(CONFIG, updated, expected=raw)
    system("disable", "--now", service.unit)
    service.file.unlink()
    system("daemon-reload")
    remove_files(root)
    print("Uninstalled. Retained private profile, workspace and any library settings in", root)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["install", "status", "uninstall", "client-config",
                                           "configure-library", "locate-library"])
    library = parser.add_mutually_exclusive_group()
    library.add_argument("--preset", choices=tuple(PRESETS),
                         help="cqu = 重庆大学图书馆 (install, configure-library, locate-library)")
    library.add_argument("--url", help="Stable public library homepage")
    library.add_argument("--clear", action="store_true", help="Disable automatic browser startup")
    parser.add_argument("--codex", action="store_true", help="Switch the user's chrome-devtools command during install")
    parser.add_argument("--client", choices=("codex", "claude", "vscode", "pi", "generic"))
    parser.add_argument("--instance", help="Separate service for an isolated install, e.g. smoke")
    parser.add_argument("--root", type=Path)
    args = parser.parse_args()
    if (args.action == "client-config") != bool(args.client):
        parser.error("Use client-config with --client")
    if args.preset and args.action not in ("install", "configure-library", "locate-library"):
        parser.error("Use --preset with install, configure-library or locate-library")
    if args.action != "configure-library" and (args.url is not None or args.clear):
        parser.error("Use --url or --clear with configure-library")
    if args.action == "configure-library" and not (args.preset or args.url is not None or args.clear):
        parser.error("Use configure-library with --preset, --url or --clear")
    if args.codex and args.action != "install":
        parser.error("--codex is an installation option")
    check(sys.platform == "linux" and os.getuid() != 0, "Use a Linux desktop session as a regular user")
    service = Service(args.instance or "")
    default = Path.home() / ".local/share" / service.name
    if not args.instance and (SOURCE / "installed.json").exists():
        default = SOURCE
    root = (args.root or default).expanduser().absolute()
    check(root.resolve() == root, "Use a canonical directory without symlinks")
    if args.action == "client-config":
        print(client_config(root, args.client))
        return
    receipt = root / "installed.json"
    if receipt.is_file() and not args.instance:
        service = Service(json.loads(receipt.read_text()).get("instance", ""))
    if args.action == "install":
        install(root, args.codex, service, preset=args.preset)
    elif args.action == "uninstall":
        uninstall(root, service)
    elif args.action == "configure-library":
        owned(root, service)
        configure_library(root, PRESETS[args.preset] if args.preset else args.url)
        print("Save work in the research browser before applying changes with")
        print("systemctl --user restart", service.unit)
    elif args.action == "locate-library":
        owned(root, service)
        entry = read_library(root)
        check(entry, "Library startup is disabled")
        if args.preset:
            check(entry == PRESETS[args.preset], "Different library configured. Check the selected preset.")
        print(json.dumps(check_location(locate_library(service), entry)))
    else:
        state = owned(root, service)
        system("is-enabled", service.unit)
        system("is-active", service.unit)
        ready(service)
        if state["codex"]:
            check(str(CONFIG) == state["config"] and
                  (server_settings(CONFIG.read_text()) or {}).get("command") == str(root / "connect"),
                  "Check Codex configuration")
        print("Library startup configured" if read_library(root) else "Library startup disabled")
        print("Ready", root / "connect")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, ImportError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
