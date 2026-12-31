"""Transactional task ledger. Actor labels are assertions, not authentication."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from .storage import (check_supported, check_schema, migrate, readonly_connection,
                      verify_physical, SCHEMA_VERSION, schema_version, legacy_through, chain_genesis, chain_step, tables, copy_verified, reject_sidecar_path)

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

def validate(event, *, legacy=False):
    if not isinstance(event,dict):
        raise LedgerError("Event must be a JSON object")
    typ=event.get("type")
    if not isinstance(typ,str) or typ not in TYPES:
        raise LedgerError("Unknown event type")
    keys={"id","task","actor","type"} | TYPES[typ]
    if typ in ("review","approve","complete"):
        if not legacy or "version" in event: keys=keys|{"version"}
        if "version" in event and (type(event["version"]) is not int or event["version"]<1):
            raise LedgerError("version must be a positive integer")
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
    if "version" in event and event["version"]!=s["version"]:
        raise LedgerError("Event refers to a stale or unknown submission version")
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
    def __init__(self,path, *, readonly=False):
        # Decide under the SQLite write lock, not from a racy path existence check.
        # An empty schema has no legacy ledger; a populated legacy schema must upgrade explicitly.
        reject_sidecar_path(path,LedgerError)
        self.db = readonly_connection(path) if readonly else sqlite3.connect(
            path, timeout=10, isolation_level=None)
        self.db.row_factory=sqlite3.Row
        try:
            self.db.execute("PRAGMA busy_timeout=10000")
            check_supported(self.db, LedgerError)
            if readonly:
                check_schema(self.db, LedgerError)
            else:
                with self.transaction():
                    version=check_supported(self.db,LedgerError)
                    if version==SCHEMA_VERSION:
                        check_schema(self.db,LedgerError)
                    elif version==0 and not tables(self.db):
                        migrate(self.db,LedgerError,self._replay)
                    else:
                        raise LedgerError("Existing legacy ledger: run upgrade --backup NEW_FILE before writing")
        except BaseException:
            self.db.close()
            raise
    @classmethod
    def upgrade(cls,path,backup_path):
        """Explicit atomic upgrade, requiring a verified backup of the original."""
        reject_sidecar_path(path,LedgerError)
        reject_sidecar_path(backup_path,LedgerError)
        src=Path(path).resolve(strict=True)
        if not src.is_file():
            raise LedgerError("Upgrade requires an existing ledger file")
        self=cls.__new__(cls)
        self.db=sqlite3.connect(src.as_uri()+"?mode=rw",uri=True,timeout=10,isolation_level=None)
        self.db.row_factory=sqlite3.Row
        def verify_copy(p):
            copy=cls(p,readonly=True)
            try: return copy.verify()
            finally: copy.close()
        try:
            self.db.execute("PRAGMA busy_timeout=10000")
            with self.transaction():
                version=check_supported(self.db,LedgerError)
                check_schema(self.db,LedgerError)
                verify_physical(self.db,LedgerError)
                result=self._replay()
                if version==SCHEMA_VERSION:
                    # Retry never creates an extra backup or changes the current database.
                    return {**result,"upgraded":False,"schema_version":version,"backup":None}
                # A reserved write lock excludes other writers while a separate
                # readonly connection snapshots the pre-migration committed DB.
                backup_result=copy_verified(src,backup_path,verify_copy,LedgerError)
                if backup_result!=result:
                    raise LedgerError("Backup does not match the pre-upgrade ledger")
                migrate(self.db,LedgerError,self._replay)
                if self._replay()!=result:
                    raise LedgerError("Upgraded ledger differs from the verified original")
                return {**result,"upgraded":True,"schema_version":SCHEMA_VERSION,
                        "backup":str(backup_path)}
        finally:
            self.close()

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
        validate(event,legacy=True) # Permit identical retries of historical events.
        payload=canonical(event)
        digest=fingerprint(payload.encode("utf-8"))
        with self.transaction():
            # Never transition from unchecked materialized state. Replay and
            # verify the whole ledger in the same write transaction before use.
            check_supported(self.db,LedgerError)
            if schema_version(self.db)!=SCHEMA_VERSION:
                raise LedgerError("Upgrade the database with the current client first")
            check_schema(self.db,LedgerError)
            self._replay()
            existing=self.db.execute("SELECT payload,digest FROM events WHERE event_id=?",(event["id"],)).fetchone()
            if existing:
                if existing["digest"]!=digest or existing["payload"]!=payload:
                    raise LedgerError("Event ID reused with different content")
                return {"duplicate":True,"task":self.get(event["task"])}
            validate(event)
            s=transition(self.get(event["task"]),event)
            now=datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            cursor=self.db.execute("INSERT INTO ledger_events(event_id,task_id,payload,digest,recorded_at) VALUES(?,?,?,?,?)",
                            (event["id"],event["task"],payload,digest,now))
            seq=cursor.lastrowid
            prev=self.db.execute("SELECT chain_digest FROM event_chain ORDER BY seq DESC LIMIT 1").fetchone()
            tip=prev[0] if prev else chain_genesis(legacy_through(self.db,LedgerError))
            row=self.db.execute("SELECT * FROM events WHERE seq=?",(seq,)).fetchone()
            self.db.execute("INSERT INTO event_chain VALUES(?,?)",(seq,chain_step(tip,row)))
            self.db.execute("INSERT INTO ledger_tasks(task_id,state) VALUES(?,?) ON CONFLICT(task_id) DO UPDATE SET state=excluded.state",
                            (event["task"],canonical(s)))
            return {"duplicate":False,"task":s}
    def _replay(self,*,with_checkpoint=False):
        chained=schema_version(self.db)>=2
        if with_checkpoint and not chained:
            raise LedgerError("Upgrade this ledger before creating or checking checkpoints")
        cutoff=legacy_through(self.db,LedgerError) if chained else None
        tip=chain_genesis(cutoff) if chained else None
        states={}
        n=0
        for row in self.db.execute("SELECT * FROM events ORDER BY seq"):
            event=json.loads(row["payload"])
            validate(event,legacy=not chained or row["seq"]<=cutoff)
            if chained:
                tip=chain_step(tip,row)
                expected=self.db.execute("SELECT chain_digest FROM event_chain WHERE seq=?",(row["seq"],)).fetchone()
                if expected is None or expected[0]!=tip:
                    raise LedgerError(f"Chain integrity mismatch at sequence {row['seq']}")
            if canonical(event)!=row["payload"] or event["id"]!=row["event_id"] or event["task"]!=row["task_id"] or fingerprint(row["payload"].encode())!=row["digest"]:
                raise LedgerError(f"Event integrity mismatch at sequence {row['seq']}")
            states[event["task"]]=transition(states.get(event["task"]),event)
            n+=1
        stored={r["task_id"]:json.loads(r["state"]) for r in self.db.execute("SELECT * FROM tasks")}
        if states!=stored: raise LedgerError("Task snapshot does not match event replay")
        # Python equality alone accepts false for 0 and true for 1.
        if canonical(states) != canonical(stored):
            raise LedgerError("Task snapshot types do not match event replay")
        if chained and self.db.execute("SELECT COUNT(*) FROM event_chain").fetchone()[0]!=n:
            raise LedgerError("Event chain size does not match history")
        result={"ok":True,"events":n,"tasks":len(states)}
        if with_checkpoint:
            return result,{"format":"handoff-chain-v1","events":n,"last_hash":tip,
                           "legacy_through":cutoff}
        return result

    def verify(self,anchor=None):
        with self.verified_snapshot(anchor) as result:
            return result

    @contextmanager
    def verified_snapshot(self, anchor=None):
        """Materialize reads inside this scope on the same readonly Ledger."""

        self.db.execute("BEGIN")
        try:
            check_supported(self.db, LedgerError)
            check_schema(self.db, LedgerError)
            verify_physical(self.db, LedgerError)
            if anchor is None:
                result=self._replay()
            else:
                result,checkpoint=self._replay(with_checkpoint=True)
                if not isinstance(anchor,dict) or canonical(anchor)!=canonical(checkpoint):
                    raise LedgerError("External checkpoint does not match this exact snapshot")
            yield result
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:self.db.execute("ROLLBACK")
            raise

    def checkpoint(self):
        self.db.execute("BEGIN")
        try:
            # The schema may have changed since this connection was opened.
            # Validate it in the very snapshot used to calculate the checkpoint.
            check_supported(self.db, LedgerError)
            check_schema(self.db, LedgerError)
            verify_physical(self.db,LedgerError)
            _,checkpoint=self._replay(with_checkpoint=True)
            self.db.execute("COMMIT")
            return checkpoint
        except BaseException:
            if self.db.in_transaction:self.db.execute("ROLLBACK")
            raise

    def pending(self, actor=None):
        """Read-only projection of the next action; actor labels are assertions."""
        if actor is not None:
            ident(actor, "actor")
        next_actions = {"assigned":("executor","submit"),
                        "changes_requested":("executor","submit"),
                        "in_review":("reviewer","review"),
                        "awaiting_approval":("owner","approve"),
                        "approved":("executor","complete")}
        result=[]
        for state in self.list():
            if state["status"] not in next_actions:
                continue
            role, action=next_actions[state["status"]]
            if actor is None or state[role] == actor:
                result.append({**state, "waiting_for":state[role],
                               "waiting_role":role,"next_action":action})
        return result
