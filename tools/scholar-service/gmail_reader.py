"""A short-lived stdio client. No model turns or mailbox write methods."""

import hashlib
import json
import os
import subprocess
from pathlib import Path


class Unavailable(Exception):
    pass


class Reader:
    def __init__(self, options):
        self.options = options

    def __enter__(self):
        self.serial = 0
        allowed = {
            "HOME",
            "LANG",
            "USER",
            "LOGNAME",
            "PATH",
            "XDG_RUNTIME_DIR",
            "CODEX_HOME",
            "DBUS_SESSION_BUS_ADDRESS",
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
        }
        env = {k: v for k, v in os.environ.items() if k in allowed}
        env["RUST_LOG"] = "off"
        if self.options.get("codex_home"):
            env["CODEX_HOME"] = self.options["codex_home"]
        self.proc = subprocess.Popen(
            [
                self.options["executable"],
                "app-server",
                "--listen",
                "stdio://",
                "-c",
                "mcp_servers={}",
                "-c",
                'history.persistence="none"',
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
        )
        return self

    def __exit__(self, *_):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=4)
        except (subprocess.TimeoutExpired, OSError):
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc.stdout.close()

    def _send(self, obj):
        self.proc.stdin.write((json.dumps(obj) + "\n").encode())
        self.proc.stdin.flush()

    def _request(self, method, **params):
        self.serial += 1
        self._send(dict(id=self.serial, method=method, params=params))
        for line in self.proc.stdout:
            msg = json.loads(line)
            if "method" in msg:
                if "id" in msg:
                    self._send(
                        dict(
                            id=msg["id"],
                            error={"code": -32601, "message": "No interactive approval"},
                        )
                    )
                    raise Unavailable("interactive_auth")
                continue
            if msg.get("id") != self.serial:
                continue
            if "error" in msg:
                raise Unavailable("connection")
            return msg["result"]
        raise Unavailable("connection")

    def connect(self, account_digest=None):
        self._request(
            "initialize",
            clientInfo={
                "name": "scholar_mail_watch",
                "version": "1.0.0",
                "title": "Local Scholar Mail Watch",
            },
            capabilities={"experimentalApi": True},
        )
        self._send({"method": "initialized", "params": {}})
        response = self._request(
            "thread/start", cwd=str(Path.cwd()), ephemeral=True, sandbox="read-only"
        )
        self.thread = response["thread"]["id"]
        profile = self._call("gmail.get_profile")
        email = profile.get("email", "").strip().lower()
        identity = hashlib.sha256(email.encode()).hexdigest()
        if not email or (account_digest and identity != account_digest):
            raise Unavailable("mailbox_changed")
        return identity

    def _call(self, tool, **args):
        if tool not in ("gmail.get_profile", "gmail.search_email_ids", "gmail.read_email"):
            raise Unavailable("invalid_method")
        v = self._request(
            "mcpServer/tool/call",
            threadId=self.thread,
            server="codex_apps",
            tool=tool,
            arguments=args,
        )
        if v.get("isError") or not isinstance(v.get("structuredContent"), dict):
            raise Unavailable("gmail_read")
        return v["structuredContent"]

    def ids(self, term):
        from merge import SENDER

        needle = term if term.startswith(chr(34)) else f'"{term}"'
        query = f"from:{SENDER} {needle} -in:spam -in:trash"
        tokens = set()
        seen = set()
        params = {"query": query, "max_results": 100}
        while True:
            page = self._call("gmail.search_email_ids", **params)
            for mid in page["message_ids"]:
                if mid not in seen:
                    yield mid
                    seen.add(mid)
            token = page.get("next_page_token")
            if not token:
                break
            if token in tokens:
                raise Unavailable("pagination")
            params["next_page_token"] = token
            tokens.add(token)

    def metadata(self, mid):
        return self._call(
            "gmail.read_email",
            message_id=mid,
            format="metadata",
            metadata_headers=["From", "Subject", "Authentication-Results"],
        )

    def raw(self, mid):
        import base64

        msg = self._call("gmail.read_email", message_id=mid, format="raw")
        if msg.get("id") != mid or {"SPAM", "TRASH"} & set(msg.get("label_ids") or []):
            raise Unavailable("changed_message")
        token = msg.get("raw") or ""
        if not 1 <= len(token) <= 2_666_668:
            raise ValueError("format")
        return base64.b64decode(token + "=" * (-len(token) % 4), altchars=b"-_", validate=True)
