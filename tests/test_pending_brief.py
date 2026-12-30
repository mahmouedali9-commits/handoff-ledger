import os
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from handoff_ledger.__main__ import brief_pending
from handoff_ledger.ledger import Ledger


class PendingBriefTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "tasks.db"
        self.ledger = Ledger(self.db)
        self.addCleanup(self.ledger.close)

    def cli(self, *args, code=0):
        result = subprocess.run(
            [sys.executable, "-m", "handoff_ledger", "--db", str(self.db),
             "--json-errors", "pending", *args], env=dict(os.environ, PYTHONIOENCODING="utf-8"), capture_output=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stderr)
        return result

    def populate(self):
        for task, actor in [("T-1", "writer"), ("T-2", "a.b:c_9")]:
            self.ledger.apply(dict(type="create", id=task, task=task, actor="lead",
                                   owner="lead", executor=actor, reviewer="checker",
                                   title="عنوان\nثان", rounds=1))

    def test_empty(self):
        self.assertEqual(self.cli("--brief").stdout.splitlines(), [b"No pending tasks."])

    def test_many_and_actor(self):
        self.populate()
        lines = self.cli("--brief").stdout.splitlines()
        self.assertEqual(len(lines), 2)
        selected = self.cli("--as", "a.b:c_9", "--brief").stdout.splitlines()
        self.assertEqual(selected, [b"'T-2' | next: 'submit' | waiting on: 'a.b:c_9'"])
        self.assertIn(selected[0], lines)
        self.assertEqual(self.cli("--brief", "--as", "lead").stdout.strip(), b"No pending tasks.")

    def test_default_json_bytes(self):
        self.populate()
        expected = json.dumps(self.ledger.pending(), ensure_ascii=False, indent=2, sort_keys=True)
        self.assertEqual(self.cli().stdout, (expected + "\n").replace("\n", os.linesep).encode())

    def test_invalid_actor_unchanged(self):
        for actor in ["مراجع", "bad\nname", "", "a\x1b"]:
            original = self.cli("--as", actor, code=2)
            brief = self.cli("--brief", "--as", actor, code=2)
            self.assertEqual(brief.stderr, original.stderr)
            self.assertEqual(brief.stdout, b"")

    def test_formatter_escapes_controls(self):
        line = brief_pending([dict(task="A\nB", next_action="review", waiting_for="مراجع\x1b\u202e")])
        self.assertEqual(len(line.splitlines()), 1)
        self.assertIn("مراجع", line)
        self.assertTrue(line.isprintable())
