"""Acceptance and fault tests for the offline v0.2 candidate."""
import concurrent.futures
from contextlib import contextmanager
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from handoff_ledger.ledger import Ledger, LedgerError, fingerprint
from handoff_ledger.storage import SCHEMA_VERSION, artifact_digest, copy_verified
from handoff_ledger.__main__ import verify_file

ROOT=Path(__file__).resolve().parents[1]
ENV=os.environ|{"PYTHONPATH":str(ROOT/"src")}
CREATE=dict(id="create",task="T1",actor="lead",type="create",title="Fictional task",
            executor="worker",reviewer="checker",owner="lead",rounds=3)

@contextmanager
def connection(path):
    c=sqlite3.connect(path)
    try:
        with c: yield c
    finally:
        c.close()

class V02Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.root=Path(self.tmp.name)
        self.db=self.root/"ledger.sqlite"
        self.file=self.root/"fictional.txt"
        self.file.write_text("fictional")
    def tearDown(self):
        self.tmp.cleanup()
    def command(self,*args,db=None,**kwargs):
        return subprocess.run([sys.executable,"-m","handoff_ledger","--db",str(db or self.db),*args],
                              env=ENV,text=True,capture_output=True,**kwargs)
    def ok(self,*args,**kw):
        r=self.command(*args,**kw)
        self.assertEqual(r.returncode,0,r.stderr)
        return json.loads(r.stdout)
    def fail(self,*args,**kw):
        r=self.command(*args,**kw)
        self.assertEqual(r.returncode,2,r.stdout+" "+r.stderr)
        return r
    def create(self):
        return self.ok("create","T1","--event-id","create","--actor","lead","--title","Fictional task",
                       "--executor","worker","--reviewer","checker")
    def submit(self,id="submit"):
        return self.ok("submit","T1","--event-id",id,"--actor","worker","--file",str(self.file))
    def review(self,id,digest,decision="pass",version=2):
        return self.ok("review","T1","--actor","checker","--event-id",id,"--digest",digest,
                       "--decision",decision,"--note","Fictional review","--version",str(version))
    def legacy(self):
        # The exact unversioned schema of v0.1.0 with a valid accepted event.
        with connection(self.db) as c:
            c.executescript("""CREATE TABLE events (seq INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id TEXT UNIQUE NOT NULL, task_id TEXT NOT NULL, payload TEXT NOT NULL,
                digest TEXT NOT NULL, recorded_at TEXT NOT NULL);
                CREATE TABLE tasks (task_id TEXT PRIMARY KEY,state TEXT NOT NULL);""")
            from handoff_ledger.ledger import canonical, transition
            payload=canonical(CREATE)
            c.execute("INSERT INTO events(event_id,task_id,payload,digest,recorded_at) VALUES(?,?,?,?,?)",
                      (CREATE["id"],"T1",payload,fingerprint(payload.encode()),"2026-01-01T00:00:00+00:00"))
            c.execute("INSERT INTO tasks VALUES(?,?)",("T1",canonical(transition(None,CREATE))))
    def test_strict_replay_cli(self):
        self.create()
        self.submit()
        original = self.db.read_bytes()
        anchor = self.root / "trusted.json"
        anchor.write_text(json.dumps(self.ok("checkpoint")))
        event = self.root / "event.json"
        event.write_text(json.dumps(CREATE | {"task":"T2", "id":"next"}))
        report = self.root / "report.html"
        copy = self.root / "copy.db"
        commands = [
            ("verify",), ("checkpoint",), ("list","--verified"),
            ("backup",str(copy)), ("upgrade","--backup",str(copy)),
            ("apply",str(event)),
        ]
        for lang in ("ar","en"):
            dash = ("dashboard",str(report),"--lang",lang)
            commands.extend([dash, (*dash,"--anchor",str(anchor))])
        for old, new in (('"passed":0','"passed":false'),
                         ('"version":1','"version":true'),
                         ('"version":1','"version":1.0')):
            self.db.write_bytes(original)
            with connection(self.db) as db:
                db.execute("UPDATE ledger_tasks SET state=replace(state,?,?)", (old,new))
                self.assertIn(new, db.execute("SELECT state FROM ledger_tasks").fetchone()[0])
            before = self.db.read_bytes()
            self.assertEqual(len(self.ok("list")), 1)
            for command in commands:
                with self.subTest(change=new, command=command):
                    result = self.fail(*command)
                    self.assertIn("snapshot types", result.stderr)
                    self.assertEqual(result.stdout, "")
                    self.assertFalse(report.exists())
                    self.assertFalse(copy.exists())
                    self.assertEqual(self.db.read_bytes(), before)
            result = self.fail("restore",str(self.db),db=copy)
            self.assertEqual(result.stdout, "")
            self.assertIn("snapshot types", result.stderr)
            self.assertFalse(copy.exists())
            self.assertEqual(self.db.read_bytes(), before)
            ledger = Ledger(self.db)
            try:
                with self.assertRaises(LedgerError):
                    ledger.apply(CREATE | {"task":"T2", "id":"next"})
                self.assertFalse(ledger.db.in_transaction)
                self.assertIsNone(ledger.get("T2"))
                self.assertEqual(ledger.db.execute("SELECT COUNT(*) FROM events").fetchone()[0], 2)
            finally:
                ledger.close()
        self.db.write_bytes(original)
        self.ok("apply",str(event))
        self.assertEqual(len(self.ok("list","--verified")), 2)

    def test_strict_legacy_upgrade_rollback(self):
        self.legacy()
        backup = self.root / "before.db"
        with connection(self.db) as db:
            db.execute("UPDATE tasks SET state=replace(state,?,?)", ('"passed":0','"passed":false'))
        before = self.db.read_bytes()
        result = self.fail("upgrade","--backup",str(backup))
        self.assertIn("snapshot types", result.stderr)
        self.assertFalse(backup.exists())
        self.assertEqual(before, self.db.read_bytes())

    def test_verified_commands(self):
        self.create()
        anchor = self.root / "anchor"
        anchor.write_text(json.dumps(self.ok("checkpoint")))
        before = self.db.read_bytes()
        for cmd in (("show","T1"), ("list",), ("history","T1"), ("pending","--as","worker","--brief")):
            fast = self.command(*cmd)
            self.assertEqual(fast.returncode, 0)
            for flags in (("--verified",), ("--anchor",str(anchor))):
                result = self.command(*cmd,*flags)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, fast.stdout)
        self.assertEqual(before, self.db.read_bytes())
        self.submit()
        for data in (anchor.read_text(), "null", '{"events":1,"events":2}', "{"):
            anchor.write_text(data)
            self.read_error("list","--anchor",str(anchor))

    def read_error(self,*args):
        result = self.fail("--json-errors",*args)
        self.assertEqual(result.stdout, "")
        self.assertFalse(json.loads(result.stderr)["ok"])

    def test_verified_tamper(self):
        self.create()
        original = self.db.read_bytes()
        for sql in ("UPDATE ledger_tasks SET state='{}'",
                    """UPDATE ledger_tasks SET state=replace(state,'"passed":0','"passed":false')""",
                    "UPDATE ledger_events SET payload='{}'",
                    "UPDATE event_chain SET chain_digest='bad'",
                    "PRAGMA user_version=99"):
            self.db.write_bytes(original)
            with connection(self.db) as db:
                db.execute(sql)
            before = self.db.read_bytes()
            for cmd in (("show","T1"), ("list",), ("pending","--brief"), ("history","T1")):
                self.read_error(*cmd,"--verified")
            self.assertEqual(before, self.db.read_bytes())

    def test_verified_old_schemas(self):
        self.legacy()
        for version in (0,1):
            if version:
                with connection(self.db) as db:
                    db.executescript("CREATE INDEX events_task_seq ON events(task_id,seq); PRAGMA user_version=1")
            before = self.db.read_bytes()
            self.assertEqual(self.ok("list","--verified"), self.ok("list"))
            anchor = self.root / "anchor"
            anchor.write_text("{}")
            self.read_error("list","--anchor",str(anchor))
            self.assertEqual(before, self.db.read_bytes())

    def test_verified_v2(self):
        self.create()
        anchor = self.root / "anchor"
        anchor.write_text(json.dumps(self.ok("checkpoint")))
        with connection(self.db) as db:
            db.executescript("""DROP VIEW events; DROP VIEW tasks;
                ALTER TABLE ledger_events RENAME TO events;
                ALTER TABLE ledger_tasks RENAME TO tasks;
                PRAGMA user_version=2;""")
        before = self.db.read_bytes()
        self.assertEqual(self.ok("list","--anchor",str(anchor)), self.ok("list"))
        self.assertEqual(before, self.db.read_bytes())

    def test_verified_no_init(self):
        self.read_error("list","--verified")
        self.assertFalse(self.db.exists())
        self.db.touch()
        self.read_error("list","--verified")
        self.assertEqual(self.db.read_bytes(), b"")

    def test_verified_wal_snapshot(self):
        self.create()
        with connection(self.db) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            reader = Ledger(self.db, readonly=True)
            try:
                expected = reader.list()
                with reader.verified_snapshot(reader.checkpoint()):
                    writer.execute("UPDATE ledger_tasks SET state='{}'")
                    writer.commit()
                    self.assertEqual(reader.list(), expected)
                    with self.assertRaises(sqlite3.OperationalError):
                        reader.db.execute("DELETE FROM ledger_tasks")
                self.assertEqual(reader.list(), [{}])
                with self.assertRaises(LedgerError):
                    with reader.verified_snapshot():
                        self.fail("unexpected verified data")
                self.assertFalse(reader.db.in_transaction)
            finally:
                reader.close()

    def test_versioned_new_db(self):
        self.create()
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
    def test_legacy_migration_preserves_bytes_and_events(self):
        self.legacy()
        with connection(self.db) as c:
            events=c.execute("SELECT * FROM events").fetchall()
            tasks=c.execute("SELECT * FROM tasks").fetchall()
        before=self.db.read_bytes()
        self.assertEqual(self.ok("verify"),{"ok":True,"events":1,"tasks":1})
        self.assertEqual(self.db.read_bytes(),before)
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],0)
        Ledger.upgrade(self.db,self.root/"upgrade-backup.db")
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)
            self.assertEqual(c.execute("SELECT * FROM events").fetchall(),events)
            self.assertEqual(c.execute("SELECT * FROM tasks").fetchall(),tasks)
    def test_future_schema_no_write(self):
        self.create()
        with connection(self.db) as c:c.execute("PRAGMA user_version=999")
        before=self.db.read_bytes()
        self.fail("verify")
        self.fail("cancel","T1","--actor","lead","--event-id","c","--note","x")
        self.assertEqual(before,self.db.read_bytes())
    def test_unrelated_database_rejected_unchanged(self):
        with connection(self.db) as c:c.execute("CREATE TABLE unrelated(x)")
        before=self.db.read_bytes()
        self.fail("list")
        self.fail("create","T1","--title","x","--actor","lead","--event-id","e","--executor","w","--reviewer","r")
        self.assertEqual(before,self.db.read_bytes())
    def test_migration_rollback_on_failure(self):
        self.legacy()
        def broken(db,error,replay):
            db.execute("CREATE INDEX events_task_seq ON events(task_id,seq)")
            db.execute("PRAGMA user_version=1")
            raise RuntimeError("simulated interrupted upgrade")
        with patch("handoff_ledger.ledger.migrate",broken):
            with self.assertRaises(RuntimeError):Ledger.upgrade(self.db,self.root/"rollback-backup.db")
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],0)
            self.assertEqual(c.execute("SELECT name FROM sqlite_master WHERE name='events_task_seq'").fetchall(),[])
        self.assertTrue(self.ok("verify")["ok"])
        self.assertTrue(self.ok("verify",db=self.root/"rollback-backup.db")["ok"])
    def test_legacy_inconsistent_refused(self):
        self.legacy()
        with connection(self.db) as c:c.execute("UPDATE tasks SET state='{}'")
        before=self.db.read_bytes()
        with self.assertRaises(LedgerError):Ledger.upgrade(self.db,self.root/"invalid-upgrade.db")
        self.assertEqual(before,self.db.read_bytes())
    def test_cli_create_submit_pending_retry(self):
        self.create()
        self.assertEqual(self.ok("pending","--as","worker")[0]["next_action"],"submit")
        self.assertEqual(self.ok("pending","--as","checker"),[])
        one=self.submit()
        self.assertFalse(one["duplicate"])
        self.assertEqual(one["event"]["digest"],fingerprint(self.file.read_bytes()))
        self.assertTrue(self.submit()["duplicate"])
        self.assertEqual(len(self.ok("history","T1")),2)
        self.assertEqual(self.ok("pending","--as","checker")[0]["next_action"],"review")
        self.assertTrue(self.ok("verify")["ok"])
    def test_three_reviews_and_old_digest_rejected(self):
        self.create()
        old=self.submit()["event"]["digest"]
        self.review("revbad",old,"changes",version=1)
        self.assertEqual(self.ok("pending")[0]["next_action"],"submit")
        self.file.write_text("fictional revision two")
        current=self.submit("submit-two")["event"]["digest"]
        self.assertNotEqual(old,current)
        self.fail("approve","T1","--actor","lead","--event-id","old","--digest",old,"--version","1")
        self.fail("review","T1","--actor","worker","--event-id","self","--digest",current,
                  "--decision","pass","--note","x","--version","2")
        for n in range(3):
            self.review(f"r{n}",current)
        self.assertTrue(self.review("r2",current)["duplicate"])
        self.assertEqual(self.ok("pending")[0]["next_action"],"approve")
        self.fail("approve","T1","--actor","worker","--event-id","wrong","--digest",current,"--version","2")
        self.ok("approve","T1","--actor","lead","--event-id","approved","--digest",current,"--version","2")
        self.ok("complete","T1","--actor","worker","--event-id","done","--digest",current,"--version","2")
        self.assertEqual(self.ok("pending"),[])
        self.assertTrue(self.ok("verify")["ok"])
    def test_event_id_collision_rejected(self):
        self.create()
        self.submit()
        self.file.write_text("changed")
        self.fail("submit","T1","--event-id","submit","--actor","worker","--file",str(self.file))
        self.assertEqual(len(self.ok("history","T1")),2)
    def test_bad_files_no_event_or_database(self):
        self.file.unlink()
        for f in (self.file,self.root):
            self.fail("submit","T1","--event-id","e","--actor","worker","--file",str(f))
        self.file.touch()
        self.fail("submit","T1","--event-id","e","--actor","worker","--file",str(self.file))
        self.assertFalse(self.db.exists())
    def test_observable_file_change_rejected(self):
        actual=os.fstat
        calls=0
        def spoof(fd):
            nonlocal calls
            calls+=1
            if calls==2:self.file.write_text("different bytes")
            return actual(fd)
        with patch("handoff_ledger.storage.os.fstat",side_effect=spoof):
            with self.assertRaises(LedgerError):artifact_digest(self.file,LedgerError)
    def test_backup_restore_consistent_and_no_overwrite(self):
        self.create()
        self.submit()
        backup=self.root/"backup.sqlite"
        restored=self.root/"restored.sqlite"
        self.assertTrue(self.ok("backup",str(backup))["ok"])
        self.assertTrue(self.ok("restore",str(backup),db=restored)["ok"])
        self.assertEqual(self.ok("history","T1"),self.ok("history","T1",db=restored))
        before=backup.read_bytes()
        self.fail("backup",str(backup))
        self.assertEqual(backup.read_bytes(),before)
        self.fail("restore",str(backup),db=restored)
        self.fail("backup",str(self.db))
    def test_backup_invalid_snapshot_no_destination(self):
        self.create()
        with connection(self.db) as c:c.execute("UPDATE ledger_tasks SET state='{}'")
        dest=self.root/"invalid.sqlite"
        self.fail("backup",str(dest))
        self.assertFalse(dest.exists())
        self.assertFalse(list(self.root.glob(".handoff-snapshot-*")))
    def test_backup_missing_source_no_file(self):
        dest=self.root/"backup.sqlite"
        self.fail("backup",str(dest))
        self.assertFalse(dest.exists())
        self.assertFalse(self.db.exists())
    def test_backup_from_wal_database_is_standalone(self):
        self.create()
        c=sqlite3.connect(self.db)
        try:
            self.assertEqual(c.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
            self.submit()
            dest=self.root/"wal-backup.sqlite"
            self.ok("backup",str(dest),timeout=15)
            self.assertEqual(self.ok("verify",db=dest)["events"],2)
            self.assertFalse(Path(str(dest)+"-wal").exists())
            self.assertFalse(Path(str(dest)+"-shm").exists())
            with connection(dest) as checked:
                self.assertEqual(checked.execute("PRAGMA journal_mode").fetchone()[0],"delete")
        finally:
            c.close()
    def test_backup_legacy_read_only(self):
        self.legacy()
        before=self.db.read_bytes()
        dest=self.root/"legacy-snapshot.sqlite"
        self.ok("backup",str(dest))
        self.assertEqual(self.db.read_bytes(),before)
        self.assertEqual(self.ok("verify",db=dest),{"ok":True,"events":1,"tasks":1})
    def test_backup_snapshot_with_uncommitted_write(self):
        self.create()
        c=sqlite3.connect(self.db)
        try:
            c.execute("BEGIN IMMEDIATE")
            c.execute("UPDATE ledger_tasks SET state='{}'")
            dest=self.root/"backup.sqlite"
            self.ok("backup",str(dest),timeout=15)
            self.assertTrue(self.ok("verify",db=dest)["ok"])
        finally:
            c.rollback()
            c.close()
    def test_conflicting_submissions_across_processes(self):
        self.create()
        alt=self.root/"alt.txt";alt.write_text("different")
        def submit_one(row):
            return self.command("submit","T1","--actor","worker","--event-id",row[0],"--file",str(row[1]),timeout=15)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(submit_one,[("submit-left",self.file),("submit-right",alt)]))
        self.assertEqual(sorted(x.returncode for x in result),[0,2])
        self.assertEqual(self.ok("verify")["events"],2)
    def test_process_crash_rolls_back_uncommitted_events_and_state(self):
        self.create()
        child="""import os,sqlite3,sys
c=sqlite3.connect(sys.argv[1]);c.execute('BEGIN IMMEDIATE')
c.execute("UPDATE ledger_tasks SET state='{}'")
c.execute("INSERT INTO ledger_events(event_id,task_id,payload,digest,recorded_at) VALUES('bad','T1','{}','bad','bad')")
os._exit(9)
"""
        res=subprocess.run([sys.executable,"-c",child,str(self.db)])
        self.assertEqual(res.returncode,9)
        self.assertEqual(self.ok("verify")["events"],1)
        self.assertEqual(self.ok("show","T1")["status"],"assigned")
    def test_json_errors_and_invalid_apply_null(self):
        self.create()
        r=self.fail("--json-errors","show","missing")
        self.assertEqual(json.loads(r.stderr)["ok"],False)
        self.fail("apply","-",input="null")
        self.assertEqual(self.ok("verify")["events"],1)
    def test_queries_are_read_only(self):
        self.create()
        before=self.db.read_bytes()
        for args in [("list",),("show","T1"),("history","T1"),("verify",),("pending",)]:
            self.ok(*args)
        self.assertEqual(before,self.db.read_bytes())
    def test_a_b_a_rejects_delayed_review_and_approval(self):
        self.create()
        a=self.submit()["event"]["digest"]
        self.review("changes-a",a,"changes",version=1)
        self.file.write_text("B")
        b=self.submit("submit-b")["event"]["digest"]
        self.review("changes-b",b,"changes",version=2)
        self.file.write_text("fictional")
        self.assertEqual(self.submit("submit-a3")["event"]["digest"],a)
        self.fail("review","T1","--actor","checker","--event-id","old-review",
                  "--digest",a,"--version","1","--decision","pass","--note","delayed")
        for n in range(3):
            self.review(f"r-a3-{n}",a,version=3)
        self.fail("approve","T1","--actor","lead","--event-id","old-approve","--digest",a,"--version","1")
        self.ok("approve","T1","--actor","lead","--event-id","a3-ok","--digest",a,"--version","3")
        self.fail("complete","T1","--actor","worker","--event-id","old-end","--digest",a,"--version","1")
        self.ok("complete","T1","--actor","worker","--event-id","a3-end","--digest",a,"--version","3")
        self.assertEqual(self.ok("show","T1")["status"],"completed")
        self.assertTrue(self.ok("verify")["ok"])
    def test_apply_requires_submission_version_for_new_reviews(self):
        self.create()
        digest=self.submit()["event"]["digest"]
        event={"id":"r","task":"T1","actor":"checker","type":"review","digest":digest,
               "decision":"pass","note":"missing version"}
        self.fail("apply","-",input=json.dumps(event))
        self.assertEqual(self.ok("verify")["events"],2)
    def test_chain_detects_timestamp_tampering(self):
        self.create()
        with connection(self.db) as c:c.execute("UPDATE ledger_events SET recorded_at='tampered'")
        self.fail("verify")
    def test_chain_detects_removed_task_history(self):
        self.create()
        with connection(self.db) as c:
            c.execute("DELETE FROM ledger_events")
            c.execute("DELETE FROM ledger_tasks")
        self.fail("verify")
    def test_external_checkpoint_detects_coherent_truncation(self):
        self.create()
        self.submit()
        cp=self.ok("checkpoint")
        anch=self.root/"anchor.json";anch.write_text(json.dumps(cp))
        self.assertTrue(self.ok("verify","--anchor",str(anch))["ok"])
        with connection(self.db) as c:
            from handoff_ledger.ledger import canonical,transition
            c.execute("DELETE FROM event_chain WHERE seq=2")
            c.execute("DELETE FROM ledger_events WHERE seq=2")
            c.execute("UPDATE ledger_tasks SET state=?",(canonical(transition(None,CREATE)),))
        # Replayed prefix remains valid; the independently retained anchor detects truncation.
        self.assertEqual(self.ok("verify")["events"],1)
        self.fail("verify","--anchor",str(anch))
    def test_external_checkpoint_detects_rebuilt_chain(self):
        self.create()
        anch=self.root/"anchor.json";anch.write_text(json.dumps(self.ok("checkpoint")))
        from handoff_ledger.storage import chain_step,chain_genesis
        c=sqlite3.connect(self.db);c.row_factory=sqlite3.Row
        try:
            c.execute("UPDATE ledger_events SET recorded_at='forged time'")
            row=c.execute("SELECT * FROM events").fetchone()
            c.execute("UPDATE event_chain SET chain_digest=?",(chain_step(chain_genesis(0),row),))
            c.commit()
        finally:c.close()
        self.assertTrue(self.ok("verify")["ok"])
        self.fail("verify","--anchor",str(anch))
    def test_missing_verify_does_not_create_database(self):
        self.fail("verify")
        self.assertFalse(self.db.exists())
    def test_deep_json_is_handled(self):
        self.create()
        nested="["*2000+"0"+"]"*2000
        r=self.fail("--json-errors","apply","-",input=nested)
        self.assertFalse(json.loads(r.stderr)["ok"])
        self.assertEqual(self.ok("verify")["events"],1)
    def test_upgrade_legacy_with_unversioned_reviews(self):
        self.legacy()
        from handoff_ledger.ledger import canonical,transition
        digest=fingerprint(b"legacy")
        events=[{"id":"s","task":"T1","actor":"worker","type":"submit","digest":digest},
                {"id":"r","task":"T1","actor":"checker","type":"review","digest":digest,
                 "decision":"pass","note":"legacy pass"}]
        state=transition(None,CREATE)
        with connection(self.db) as c:
            for e in events:
                payload=canonical(e);state=transition(state,e)
                c.execute("INSERT INTO events(event_id,task_id,payload,digest,recorded_at) VALUES(?,?,?,?,?)",
                          (e["id"],e["task"],payload,fingerprint(payload.encode()),"2026-01-01T00:00:00+00:00"))
            c.execute("UPDATE tasks SET state=?",(canonical(state),))
        before=self.ok("history","T1")
        self.ok("upgrade","--backup",str(self.root/"upgrade-backup.db"))
        self.assertEqual(self.ok("history","T1"),before)
        self.assertEqual(self.ok("checkpoint")["legacy_through"],3)
        self.assertTrue(self.ok("apply","-",input=json.dumps(events[1]))["duplicate"])
        self.fail("apply","-",input=json.dumps(events[1]|{"id":"new"}))
        self.review("new-versioned",digest,version=1)
        self.assertTrue(self.ok("verify")["ok"])
    def test_upgrade_draft_schema_one(self):
        self.legacy()
        with connection(self.db) as c:
            c.execute("CREATE INDEX events_task_seq ON events(task_id,seq)")
            c.execute("PRAGMA user_version=1")
        self.assertEqual(self.ok("verify")["events"],1)
        self.ok("upgrade","--backup",str(self.root/"upgrade-backup.db"))
        self.assertEqual(self.ok("checkpoint")["legacy_through"],1)
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],SCHEMA_VERSION)

    def test_incompatible_old_writer_cannot_commit_to_compatibility_views(self):
        self.create()
        before=self.db.read_bytes()
        with connection(self.db) as c:
            # The v0.1 writer uses the names events/tasks and ignores user_version.
            c.execute("CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, task_id TEXT NOT NULL,payload TEXT NOT NULL,digest TEXT NOT NULL,recorded_at TEXT NOT NULL)")
            c.execute("CREATE TABLE IF NOT EXISTS tasks (task_id TEXT PRIMARY KEY,state TEXT NOT NULL)")
            for statement in ("INSERT INTO events(event_id,task_id,payload,digest,recorded_at) VALUES('old','T1','{}','a','a')",
                              "UPDATE tasks SET state='{}'", "DELETE FROM events"):
                with self.assertRaises(sqlite3.OperationalError):
                    c.execute(statement)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertTrue(self.ok("verify")["ok"])
    def test_tampered_snapshot_cannot_complete_or_approve(self):
        self.create()
        digest=self.submit()["event"]["digest"]
        with connection(self.db) as c:
            state=json.loads(c.execute("SELECT state FROM ledger_tasks").fetchone()[0])
            state["status"]="approved";state["passed"]=3
            c.execute("UPDATE ledger_tasks SET state=?",(json.dumps(state),))
        before=self.db.read_bytes()
        self.fail("complete","T1","--actor","worker","--event-id","forged","--digest",digest,"--version","1")
        self.fail("approve","T1","--actor","lead","--event-id","forged2","--digest",digest,"--version","1")
        self.assertEqual(self.db.read_bytes(),before)
        with connection(self.db) as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM ledger_events").fetchone()[0],2)
    def test_tampered_chain_refuses_all_mutations_even_duplicates(self):
        self.create()
        with connection(self.db) as c:
            c.execute("UPDATE event_chain SET chain_digest='bad'")
        before=self.db.read_bytes()
        self.fail("cancel","T1","--actor","lead","--event-id","cancel","--note","x")
        self.fail("apply","-",input=json.dumps(CREATE))
        self.assertEqual(self.db.read_bytes(),before)
    def test_replay_before_write_keeps_correct_legacy_retry(self):
        self.create()
        self.assertTrue(self.ok("apply","-",input=json.dumps(CREATE))["duplicate"])
    def test_v2_draft_upgrade_preserves_chain_and_anchor(self):
        # Convert a schema 3 database to the exact schema 2 table layout for a migration fixture.
        self.create()
        self.submit()
        anchor=self.ok("checkpoint")
        hist=self.ok("history","T1")
        with connection(self.db) as c:
            c.execute("DROP VIEW events");c.execute("DROP VIEW tasks")
            c.execute("ALTER TABLE ledger_events RENAME TO events")
            c.execute("ALTER TABLE ledger_tasks RENAME TO tasks")
            c.execute("PRAGMA user_version=2")
        self.ok("upgrade","--backup",str(self.root/"upgrade-backup.db"))
        self.assertEqual(self.ok("checkpoint"),anchor)
        self.assertEqual(self.ok("history","T1"),hist)
        self.assertEqual(self.ok("verify")["events"],2)
    def test_modified_compatibility_view_rejected(self):
        self.create()
        with connection(self.db) as c:
            c.execute("DROP VIEW tasks")
            c.execute("CREATE VIEW tasks AS SELECT * FROM ledger_tasks WHERE 1=0")
        self.fail("verify")
        self.fail("cancel","T1","--actor","lead","--event-id","c","--note","x")

    def test_legacy_write_requires_explicit_upgrade(self):
        self.legacy()
        before=self.db.read_bytes()
        self.fail("submit","T1","--actor","worker","--event-id","submit","--file",str(self.file))
        self.fail("apply","-",input=json.dumps(CREATE))
        with self.assertRaisesRegex(LedgerError,"upgrade --backup"):
            Ledger(self.db)
        self.assertEqual(self.db.read_bytes(),before)
        self.assertTrue(self.ok("verify")["ok"])
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],0)
    def test_upgrade_requires_backup_destination(self):
        self.legacy()
        before=self.db.read_bytes()
        self.fail("upgrade")
        self.fail("upgrade","--backup",str(self.root/"no-dir"/"backup.db"))
        self.assertEqual(self.db.read_bytes(),before)
    def test_upgrade_never_overwrites_backup(self):
        self.legacy()
        before=self.db.read_bytes()
        dest=self.root/"backup.db";dest.write_text("existing user's file")
        self.fail("upgrade","--backup",str(dest))
        self.assertEqual(dest.read_text(),"existing user's file")
        self.assertEqual(self.db.read_bytes(),before)
        self.fail("upgrade","--backup",str(self.db))
        self.assertEqual(self.db.read_bytes(),before)
    def test_upgrade_snapshot_contains_exact_preupgrade_history(self):
        self.legacy()
        hist=self.ok("history","T1")
        snapshot=self.ok("list")
        backup=self.root/"before.db"
        result=self.ok("upgrade","--backup",str(backup))
        self.assertTrue(result["upgraded"])
        self.assertEqual(result["schema_version"],SCHEMA_VERSION)
        self.assertTrue(self.ok("verify",db=backup)["ok"])
        self.assertEqual(self.ok("list",db=backup),snapshot)
        self.assertEqual(self.ok("history","T1",db=backup),hist)
        self.assertEqual(self.ok("history","T1"),hist)
        with connection(backup) as c:
            self.assertEqual(c.execute("PRAGMA user_version").fetchone()[0],0)
        repeat=self.ok("upgrade","--backup",str(self.root/"not-created.db"))
        self.assertFalse(repeat["upgraded"])
        self.assertFalse((self.root/"not-created.db").exists())
    def test_upgrade_requires_existing_valid_source(self):
        backup=self.root/"no-source.db"
        self.fail("upgrade","--backup",str(backup))
        self.assertFalse(self.db.exists())
        self.assertFalse(backup.exists())
        self.db.touch()
        self.fail("upgrade","--backup",str(backup))
        self.assertEqual(self.db.stat().st_size,0)
    def test_concurrent_upgrades_one_snapshot(self):
        self.legacy()
        def run(i):
            return self.ok("upgrade","--backup",str(self.root/f"backup{i}.db"),timeout=20)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            result=list(pool.map(run,range(2)))
        self.assertEqual(sum(x["upgraded"] for x in result),1)
        self.assertEqual(len(list(self.root.glob("backup*.db"))),1)
        self.assertTrue(self.ok("verify")["ok"])
    def test_upgrade_wal_original(self):
        self.legacy()
        with connection(self.db) as c:
            self.assertEqual(c.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
        backup=self.root/"wal-before.db"
        before=self.ok("history","T1")
        self.assertTrue(self.ok("upgrade","--backup",str(backup),timeout=20)["upgraded"])
        self.assertEqual(self.ok("history","T1",db=backup),before)
        self.assertEqual(self.ok("history","T1"),before)
        self.assertTrue(self.ok("verify")["ok"])
    def test_existing_empty_file_initializes_without_upgrade(self):
        self.db.touch()
        self.create()
        self.assertEqual(self.ok("verify"),{"ok":True,"events":1,"tasks":1})
    def test_concurrent_initialization_of_new_ledger(self):
        barrier=threading.Barrier(6)
        def create_one(i):
            barrier.wait(timeout=15)
            l=Ledger(self.db)
            try:
                return l.apply(CREATE|{"task":f"T{i}","id":f"c{i}"})["duplicate"]
            finally:
                l.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(create_one,range(6))),[False]*6)
        self.assertEqual(self.ok("verify"),{"ok":True,"events":6,"tasks":6})
    def test_sidecar_destinations_are_rejected_for_backup_restore_and_create(self):
        self.create()
        before=self.db.read_bytes()
        backup=self.root/"backup.db";self.ok("backup",str(backup))
        for suffix in ("-journal","-wal","-shm","-WAL"):
            path=Path(str(self.db)+suffix)
            self.fail("backup",str(path))
            self.fail("restore",str(backup),db=path)
            self.fail("create","T2","--actor","lead","--event-id","x","--title","Fictional",
                      "--executor","worker","--reviewer","checker",db=path)
            self.assertFalse(path.exists())
        self.assertEqual(before,self.db.read_bytes())
        self.assertTrue(self.ok("verify")["ok"])
    def test_sidecar_backup_for_upgrade_rejected_unchanged(self):
        self.legacy()
        before=self.db.read_bytes()
        for suffix in ("-journal","-wal","-shm"):
            path=Path(str(self.db)+suffix)
            self.fail("upgrade","--backup",str(path))
            self.assertFalse(path.exists())
        self.assertEqual(before,self.db.read_bytes())
        self.assertEqual(self.ok("verify")["events"],1)

    def test_corrupt_file_rejected(self):
        self.db.write_bytes(b"not a database")
        before=self.db.read_bytes()
        self.fail("verify")
        self.assertEqual(before,self.db.read_bytes())

if __name__=="__main__":unittest.main()
