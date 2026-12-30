"""Transactional task ledger. Actor labels are assertions, not authentication."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

class LedgerError(ValueError):
    pass

IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")
DIGEST = re.compile(r"^[a-f0-9]{64}$")
TYPES = {
    "create": {"title", "executor", "reviewer", "owner", "rounds"},
    "submit": {"digest"},
    "review": {"digest", "decision", "note"},
    "approve": {"digest"},
    "complete": {"digest"},
    "cancel": {"note"},
}

def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

def fingerprint(data):
    return hashlib.sha256(data).hexdigest()

def ident(value, label):
    if not isinstance(value, str) or not IDENT.fullmatch(value):
        raise LedgerError(f"Invalid {label}: use 1–96 letters, digits or ._:-")
    return value

def short_text(value, label, limit=500, allow_empty=False):
    if not isinstance(value,str) or len(value)>limit or (not allow_empty and not value.strip()):
        raise LedgerError(f"Invalid {label}: expected text up to {limit} characters")
    return value

def validate(event):
    if not isinstance(event,dict):
        raise LedgerError("Event must be a JSON object")
    typ=event.get("type")
    if not isinstance(typ,str) or typ not in TYPES:
        raise LedgerError("Unknown event type")
    keys={"id","task","actor","type"} | TYPES[typ]
    if set(event)!=keys:
        raise LedgerError("Event fields must match: "+", ".join(sorted(keys)))
    for key in ("id","task","actor"):
        ident(event[key],key)
    if typ=="create":
        short_text(event["title"],"title",200)
        for key in ("executor","reviewer","owner"):
            ident(event[key],key)
        if len({event[k] for k in ("executor","reviewer","owner")})!=3:
            raise LedgerError("Executor, reviewer and owner must be separate labels")
        if type(event["rounds"]) is not int or not 1<=event["rounds"]<=10:
            raise LedgerError("rounds must be an integer from 1 to 10")
    if "digest" in event and (not isinstance(event["digest"],str) or not DIGEST.fullmatch(event["digest"])):
        raise LedgerError("digest must be a lowercase SHA-256 hex string")
    if typ=="review" and event["decision"] not in ("pass","changes"):
        raise LedgerError("decision must be pass or changes")
    if "note" in event:
        short_text(event["note"],"note",1000,allow_empty=typ=="review" and event["decision"]=="pass")
    return event

def transition(state,event):
    typ=event["type"]
    actor=event["actor"]
    if typ=="create":
        if state is not None: raise LedgerError("Task already exists")
        if actor!=event["owner"]: raise LedgerError("Only the owner can create a task")
        return {k:event[k] for k in ("task","title","executor","reviewer","owner","rounds")} | {
            "status":"assigned","version":0,"digest":None,"passed":0}
    if state is None: raise LedgerError("Task does not exist")
    s=dict(state)
    if s["status"] in ("completed","cancelled"): raise LedgerError("Task is closed")
    role={"submit":"executor","review":"reviewer","approve":"owner","complete":"executor","cancel":"owner"}[typ]
    if actor!=s[role]: raise LedgerError(f"Only the {role} can record {typ}")
    if typ=="cancel":
        s["status"]="cancelled"
        return s
    if typ=="submit":
        if s["status"] not in ("assigned","changes_requested"):
            raise LedgerError("Cannot submit during review or after approval")
        if event["digest"]==s["digest"]:
            raise LedgerError("A revised submission must have a new digest")
        s.update(status="in_review",version=s["version"]+1,digest=event["digest"],passed=0)
        return s
    if event["digest"]!=s["digest"]: raise LedgerError("Event refers to a stale or unknown revision")
    if typ=="review":
        if s["status"]!="in_review": raise LedgerError("Task is not awaiting review")
        if event["decision"]=="changes":
            s.update(status="changes_requested",passed=0)
        else:
            s["passed"]+=1
            if s["passed"]==s["rounds"]:
                s["status"]="awaiting_approval"
    elif typ=="approve":
        if s["status"]!="awaiting_approval": raise LedgerError("Required review rounds are incomplete")
        s["status"]="approved"
    elif typ=="complete":
        if s["status"]!="approved": raise LedgerError("Owner approval must be recorded first")
        s["status"]="completed"
    return s

class Ledger:
    def __init__(self,path):
        self.db=sqlite3.connect(path,timeout=10,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        self.db.execute("PRAGMA busy_timeout=10000")
        self.db.execute("""CREATE TABLE IF NOT EXISTS events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT UNIQUE NOT NULL, task_id TEXT NOT NULL,
            payload TEXT NOT NULL, digest TEXT NOT NULL, recorded_at TEXT NOT NULL)""")
        self.db.execute("""CREATE TABLE IF NOT EXISTS tasks (
            task_id TEXT PRIMARY KEY, state TEXT NOT NULL)""")
    def close(self): self.db.close()
    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:self.db.execute("ROLLBACK")
            raise
    def get(self,task_id):
        row=self.db.execute("SELECT state FROM tasks WHERE task_id=?",(task_id,)).fetchone()
        return json.loads(row["state"]) if row else None
    def list(self):
        return [json.loads(r["state"]) for r in self.db.execute("SELECT state FROM tasks ORDER BY task_id")]
    def history(self,task_id):
        return [dict(seq=r["seq"],recorded_at=r["recorded_at"],event=json.loads(r["payload"]))
                for r in self.db.execute("SELECT * FROM events WHERE task_id=? ORDER BY seq",(task_id,))]
    def apply(self,event):
        validate(event)
        payload=canonical(event)
        digest=fingerprint(payload.encode("utf-8"))
        with self.transaction():
            existing=self.db.execute("SELECT payload,digest FROM events WHERE event_id=?",(event["id"],)).fetchone()
            if existing:
                if existing["digest"]!=digest or existing["payload"]!=payload:
                    raise LedgerError("Event ID reused with different content")
                return {"duplicate":True,"task":self.get(event["task"])}
            s=transition(self.get(event["task"]),event)
            now=datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            self.db.execute("INSERT INTO events(event_id,task_id,payload,digest,recorded_at) VALUES(?,?,?,?,?)",
                            (event["id"],event["task"],payload,digest,now))
            self.db.execute("INSERT INTO tasks(task_id,state) VALUES(?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state",
                            (event["task"],canonical(s)))
            return {"duplicate":False,"task":s}
    def verify(self):
        # Read snapshot: replay accepted events, compare materialized task states.
        self.db.execute("BEGIN")
        try:
            states={}
            n=0
            for row in self.db.execute("SELECT * FROM events ORDER BY seq"):
                event=json.loads(row["payload"])
                validate(event)
                if canonical(event)!=row["payload"] or event["id"]!=row["event_id"] or event["task"]!=row["task_id"] or fingerprint(row["payload"].encode())!=row["digest"]:
                    raise LedgerError(f"Event integrity mismatch at sequence {row['seq']}")
                states[event["task"]]=transition(states.get(event["task"]),event)
                n+=1
            stored={r["task_id"]:json.loads(r["state"]) for r in self.db.execute("SELECT * FROM tasks")}
            if states!=stored: raise LedgerError("Task snapshot does not match event replay")
            self.db.execute("COMMIT")
            return {"ok":True,"events":n,"tasks":len(states)}
        except BaseException:
            if self.db.in_transaction:self.db.execute("ROLLBACK")
            raise
