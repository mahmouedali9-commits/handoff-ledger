import concurrent.futures
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from handoff_ledger.ledger import Ledger, LedgerError, fingerprint

A=fingerprint(b"revision A")
B=fingerprint(b"revision B")
def make_create(**changes):
    return dict(id="e1", task="T1", actor="lead", type="create", title="Fictional task",
                executor="worker", reviewer="checker", owner="lead", rounds=3) | changes

class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/"ledger.db"
        self.l=Ledger(self.path)
    def tearDown(self):
        self.l.close()
        self.tmp.cleanup()
    def event(self,id,actor,type,**fields):
        if type in ("review","approve","complete") and "version" not in fields:
            fields["version"]=self.l.get("T1")["version"]
        return dict(id=id,task="T1",actor=actor,type=type,**fields)
    def apply(self,id,actor,type,**fields):
        return self.l.apply(self.event(id,actor,type,**fields))
    def init(self,rounds=3):
        self.l.apply(make_create(rounds=rounds))
        self.apply("e2","worker","submit",digest=A)
    def review(self,id,digest=A,decision="pass"):
        return self.apply(id,"checker","review",digest=digest,decision=decision,note="Checked")
    def test_complete_requires_three_rounds_and_approval(self):
        self.init()
        for n in range(2):
            self.review(f"r{n}")
            with self.assertRaises(LedgerError):self.apply("a","lead","approve",digest=A)
        self.review("r2")
        with self.assertRaises(LedgerError):self.apply("c","worker","complete",digest=A)
        self.assertEqual(self.apply("a","lead","approve",digest=A)["task"]["status"],"approved")
        self.assertEqual(self.apply("c","worker","complete",digest=A)["task"]["status"],"completed")
        self.assertEqual(self.l.verify(),{"ok":True,"events":7,"tasks":1})
    def test_exact_duplicate_is_noop(self):
        init=make_create()
        self.assertFalse(self.l.apply(init)["duplicate"])
        self.assertTrue(self.l.apply(init)["duplicate"])
        self.assertEqual(len(self.l.history("T1")),1)
    def test_id_collision_fails(self):
        self.l.apply(make_create())
        with self.assertRaises(LedgerError):self.l.apply(make_create(title="Changed"))
        self.assertEqual(len(self.l.history("T1")),1)
    def test_self_review_rejected(self):
        with self.assertRaises(LedgerError):self.l.apply(make_create(reviewer="worker"))
        self.assertEqual(self.l.list(),[])
    def test_wrong_actor_rejected(self):
        self.init()
        with self.assertRaises(LedgerError):self.apply("r","worker","review",digest=A,decision="pass",note="Fake")
        self.assertEqual(self.l.get("T1")["passed"],0)
    def test_duplicate_review_not_extra_pass(self):
        self.init()
        self.review("r")
        self.assertTrue(self.review("r")["duplicate"])
        self.assertEqual(self.l.get("T1")["passed"],1)
    def test_revision_resets_passes_and_rejects_stale(self):
        self.init()
        self.review("r1")
        self.review("r2",decision="changes")
        with self.assertRaises(LedgerError):self.apply("submit","worker","submit",digest=A)
        self.apply("submit","worker","submit",digest=B)
        with self.assertRaises(LedgerError):self.review("stale",digest=A)
        self.assertEqual(self.l.get("T1")["passed"],0)
        self.assertEqual(self.l.get("T1")["version"],2)
        self.assertTrue(self.l.verify()["ok"])
    def test_no_resubmit_after_approval(self):
        self.init(1)
        self.review("r")
        self.apply("a","lead","approve",digest=A)
        with self.assertRaises(LedgerError):self.apply("submit","worker","submit",digest=B)
    def test_cancel_terminal_and_retry(self):
        self.init()
        cancel=self.event("cancel","lead","cancel",note="Owner cancelled")
        self.l.apply(cancel)
        self.assertTrue(self.l.apply(cancel)["duplicate"])
        with self.assertRaises(LedgerError):self.review("r")
        self.assertEqual(self.l.get("T1")["status"],"cancelled")
    def test_reject_malformed_rounds(self):
        for val in (0,11,True,"3"):
            with self.assertRaises(LedgerError):self.l.apply(make_create(rounds=val))
        self.assertEqual(self.l.list(),[])
    def test_reject_unknown_field(self):
        with self.assertRaises(LedgerError):self.l.apply(make_create(extra="unexpected"))
    def test_reject_unknown_task(self):
        with self.assertRaises(LedgerError):self.apply("s","worker","submit",digest=A)
    def test_detect_snapshot_tampering(self):
        self.init()
        self.l.db.execute("UPDATE ledger_tasks SET state='{}'")
        with self.assertRaises(LedgerError):self.l.verify()
    def test_detect_event_tampering(self):
        self.init()
        self.l.db.execute("UPDATE ledger_events SET digest=? WHERE seq=1",(B,))
        with self.assertRaises(LedgerError):self.l.verify()
    def test_concurrent_identical_delivery(self):
        e=make_create()
        def worker(_):
            l=Ledger(self.path)
            try:return l.apply(e)["duplicate"]
            finally:l.close()
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results=list(pool.map(worker,range(12)))
        self.assertEqual(results.count(False),1)
        self.assertEqual(len(self.l.history("T1")),1)
    def test_cli_actual_entry_point(self):
        root=Path(__file__).resolve().parents[1]
        env=os.environ | {"PYTHONPATH":str(root/"src")}
        cmd=[sys.executable,"-m","handoff_ledger","--db",str(self.path)]
        def run(*args,input=None):return subprocess.run(cmd+list(args),input=input,text=True,capture_output=True,env=env)
        out=run("apply","-",input=json.dumps(make_create()))
        self.assertEqual(out.returncode,0,out.stderr)
        self.assertEqual(json.loads(out.stdout)["task"]["status"],"assigned")
        self.assertEqual(run("apply","-",input='{"id":"x","id":"y"}').returncode,2)
        out=run("show","T1")
        self.assertEqual(json.loads(out.stdout)["task"],"T1")
        self.assertEqual(run("verify").returncode,0)
        self.assertEqual(run("show","missing").returncode,2)
    def test_persistence_reopen(self):
        self.init()
        l2=Ledger(self.path)
        try:self.assertEqual(l2.get("T1"),self.l.get("T1"))
        finally:l2.close()

if __name__=="__main__":
    unittest.main()
