"""Optional IMAPS receiver. The external account file is never copied to the installation."""

import hashlib
import imaplib
import json
import os
import re
import ssl
import stat
from email import policy
from email.parser import BytesHeaderParser
from pathlib import Path

from gmail_reader import Unavailable
from merge import SENDER, normalized


def credentials(options):
    path = Path(options["account_file"])
    if not path.is_absolute() or path.resolve() != path:
        raise Unavailable("credential_path")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        st = os.fstat(src.fileno())
        if (
            not stat.S_ISREG(st.st_mode)
            or st.st_uid != os.getuid()
            or stat.S_IMODE(st.st_mode) not in (0o400, 0o600)
            or st.st_size > 8192
        ):
            raise Unavailable("credential_permissions")
        account = json.loads(src.read(8193))
    if not isinstance(account, dict) or set(account) != {"username", "password", "host"}:
        raise Unavailable("credential_format")
    for field in account.values():
        if (
            not isinstance(field, str)
            or not field
            or not field.isascii()
            or any(ord(c) < 32 for c in field)
        ):
            raise Unavailable("credential_format")
    if not re.fullmatch(r"[A-Za-z0-9._+%-]+@[A-Za-z0-9.-]+", account["username"]):
        raise Unavailable("mailbox_format")
    if account["host"] != options["host"]:
        raise Unavailable("mailbox_changed")
    return account


class ImapReader:
    def __init__(self, options):
        self.options = options
        self.conn = None
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.conn:
            try:
                self.conn.logout()
            except (OSError, imaplib.IMAP4.error):
                pass

    def connect(self, account_digest=None):
        acc = credentials(self.options)
        key = json.dumps([acc["host"], acc["username"], self.options["folder"]])
        identity = hashlib.sha256(key.encode()).hexdigest()
        if account_digest and identity != account_digest:
            raise Unavailable("mailbox_changed")
        try:
            self.conn = imaplib.IMAP4_SSL(
                acc["host"], port=993, ssl_context=ssl.create_default_context(), timeout=30
            )
            self.conn.login(acc["username"], acc["password"])
            ret, _ = self.conn.select('"' + self.options["folder"] + '"', readonly=True)
            if ret != "OK":
                raise Unavailable("folder")
            uidv = self.conn.response("UIDVALIDITY")[1][0]
            if not uidv or not uidv.isdigit():
                raise Unavailable("mailbox_version")
            self.epoch = uidv.decode("ascii")
            return identity
        except (OSError, imaplib.IMAP4.error) as e:
            raise Unavailable("imap_connection") from e

    def _uid(self, *args):
        try:
            ret, data = self.conn.uid(*args)
        except (OSError, imaplib.IMAP4.error) as e:
            raise Unavailable("imap_read") from e
        if ret != "OK" or not data:
            raise Unavailable("imap_read")
        return data

    def _fetch(self, mid, field, limit):
        epoch, uid = mid.split(":")
        if epoch != self.epoch or not uid.isdigit():
            raise Unavailable("uid")
        data = self._uid("FETCH", uid, "(UID BODY.PEEK[" + field + "]<0." + str(limit + 1) + ">)")
        parts = [r for r in data if isinstance(r, tuple)]
        if (
            len(parts) != 1
            or not isinstance(parts[0][1], bytes)
            or not 0 < len(parts[0][1]) <= limit
        ):
            raise Unavailable("empty_or_oversized")
        return parts[0][1]

    def ids(self, term):
        # Limit even the header search to Scholar notifications. Never issue STORE.
        if not hasattr(self, "candidates"):
            ids = self._uid("SEARCH", None, "FROM", '"' + SENDER + '"')[0] or b""
            self.candidates = [
                self.epoch + ":" + x.decode("ascii") for x in ids.split() if x.isdigit()
            ]
        for mid in self.candidates:
            try:
                headers = self.metadata(mid)["payload"]["headers"]
            except Unavailable:
                yield mid  # report it independently without losing the rest of the batch
                continue
            if any(
                h["name"].lower() == "subject" and normalized(term) in normalized(h["value"])
                for h in headers
            ):
                yield mid

    def metadata(self, mid):
        if mid not in self.headers:
            raw = self._fetch(mid, "HEADER.FIELDS (FROM SUBJECT AUTHENTICATION-RESULTS)", 65536)
            m = BytesHeaderParser(policy=policy.default).parsebytes(raw)
            self.headers[mid] = [dict(name=k, value=str(v)) for k, v in m.items()]
        return dict(id=mid, payload=dict(headers=self.headers[mid]))

    def raw(self, mid):
        return self._fetch(mid, "", 2_000_000)
