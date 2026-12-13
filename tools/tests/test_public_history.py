"""Build local synthetic histories, including a clean tip hiding an older address."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from check_public_history import findings, inspect

PUBLIC = "123+fixture@users.noreply.github.com"
PRIVATE = "fixture@example.invalid"


class HistoryChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-q")

    def git(self, *args, email=PUBLIC):
        env = {key: val for key, val in os.environ.items() if not key.startswith("GIT_")}
        env.update(GIT_AUTHOR_EMAIL=email, GIT_COMMITTER_EMAIL=email,
                   GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture", GIT_CONFIG_GLOBAL=os.devnull)
        subprocess.run(["git", *args], env=env, cwd=self.root, check=True, capture_output=True)

    def test_history_and_tag_noreply(self):
        self.git("commit", "--allow-empty", "-m", "start")
        self.git("tag", "-a", "demo", "-m", "test")
        self.assertEqual(inspect(self.root), {"checked": {"commit": 1, "tag": 1}, "review": []})

    def test_previous_author_and_tagger_detected_without_disclosing_address(self):
        self.git("commit", "--allow-empty", "-m", "old", email=PRIVATE)
        self.git("commit", "--allow-empty", "-m", "new")
        self.git("tag", "-a", "demo", "-m", "test", email=PRIVATE)
        report = inspect(self.root)
        self.assertEqual(report["checked"], {"commit": 2, "tag": 1})
        self.assertCountEqual([entry["field"] for entry in report["review"]], ["author", "committer", "tagger"])
        self.assertNotIn(PRIVATE, json.dumps(report))

    def test_message_trailer_is_checked(self):
        data = (f"author A <{PUBLIC}> 1 +0000\ncommitter B <noreply@github.com> 1 +0000\n\n"
                f"Example\n\nCo-authored-by: Fixture <{PRIVATE}>").encode()
        self.assertEqual(list(findings("commit", data)), ["message"])

    def test_empty_repo_never_passes(self):
        with self.assertRaises(ValueError):
            inspect(self.root)
