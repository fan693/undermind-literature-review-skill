"""Probe a built service without inspecting existing tabs or logging browsing data."""

import argparse
import json
from pathlib import Path
import queue
import re
import secrets
import subprocess
import sys
import threading


class Client:
    def __init__(self, command):
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL)
        self.inbox = queue.Queue()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            self.inbox.put(line)
        self.inbox.put(None)

    def rpc(self, method, params, notification=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            request["id"] = 1
        self.process.stdin.write(json.dumps(request).encode() + b"\n")
        self.process.stdin.flush()
        if notification:
            return
        while True:
            line = self.inbox.get(timeout=30)
            if not line:
                raise ValueError("Server disconnected")
            response = json.loads(line)
            if "id" not in response:
                continue
            if response["id"] != 1 or "result" not in response:
                raise ValueError(f"Invalid response to {method}")
            return response["result"]

    def discover(self):
        self.rpc("initialize", {"clientInfo": {"name": "review-check", "version": "1"},
                                "capabilities": {}, "protocolVersion": "2025-06-18"})
        self.rpc("notifications/initialized", {}, True)
        tools = self.rpc("tools/list", {})["tools"]
        if not {"list_pages", "new_page", "evaluate_script", "close_page"} <= {t["name"] for t in tools}:
            raise ValueError("Expected browser tools are missing")
        print(f"Discovered {len(tools)} tools")
        return {t["name"] for t in tools}

    def call(self, name, **arguments):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        if result.get("isError"):
            raise ValueError(f"Browser check failed at {name}")
        return "\n".join(item.get("text", "") for item in result["content"])

    def close(self):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=6)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=5)


def test_browser(first, second):
    marker = "about:blank#review-" + secrets.token_hex(16)

    def locate(client):
        pages = client.call("list_pages")
        matches = re.findall(r"(?m)^(\d+): " + re.escape(marker) + r"(?: \[selected\])?\r?$", pages)
        return int(matches[0]) if len(matches) == 1 else None

    first.call("new_page", url=marker, background=True)
    try:
        page = locate(second)
        if page is None:
            raise ValueError("Clients did not find the shared test tab")
        result = second.call("evaluate_script", pageId=page,
                             function=f"() => location.href === {json.dumps(marker)} ? 53710 + 1 : 0")
        if "53711" not in result:
            raise ValueError("Test tab evaluation failed")
    finally:
        page = locate(first)
        if page is not None:
            first.call("close_page", pageId=page)
    if locate(second) is not None:
        raise ValueError("Test tab still present")
    print("Shared test tab verified and closed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    targets = parser.add_mutually_exclusive_group(required=True)
    targets.add_argument("--package", type=Path, help="Extracted package with npm ci dependencies")
    targets.add_argument("--installed", type=Path, help="Installed service root")
    parser.add_argument("--test-tab", action="store_true", help="Open a temporary tab in a test instance")
    args = parser.parse_args()
    if args.test_tab and (not args.installed or not json.loads(
            (args.installed / "installed.json").read_text()).get("instance")):
        parser.error("--test-tab requires an installed, named test instance")
    if args.package:
        # Tool discovery is lazy. Do not request a browser in offline CI.
        command = ["node", str(args.package / "node_modules/.bin/chrome-devtools-mcp"),
                   "--userDataDir=" + str(args.package.resolve() / "profile"),
                   "--no-usage-statistics", "--no-performance-crux", "--redact-network-headers"]
    else:
        command = [str(args.installed.resolve() / "connect")]
    first = Client(command)
    try:
        names = first.discover()
        if args.installed:
            second = Client(command)
            try:
                if second.discover() != names:
                    raise ValueError("Clients see different tools")
                configured = (args.installed / "library.json").exists()
                if configured != ("locate_library_page" in names):
                    raise ValueError("Restart the service after applying library settings")
                if configured:
                    a, b = (json.loads(c.call("locate_library_page")) for c in (first, second))
                    if a.get("state") != "located" or not isinstance(a.get("pageId"), int) or a != b:
                        raise ValueError("Library page changed between clients")
                    print("Both clients resolved the same library page")
                elif args.test_tab:
                    test_browser(first, second)
            finally:
                second.close()
    finally:
        first.close()


if __name__ == "__main__":
    try:
        main()
    except queue.Empty:
        sys.exit("Timed out waiting for MCP")
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
