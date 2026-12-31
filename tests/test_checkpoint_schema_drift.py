"""Regression tests for checkpoint validation on a long-lived readonly connection."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from handoff_ledger.ledger import Ledger, LedgerError


class CheckpointSchemaDriftTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fictional.sqlite"
        with closing(Ledger(self.path)) as ledger:
            ledger.apply(dict(id="create-1", task="demo", actor="owner", type="create",
                              title="Fictional task", executor="worker", reviewer="reviewer",
                              owner="owner", rounds=1))

    def bytes_on_disk(self):
        return {path.name: path.read_bytes()
                for path in (self.path, Path(str(self.path) + "-wal")) if path.exists()}

    def assert_rejects_drift(self, corrupt, restore, pattern):
        with closing(sqlite3.connect(self.path)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            with closing(Ledger(self.path, readonly=True)) as reader:
                original = reader.checkpoint()
                self.assertEqual(original["events"], 1)
                writer.execute(corrupt)
                writer.commit()
                before = self.bytes_on_disk()
                with self.assertRaisesRegex(LedgerError, pattern):
                    reader.checkpoint()
                self.assertFalse(reader.db.in_transaction)
                with self.assertRaisesRegex(LedgerError, pattern):
                    reader.verify(original)
                self.assertFalse(reader.db.in_transaction)
                self.assertEqual(self.bytes_on_disk(), before)
                with self.assertRaises(sqlite3.OperationalError):
                    reader.db.execute("DELETE FROM ledger_events")
                writer.execute(restore)
                writer.commit()
                self.assertEqual(reader.checkpoint(), original)
                self.assertEqual(reader.verify(original), {"ok": True, "events": 1, "tasks": 1})
                self.assertFalse(reader.db.in_transaction)

    def test_future_version_after_reader_open(self):
        self.assert_rejects_drift("PRAGMA user_version=99", "PRAGMA user_version=3",
                                  "Unsupported schema version 99")

    def test_index_removed_after_reader_open(self):
        self.assert_rejects_drift("DROP INDEX events_task_seq",
                                  "CREATE INDEX events_task_seq ON ledger_events(task_id,seq)",
                                  "missing required index")
