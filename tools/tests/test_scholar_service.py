"""Offline service tests. All messages and accounts are synthetic."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from unittest.mock import Mock, patch
from zipfile import ZipFile

TOOLS = Path(__file__).resolve().parents[1]
SERVICE = TOOLS / "scholar-service"
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(SERVICE))
spec = importlib.util.spec_from_file_location("scholar_manage", SERVICE / "manage.py")
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)
import build_scholar_service as build
import gmail_reader
import imap_reader
import merge
import payload
import schedule
import watch

AUTH = (
    "mx.google.com; dkim=pass header.i=@google.com header.s=test; dmarc=pass header.from=google.com"
)
ONE = "lake ecology"
TWO = "soil carbon"


def mail(query, auth=AUTH, href="https://doi.org/10.1234/example"):
    msg = EmailMessage()
    msg["From"] = merge.SENDER
    msg["Subject"] = query + " - New results"
    msg["Authentication-Results"] = auth
    msg.set_content(f'<h3><a href="{href}">Synthetic research article</a></h3>', subtype="html")
    return msg


def headers(email):
    return [dict(name=k, value=str(v)) for k, v in email.items()]


class Inbox:
    def __init__(self, messages):
        self.messages = messages
        self.opened = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def connect(self, digest=None):
        if digest and digest != "demo":
            raise gmail_reader.Unavailable("mailbox_changed")
        return "demo"

    def ids(self, term):
        return list(self.messages)

    def metadata(self, mid):
        return dict(id=mid, payload=dict(headers=headers(self.messages[mid])))

    def raw(self, mid):
        self.opened.append(mid)
        return self.messages[mid].as_bytes()


class Service(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "private folder"
        patcher = patch.dict(os.environ, XDG_CONFIG_HOME=str(self.home / "config"))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cmd("install")
        self.cfg = self.root / "routes.json"
        self.status = self.root / "data/status.json"

    def cmd(self, *args):
        return app.execute(app.location(self.root), app.parser().parse_args(list(args)))

    def add(self, name=ONE):
        self.cmd(
            "add",
            "--project",
            str(self.home / name),
            "--name",
            name,
            "--query",
            name,
            "--filter",
            name,
            "--init",
        )

    def setup_mail(self):
        self.add()
        self.add(TWO)
        config = app.settings(self.root)
        config.update(mailbox="demo", reader={"kind": "gmail", "auth_server": "mx.google.com"})
        watch.save(self.cfg, config)
        return config

    def state(self, name=ONE):
        return self.home / name / "state.json"

    def scan(self, inbox, config, expected=0):
        with patch.object(watch, "reader", return_value=inbox):
            self.assertEqual(watch.main(self.root, config), expected)
        return json.loads(self.status.read_text())["counts"]

    def test_install_default_off_and_keep_data_on_uninstall(self):
        status = self.cmd("status")
        self.assertFalse(status["units_installed"])
        self.assertIsNone(status["provider"])
        self.assertEqual(status["hours"], 24)
        with self.assertRaises(app.Problem):
            self.cmd("enable")
        self.add()
        self.assertEqual(self.cmd("install")["action"], "unchanged")
        self.cmd("uninstall")
        self.assertTrue(self.cfg.is_file() and self.state().is_file())
        self.assertFalse((self.root / "program").exists())
        self.cmd("install")
        self.assertEqual(self.cmd("status")["projects"], [ONE])

    def test_private_paths_and_lock(self):
        git = self.home / ".git"
        git.mkdir()
        self.assertEqual(app.location(self.root), self.root)
        (git / "HEAD").touch()
        with self.assertRaises(app.Problem):
            app.location(self.root)
        with app.locked(self.root), self.assertRaises(app.Problem):
            with app.locked(self.root):
                self.fail()

    def test_upgrade_rollback_integrity_and_non_destructive_failure(self):
        self.add()
        before = self.cfg.read_bytes()
        prev = self.root / "program/PACKAGE.json"
        value = json.loads(prev.read_bytes())
        value["version"] = "1.0.0"
        prev.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n")
        rename = Path.rename

        def fail(source, dest):
            if source.name == "program" and source.parent != self.root:
                raise OSError()
            return rename(source, dest)

        with patch.object(Path, "rename", fail), self.assertRaises(OSError):
            self.cmd("install")
        self.assertEqual(self.cmd("status")["version"], "1.0.0")
        backup = self.cmd("install")["backup"]
        self.assertEqual(self.cmd("rollback", backup)["version"], "1.0.0")
        self.assertEqual(before, self.cfg.read_bytes())
        (self.root / "program/README.md").write_text("local change")
        with self.assertRaises(ValueError):
            self.cmd("uninstall")
        self.assertTrue(self.cfg.exists())

    def test_failed_start_rolls_back_units_and_keeps_bindings(self):
        self.setup_mail()
        saved = self.cfg.read_bytes()

        def control(*args):
            if args[0] == "start":
                raise OSError()

        with patch.object(app, "ctl", side_effect=control), self.assertRaises(OSError):
            self.cmd("enable")
        self.assertFalse(any(p.exists() for p in app.units(self.root)))
        self.assertEqual(saved, self.cfg.read_bytes())

    def test_binding_refuses_account_change_and_duplicate_topic(self):
        self.setup_mail()
        saved = self.cfg.read_bytes()
        other = Inbox({})
        other.connect = lambda: "other"
        with patch.object(watch, "reader", return_value=other), self.assertRaises(app.Problem):
            self.cmd("bind-gmail", "--codex", sys.executable)
        with self.assertRaises(app.Problem):
            self.add()
        self.assertEqual(saved, self.cfg.read_bytes())
        self.cmd("remove", "--name", ONE)
        self.assertTrue(self.state().is_file())
        self.cmd(
            "add",
            "--name",
            ONE,
            "--query",
            ONE,
            "--filter",
            "lake",
            "--project",
            str(self.home / ONE),
        )
        self.assertEqual(len(app.settings(self.root)["routes"]), 2)

    def test_owned_units_and_different_instances(self):
        self.setup_mail()
        self.cmd("interval", "--hours", "72")
        with patch.object(app, "ctl") as ctl:
            self.cmd("enable")
            self.assertTrue(ctl.called)
            service, timer = app.units(self.root)
            self.assertIn("OnUnitInactiveSec=72h", timer.read_text())
            self.assertNotIn(ONE, service.read_text())
            with self.assertRaises(app.Problem):
                self.cmd("interval", "--hours", "12")
            other = self.home / "another"
            app.install(other, "office")
            self.assertNotEqual(app.units(other), app.units(self.root))
            self.cmd("disable")
            self.assertFalse(timer.exists() or service.exists())
            timer.write_text("foreign")
            with self.assertRaises(app.Problem):
                self.cmd("disable")
            self.assertEqual(timer.read_text(), "foreign")

    def test_period_deadline_recovery_and_no_early_access(self):
        self.add()
        last = {
            "checked_at": "2025-03-09T01:00:00-08:00",
            "result": "ok",
            "counts": dict.fromkeys(
                "messages administrative already_checked verified added unassigned untrusted errors skipped needs_review".split(),
                0,
            ),
        }
        watch.save(self.status, last)
        self.cmd("interval", "--hours", "48")
        due = schedule.deadline(json.loads(self.status.read_bytes()))
        self.assertEqual(
            due, int(datetime.fromisoformat(last["checked_at"]).timestamp()) + 48 * 3600
        )
        callback = Mock(return_value=1)
        arm = Mock()
        self.assertEqual(schedule.tick(self.status.parent, due - 1, callback, arm), 0)
        arm.assert_called_once_with(due)
        callback.assert_not_called()
        self.assertEqual(schedule.tick(self.status.parent, due + 1, callback, arm), 1)
        for h in ["0", "8761", "-1"]:
            with self.assertRaises(app.Problem):
                self.cmd("interval", "--hours", h)

    def test_many_topics_and_redelivery_never_duplicate_a_paper(self):
        cfg = self.setup_mail()
        inbox = Inbox(
            {
                "private-mid": mail(ONE),
                "b": mail(TWO),
                "c": mail(ONE),
                "admin": mail("Confirm " + ONE),
            }
        )
        c = self.scan(inbox, cfg)
        self.assertEqual((c["verified"], c["added"], c["administrative"]), (3, 2, 1))
        self.assertNotIn("admin", inbox.opened)
        before = [self.state(n).read_bytes() for n in (ONE, TWO)]
        for data in before:
            papers = json.loads(data)["papers"]
            self.assertEqual(len(papers), 1)
            self.assertEqual(next(iter(papers.values()))["screening"], "candidate")
            self.assertNotIn(b"Authentication-Results", data)
        self.assertEqual(len(list(self.status.parent.glob("*.csv"))), 2)
        self.assertNotIn("private-mid", (self.status.parent / "receipts.json").read_text())
        self.assertEqual(self.scan(inbox, cfg)["already_checked"], 3)
        self.assertEqual(len(inbox.opened), 3)
        self.assertEqual([self.state(n).read_bytes() for n in (ONE, TWO)], before)

    def test_uncertain_source_or_route_never_fetches_body(self):
        cfg = self.setup_mail()
        m = mail(ONE, "other.example.org; " + AUTH)
        m["Authentication-Results"] = AUTH
        box = Inbox(
            {"a": m, "b": mail(ONE + " " + TWO), "c": mail(ONE, AUTH.replace("pass", "fail"))}
        )
        counts = self.scan(box, cfg)
        self.assertEqual((counts["unassigned"], counts["untrusted"]), (1, 2))
        self.assertFalse(box.opened)
        self.assertEqual(
            merge.match(headers(mail(ONE)), cfg["routes"], "mx.example.org")[0], "untrusted"
        )

    def test_changed_raw_or_tracking_link_keeps_ledger_untouched(self):
        cfg = self.setup_mail()
        before = self.state().read_bytes()
        for m in [mail(TWO), mail(ONE, href="https://example.org/p?token=abc")]:
            box = Inbox({"a": mail(ONE)})
            box.raw = lambda mid: m.as_bytes()
            self.assertEqual(self.scan(box, cfg, 1)["errors"], 1)
            self.assertEqual(before, self.state().read_bytes())
            self.assertFalse((self.status.parent / "receipts.json").exists())

    def test_broken_route_does_not_block_other_ledgers(self):
        cfg = self.setup_mail()
        self.state().rename(self.home / "saved")
        c = self.scan(Inbox({"a": mail(ONE), "b": mail(TWO)}), cfg, 1)
        self.assertEqual((c["added"], c["errors"]), (1, 1))
        self.assertFalse(self.state().exists())
        self.assertEqual(len(json.loads(self.state(TWO).read_bytes())["papers"]), 1)

    def test_offline_sealed_fixed_or_rebound_route_refused(self):
        cfg = self.setup_mail()
        p = self.state()
        plan = p.with_name("review.json")
        for path, key, value in [
            (plan, "offline", True),
            (plan, "id", "different"),
            (p, "source", "wrong"),
        ]:
            saved = path.read_bytes()
            watch.save(path, dict(json.loads(saved), **{key: value}))
            with self.assertRaises(ValueError):
                watch.preflight(cfg["routes"])
            path.write_bytes(saved)
        p.with_name("review-audit.json").touch()
        with self.assertRaises(ValueError):
            watch.preflight(cfg["routes"])
        p.with_name("review-audit.json").unlink()
        state = json.loads(p.read_bytes())
        state["search_audit"]["scope"] = "fixed-list"
        watch.save(p, state)
        with self.assertRaises(ValueError):
            watch.preflight(cfg["routes"])

    def test_probe_and_wrong_mailbox_no_body_no_state(self):
        cfg = self.setup_mail()
        inbox = Inbox({"a": mail(ONE), "b": mail("Verify " + ONE)})
        with patch.object(watch, "reader", return_value=inbox):
            counts = self.cmd("probe")
            self.assertEqual((counts["eligible"], counts["administrative"]), (1, 1))
            cfg["mailbox"] = "different"
            with self.assertRaises(gmail_reader.Unavailable):
                app.probe(cfg)
        self.assertFalse(inbox.opened or self.status.exists())

    def test_imap_tls_readonly_peek_and_permissions(self):
        file = self.home / "account.json"
        opts = dict(account_file=str(file), host="imap.example.org", folder="INBOX")
        watch.save(file, dict(host=opts["host"], username="reader@example.org", password="fixture"))
        file.chmod(0o644)
        with self.assertRaises(gmail_reader.Unavailable):
            imap_reader.credentials(opts)
        file.chmod(0o600)
        link = self.home / "link"
        link.symlink_to(file)
        with self.assertRaises(gmail_reader.Unavailable):
            imap_reader.credentials(dict(opts, account_file=str(link)))
        with patch.object(imap_reader.imaplib, "IMAP4_SSL") as connect:
            conn = connect.return_value
            conn.select.return_value = ("OK", [])
            conn.response.return_value = ("OK", [b"7"])
            data = mail(ONE).as_bytes()
            conn.uid.side_effect = [("OK", [b"15"]), ("OK", [(b"", data)]), ("OK", [(b"", data)])]
            with imap_reader.ImapReader(opts) as reader:
                identity = reader.connect()
                self.assertEqual(list(reader.ids(ONE)), ["7:15"])
                self.assertEqual(reader.raw("7:15"), data)
            self.assertTrue(connect.call_args.kwargs["ssl_context"].check_hostname)
            conn.select.assert_called_once_with('"INBOX"', readonly=True)
            for call in conn.uid.call_args_list[1:]:
                self.assertIn("BODY.PEEK", call.args[-1])
            with self.assertRaises(gmail_reader.Unavailable):
                imap_reader.ImapReader(dict(opts, folder="Other")).connect(identity)
            connect.assert_called_once()

    def test_gmail_pagination_and_method_limits(self):
        reader = gmail_reader.Reader({})
        with self.assertRaises(gmail_reader.Unavailable):
            reader._call("gmail.send")
        with patch.object(
            reader,
            "_call",
            side_effect=[
                {"message_ids": ["a"], "next_page_token": "x"},
                {"message_ids": ["a", "b"]},
            ],
        ) as call:
            self.assertEqual(list(reader.ids(ONE)), ["a", "b"])
            self.assertIn("from:" + merge.SENDER, call.call_args.kwargs["query"])

    def test_reproducible_archive_excludes_local_files(self):
        repo = self.home / "source"
        for path in [*payload.PATHS, ".codex-plugin/plugin.json"]:
            dst = repo / path
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes((TOOLS.parent / path).read_bytes())

        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                cwd=repo,
                check=True,
            )

        git("init", "-q")
        (repo / ".gitignore").write_text("routes.json\n")
        cfg = repo / payload.SOURCE / "routes.json"
        cfg.write_text("PRIVATE FIXTURE")
        git("add", "--", ".gitignore", *payload.PATHS, ".codex-plugin/plugin.json")
        git("commit", "-qm", "public files")
        out = self.home / "dist"
        self.assertEqual(build.build(out, repo), build.build(self.home / "second", repo))
        with ZipFile(next(out.glob("*.zip"))) as z:
            self.assertTrue(all(b"PRIVATE FIXTURE" not in z.read(n) for n in z.namelist()))
        git("add", "-f", "--", str(cfg))
        git("commit", "-qm", "unexpected file")
        with self.assertRaises(ValueError):
            build.build(self.home / "third", repo)
