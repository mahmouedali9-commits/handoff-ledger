"""Regression tests for the verified offline dashboard."""
import base64
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from handoff_ledger.dashboard import snapshot, render_report, write_dashboard, STATUSES
from handoff_ledger.ledger import Ledger, LedgerError, canonical, fingerprint, transition


class Inspect(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.script = []
        self.style = []
        self.inside = None
    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag in ("script","style"): self.inside = tag
    def handle_endtag(self, tag):
        if tag == self.inside: self.inside = None
    def handle_data(self, data):
        if self.inside: getattr(self,self.inside).append(data)


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db = self.root / "ledger.db"
        self.out = self.root / "report.html"
        self.ledger = Ledger(self.db)
    def tearDown(self):
        self.ledger.close()
        self.tmp.cleanup()

    def create(self, task="T1", title="Fictional", rounds=2):
        return self.ledger.apply(dict(id=task+"-create",task=task,actor="lead",type="create",
                       title=title,executor="worker",reviewer="reviewer",owner="lead",rounds=rounds))
    def submit(self, task="T1"):
        digest = fingerprint(b"pretend artifact")
        self.ledger.apply(dict(id=task+"-submit",task=task,actor="worker",type="submit",digest=digest))
        return digest
    def review(self, digest, task="T1", idx=1, decision="pass", note="Fictional review"):
        return self.ledger.apply(dict(id=f"{task}-r{idx}",task=task,actor="reviewer",type="review",
                                     digest=digest,version=1,decision=decision,note=note))
    def test_waiting_filter_and_rtl(self):
        self.create()
        self.submit()
        page = render_report(snapshot(self.db), "ar")
        self.assertIn('data-waiting="reviewer"', page)
        self.assertNotIn('data-waiting="worker"', page)
        self.assertIn('dir="rtl"', page)
        self.assertIn('<bdi dir="ltr"><strong id="count">1</strong> / 1</bdi>', page)
        self.assertIn("الجولات الناجحة / إجمالي الجولات", page)
        self.assertIn("مسح الفلاتر", page)

    def test_waiting_name_is_escaped(self):
        self.create()
        data = snapshot(self.db)
        data["pending"]["T1"]["waiting_for"] = 'a"><img>'
        page = render_report(data)
        self.assertIn('data-waiting="a&quot;&gt;&lt;img&gt;"', page)
        self.assertIn('value="a&quot;&gt;&lt;img&gt;"', page)
        self.assertNotIn('<img>', page)

    @unittest.skipUnless(shutil.which("node"), "optional JS runtime")
    def test_filter_intersection_and_reset(self):
        from handoff_ledger.dashboard import SCRIPT
        dom = """
const elements = {};
for (const id of ['query','status','actor','waiting','count','empty','reset','queue']) {
  elements[id] = {value:'', addEventListener(type, fn){const prev=this[type]; this[type]=()=>{if(prev)prev();fn()}}, focus(){}};
}
const items = ['reviewer','worker',''].map(waiting => ({
  textContent:'Alpha', dataset:{waiting,executor:'worker',status:'assigned'}
}));
const document = {getElementById:id=>elements[id], querySelectorAll:()=>items};
"""
        checks = """
const assert = require('assert');
query.value='ALP'; actor.value='worker'; waiting.value='reviewer'; status.value='assigned';
waiting.input();
assert.deepStrictEqual(items.map(item=>item.hidden), [false,true,true]);
assert.strictEqual(count.textContent,'1');
status.value='completed'; status.input();
assert.strictEqual(empty.hidden,false);
elements.reset.click();
assert.strictEqual(count.textContent,'3');
items.forEach((item,i)=>Object.assign(item.dataset, {
  owner:i===1?'B':'A',status:i===2?'completed':'awaiting_approval'
}));
queue.value='*';queue.input();
assert.strictEqual(count.textContent,'2');
queue.value='A';queue.input();
assert.deepStrictEqual(items.map(item=>item.hidden),[false,true,true]);
elements.reset.click();
assert.strictEqual(queue.value,'');
assert.strictEqual(count.textContent,'3');
assert.ok(empty.hidden && [actor,query,status,waiting].every(el=>!el.value));
"""
        subprocess.run(["node", "-e", dom + SCRIPT + checks], check=True, timeout=10)

    def test_empty_owner_queue(self):
        page = render_report(snapshot(self.db))
        self.assertIn('id="queue"', page)
        self.assertIn('Filters only change the view', page)
        self.assertIn('All owners', page)

    def test_owner_options_only_awaiting(self):
        self.create(rounds=1)
        self.review(self.submit())
        self.create("OTHER")
        data = snapshot(self.db)
        data["tasks"][0]["owner"] = 'a"><img>'
        page = render_report(data, "ar")
        self.assertIn("التصفية للعرض فقط", page)
        self.assertNotIn("<img>", page)
        options = page.split('id="queue">')[1].split("</select>")[0]
        for task in data["tasks"]:
            if task["status"] == "awaiting_approval":
                from html import escape
                self.assertIn(escape(task["owner"]), options)

    def test_snapshot_exact_counts_and_pending(self):
        self.create()
        digest = self.submit()
        self.review(digest)
        self.create("NEXT")
        data = snapshot(self.db)
        self.assertEqual(data["result"],{"ok":True,"tasks":2,"events":4})
        self.assertEqual(data["pending"]["T1"]["waiting_for"],"reviewer")
        self.assertEqual(data["pending"]["NEXT"]["next_action"],"submit")
        self.assertEqual(len(data["histories"]["T1"]),3)

    def test_all_statuses_render_and_filters_roles(self):
        for index, status in enumerate(STATUSES):
            task=f"T{index}"; self.create(task, title="Demo "+status,rounds=1)
            if status=="assigned": continue
            if status=="cancelled":
                self.ledger.apply(dict(id=task+"-cancel",task=task,actor="lead",type="cancel",note="Fictional"))
                continue
            digest=self.submit(task)
            if status=="in_review": continue
            self.review(digest,task,decision="changes" if status=="changes_requested" else "pass")
            if status in ("changes_requested","awaiting_approval"): continue
            self.ledger.apply(dict(id=task+"-approve",task=task,actor="lead",type="approve",digest=digest,version=1))
            if status=="completed":
                self.ledger.apply(dict(id=task+"-complete",task=task,actor="worker",type="complete",digest=digest,version=1))
        page=render_report(snapshot(self.db))
        parser=Inspect();parser.feed(page)
        cards=[d for tag,d in parser.tags if tag=="article"]
        self.assertEqual({d["data-status"] for d in cards},set(STATUSES))
        self.assertTrue(all(d["data-executor"]=="worker" and d["data-owner"]=="lead" for d in cards))
        self.assertIn("Review passes",page)
        self.assertIn("Event timeline",page)

    def test_verified_read_only_report_arabic_and_english(self):
        self.create(title="مراجعة إعلان تجريبي")
        before=self.db.read_bytes()
        result=write_dashboard(self.db,self.out,"ar")
        self.assertEqual(result["tasks"],1)
        self.assertTrue(result["read_only"])
        page=self.out.read_text()
        self.assertIn('lang="ar" dir="rtl"',page)
        self.assertIn("مراجعة إعلان تجريبي",page)
        self.assertIn("بانتظار الاعتماد",page) # filter option
        self.assertEqual(self.db.read_bytes(),before)
        self.assertIn('lang="en" dir="ltr"',render_report(snapshot(self.db),"en"))
        if os.name=="posix": self.assertEqual(self.out.stat().st_mode & 0o077,0)

    def test_report_requires_verified_history(self):
        self.create()
        c=sqlite3.connect(self.db)
        with c:c.execute("UPDATE ledger_tasks SET state='{}'")
        c.close()
        before=self.db.read_bytes()
        with self.assertRaises(LedgerError):write_dashboard(self.db,self.out)
        self.assertFalse(self.out.exists())
        self.assertEqual(self.db.read_bytes(),before)

    def test_wal_writer_cannot_mix_snapshot(self):
        # A separate writer commits after verification but before task projection.
        self.ledger.db.execute("PRAGMA journal_mode=WAL")
        self.create()
        original = Ledger.list
        changed = False
        def after_verify(reading):
            nonlocal changed
            if not changed:
                changed=True
                self.create("LATER")
            return original(reading)
        with patch.object(Ledger,"list",after_verify):
            data=snapshot(self.db)
        self.assertTrue(changed)
        self.assertEqual(data["result"]["tasks"],1)
        self.assertEqual([task["task"] for task in data["tasks"]],["T1"])
        self.assertEqual(snapshot(self.db)["result"]["tasks"],2)
        self.assertFalse(self.ledger.db.in_transaction)

    def test_checkpoint_enforced_in_same_snapshot(self):
        self.create()
        anchor=self.ledger.checkpoint()
        result=write_dashboard(self.db,self.out,anchor=anchor)
        self.assertTrue(result["anchored"])
        self.assertIn("External checkpoint matched",self.out.read_text())
        self.create("T2")
        other=self.root/"other.html"
        with self.assertRaises(LedgerError):write_dashboard(self.db,other,anchor=anchor)
        self.assertFalse(other.exists())

    def test_existing_and_symlink_destinations_never_replaced(self):
        self.create()
        self.out.write_bytes(b"untouched")
        with self.assertRaises(LedgerError):write_dashboard(self.db,self.out)
        self.assertEqual(self.out.read_bytes(),b"untouched")
        self.out.unlink()
        missing=self.root/"missing"
        try:self.out.symlink_to(missing)
        except (OSError,NotImplementedError):self.skipTest("symlinks unavailable")
        with self.assertRaises(LedgerError):write_dashboard(self.db,self.out)
        self.assertTrue(self.out.is_symlink())
        self.assertFalse(missing.exists())

    def test_no_partial_report_on_publish_error(self):
        self.create()
        with patch("handoff_ledger.dashboard.os.link",side_effect=OSError("emulated failure")):
            with self.assertRaises(OSError):write_dashboard(self.db,self.out)
        self.assertFalse(self.out.exists())
        self.assertEqual(list(self.root.glob(".handoff-report-*")),[])

    def test_missing_database_and_wrong_suffix_refused(self):
        missing=self.root/"missing.db"
        with self.assertRaises(LedgerError):write_dashboard(missing,self.out)
        self.assertFalse(missing.exists())
        self.assertFalse(self.out.exists())
        with self.assertRaises(LedgerError):write_dashboard(self.db,self.root/"x.db")

    def test_escaping_and_csp(self):
        malicious='<img src="https://evil.example" onerror="alert(1)"><script>alert(1)</script>'
        self.create(title=malicious)
        self.review(self.submit(),note='</script><svg onload="alert(2)">')
        page=render_report(snapshot(self.db))
        self.assertNotIn(malicious,page)
        self.assertIn("&lt;img",page)
        self.assertIn("&lt;/script&gt;&lt;svg",page)
        parser=Inspect();parser.feed(page)
        tags=parser.tags
        self.assertFalse(any(tag in ("img","svg","iframe","link","form") for tag,_ in tags))
        self.assertTrue(all(not any(k.startswith("on") for k in d) for _,d in tags))
        self.assertEqual(sum(t=="script" for t,_ in tags),1)
        policy=next(d["content"] for tag,d in tags if tag=="meta" and d.get("http-equiv")=="Content-Security-Policy")
        for content in (parser.script,parser.style):
            digest=base64.b64encode(hashlib.sha256("".join(content).encode()).digest()).decode()
            self.assertIn("'sha256-"+digest+"'",policy)
        self.assertIn("default-src 'none'",policy)
        self.assertIn("connect-src 'none'",policy)
        self.assertNotIn("unsafe-inline",policy)

    def test_legacy_snapshot_read_only_no_upgrade(self):
        legacy=self.root/"legacy.db"
        event=dict(id="legacy",task="LEG",actor="lead",type="create",title="Old task",
                   executor="worker",reviewer="reviewer",owner="lead",rounds=1)
        payload=canonical(event)
        c=sqlite3.connect(legacy)
        with c:
            c.executescript("CREATE TABLE events(seq INTEGER PRIMARY KEY AUTOINCREMENT,event_id TEXT UNIQUE NOT NULL,task_id TEXT NOT NULL,payload TEXT NOT NULL,digest TEXT NOT NULL,recorded_at TEXT NOT NULL);CREATE TABLE tasks(task_id TEXT PRIMARY KEY,state TEXT NOT NULL);")
            c.execute("INSERT INTO events(event_id,task_id,payload,digest,recorded_at) VALUES(?,?,?,?,?)",
                (event["id"],event["task"],payload,fingerprint(payload.encode()),"2026-01-01T00:00:00+00:00"))
            c.execute("INSERT INTO tasks VALUES(?,?)",(event["task"],canonical(transition(None,event))))
        c.close()
        before=legacy.read_bytes()
        self.assertEqual(snapshot(legacy)["schema"],0)
        write_dashboard(legacy,self.out)
        self.assertEqual(before,legacy.read_bytes())

    def test_cli_and_json_error(self):
        self.create()
        env=os.environ|{"PYTHONPATH":str(Path(__file__).resolve().parents[1]/"src")}
        cmd=[sys.executable,"-m","handoff_ledger","--db",str(self.db),"--json-errors","dashboard",str(self.out),"--lang","ar"]
        result=subprocess.run(cmd,env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(json.loads(result.stdout)["language"],"ar")
        error=subprocess.run(cmd,env=env,capture_output=True,text=True)
        self.assertEqual(error.returncode,2)
        self.assertFalse(json.loads(error.stderr)["ok"])

    def test_rtl_header_and_empty_submission_version(self):
        self.create("T1")
        page=render_report(snapshot(self.db),"ar")
        self.assertIn('class="timestamp" dir="ltr"',page)
        self.assertIn("white-space:nowrap",page)
        self.assertIn("<dt>رقم التسليم</dt><dd><bdi>لا يوجد</bdi></dd>",page)
        # Submitted versions stay numeric; the ledger itself still uses 0.
        self.assertEqual(self.ledger.get("T1")["version"],0)
        self.submit("T1")
        page=render_report(snapshot(self.db),"ar")
        self.assertIn("<dt>رقم التسليم</dt><dd><bdi>1</bdi></dd>",page)

    def test_empty_ledger(self):
        result=write_dashboard(self.db,self.out)
        self.assertEqual(result["tasks"],0)
        self.assertIn("No tasks match",self.out.read_text())

if __name__=="__main__": unittest.main()
