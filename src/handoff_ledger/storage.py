"""Versioned SQLite storage, offline backups and safe file hashing."""
import hashlib
import json
import os
import sqlite3
import stat
import tempfile
import time
from pathlib import Path

SCHEMA_VERSION = 3

# Version 0 is the unversioned schema shipped by 0.1.0.
EVENTS_SQL = """CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT UNIQUE NOT NULL, task_id TEXT NOT NULL,
    payload TEXT NOT NULL, digest TEXT NOT NULL, recorded_at TEXT NOT NULL)"""
TASKS_SQL = """CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY, state TEXT NOT NULL)"""

def schema_version(db):
    return db.execute("PRAGMA user_version").fetchone()[0]

def tables(db):
    return {row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}

def check_schema(db, error):
    version = schema_version(db)
    events_table,tasks_table=("ledger_events","ledger_tasks") if version>=3 else ("events","tasks")
    expected_tables = {events_table,tasks_table} | ({"event_chain", "ledger_meta"} if version>=2 else set())
    if tables(db) != expected_tables:
        raise error("Unrecognized ledger schema")
    # Refuse unrelated or malformed databases, even if they use our table names.
    want = {
        events_table: [("seq", "INTEGER", 0, 1), ("event_id", "TEXT", 1, 0),
                   ("task_id", "TEXT", 1, 0), ("payload", "TEXT", 1, 0),
                   ("digest", "TEXT", 1, 0), ("recorded_at", "TEXT", 1, 0)],
        tasks_table: [("task_id", "TEXT", 0, 1), ("state", "TEXT", 1, 0)],
    }
    if version >= 2:
        want.update(event_chain=[("seq","INTEGER",0,1),("chain_digest","TEXT",1,0)],
                    ledger_meta=[("id","INTEGER",0,1),("legacy_through","INTEGER",1,0)])
    for table, expected in want.items():
        actual = [(r[1], r[2].upper(), r[3], r[5])
                  for r in db.execute(f"PRAGMA table_info({table})")]
        if actual != expected:
            raise error(f"Unrecognized ledger schema: {table}")
    # Check the required uniqueness constraint, not just column names.
    unique_event_id = False
    for row in db.execute(f"PRAGMA index_list({events_table})"):
        if row[2] and not row[4]:
            cols = [r[2] for r in db.execute("SELECT * FROM pragma_index_info(?)", (row[1],))]
            unique_event_id |= cols == ["event_id"]
    if not unique_event_id:
        raise error("Ledger is missing event ID uniqueness")
    if version >= 1:
        cols=[r[2] for r in db.execute("PRAGMA index_info(events_task_seq)")]
        if cols != ["task_id","seq"]:
            raise error("Versioned ledger is missing required index")
    if version >= 2: legacy_through(db,error)
    # Schema 3 preserves query names as non-writable views. Older clients cannot
    # accidentally insert/update through them, even if they ignore user_version.
    views={r[0]:r[1] for r in db.execute("SELECT name,sql FROM sqlite_master WHERE type='view'")}
    expected_views={"events":"CREATE VIEW events AS SELECT * FROM ledger_events",
                    "tasks":"CREATE VIEW tasks AS SELECT * FROM ledger_tasks"} if version>=3 else {}
    if views!=expected_views or db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='trigger' LIMIT 1"
    ).fetchone():
        raise error("Unexpected view or trigger in ledger")

def check_supported(db, error):
    version = schema_version(db)
    if version not in (0, 1, 2, SCHEMA_VERSION):
        raise error(f"Unsupported schema version {version}; use a compatible release")
    return version

def verify_physical(db, error):
    results = [r[0] for r in db.execute("PRAGMA quick_check")]
    if results != ["ok"]:
        raise error("SQLite integrity check failed")

def migrate(db, error, check_replay):
    """Caller holds an IMMEDIATE transaction. DDL and version change are atomic."""
    version = check_supported(db, error)
    if not tables(db):
        if version != 0 or db.execute(
            "SELECT 1 FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' LIMIT 1"
        ).fetchone():
            raise error("Unrecognized ledger schema")
        db.execute(EVENTS_SQL)
        db.execute(TASKS_SQL)
    check_schema(db, error)
    if version < SCHEMA_VERSION:
        verify_physical(db, error)
        check_replay()
    if version < 2:
        db.execute("CREATE INDEX IF NOT EXISTS events_task_seq ON events(task_id, seq)")
        cutoff=db.execute("SELECT COALESCE(MAX(seq),0) FROM events").fetchone()[0]
        db.execute("CREATE TABLE ledger_meta (id INTEGER PRIMARY KEY CHECK(id=1), legacy_through INTEGER NOT NULL)")
        db.execute("INSERT INTO ledger_meta VALUES(1,?)",(cutoff,))
        db.execute("CREATE TABLE event_chain (seq INTEGER PRIMARY KEY, chain_digest TEXT NOT NULL)")
        tip=chain_genesis(cutoff)
        for row in db.execute("SELECT * FROM events ORDER BY seq"):
            tip=chain_step(tip,row)
            db.execute("INSERT INTO event_chain VALUES(?,?)",(row["seq"],tip))
        db.execute("PRAGMA user_version=2")
    if version<3:
        db.execute("ALTER TABLE events RENAME TO ledger_events")
        db.execute("ALTER TABLE tasks RENAME TO ledger_tasks")
        db.execute("CREATE VIEW events AS SELECT * FROM ledger_events")
        db.execute("CREATE VIEW tasks AS SELECT * FROM ledger_tasks")
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        check_schema(db,error)

def legacy_through(db,error):
    rows=db.execute("SELECT id, legacy_through FROM ledger_meta").fetchall()
    if len(rows)!=1 or rows[0][0]!=1 or type(rows[0][1]) is not int or rows[0][1]<0:
        raise error("Invalid legacy boundary")
    return rows[0][1]

def _hash_json(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,
                                    separators=(",",":"),allow_nan=False).encode("utf-8")).hexdigest()

def chain_genesis(cutoff):
    return _hash_json({"format":"handoff-chain-v1","legacy_through":cutoff})

def chain_step(previous,row):
    return _hash_json({"previous":previous,"seq":row["seq"],"event_id":row["event_id"],
                       "task_id":row["task_id"],"payload":row["payload"],
                       "digest":row["digest"],"recorded_at":row["recorded_at"]})

def reject_sidecar_path(path,error):
    """Never treat SQLite journal/WAL/shared-memory names as database outputs."""
    if str(path)==":memory:":
        return
    names=(Path(path).name,Path(path).resolve(strict=False).name)
    if any(name.casefold().endswith(("-journal","-wal","-shm")) for name in names):
        raise error("SQLite sidecar paths (-journal, -wal, -shm) are reserved; choose a database filename")

def readonly_connection(path):
    path = Path(path).resolve(strict=True)
    if not path.is_file():
        raise OSError("Ledger path must be an existing file")
    return sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=10,
                           isolation_level=None)

HASH_CHUNK_SIZE = 1024 * 1024

def artifact_digest(path, error):
    """Hash a regular nonempty file; reject observable changes during read."""
    return stable_file_digest(path, error, allow_empty=False)

def stable_file_digest(path, error, *, allow_empty):
    """Reject observable changes, without claiming a filesystem snapshot."""
    path = Path(path)
    if not path.is_file():
        raise error("Artifact must be an existing regular file")
    def signature(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    h = hashlib.sha256()
    size = 0
    with path.open("rb") as f:
        before = os.fstat(f.fileno())
        if not stat.S_ISREG(before.st_mode) or (not allow_empty and not before.st_size):
            raise error("Artifact must be a nonempty regular file")
        for chunk in iter(lambda:f.read(HASH_CHUNK_SIZE), b""):
            h.update(chunk)
            size += len(chunk)
        after = os.fstat(f.fileno())
    if size != before.st_size or signature(before) != signature(after) or signature(after) != signature(path.stat()):
        raise error("Artifact changed while hashing; retry with a stable file")
    return h.hexdigest()

def copy_verified(source, destination, verify, error):
    """Create a new consistent SQLite snapshot without overwriting any file."""
    reject_sidecar_path(source,error)
    reject_sidecar_path(destination,error)
    source = Path(source).resolve(strict=True)
    dest = Path(destination)
    if os.path.lexists(dest):
        raise error("Destination already exists; choose a new path")
    if not dest.parent.is_dir():
        raise error("Destination directory does not exist")
    db = readonly_connection(source)
    tmp = None
    try:
        # Check the source schema/format before creating a destination.
        check_supported(db, error)
        check_schema(db, error)
        fd, name = tempfile.mkstemp(prefix=".handoff-snapshot-", suffix=".sqlite3", dir=dest.parent)
        os.close(fd)
        tmp = Path(name)
        target = sqlite3.connect(tmp)
        try:
            deadline = time.monotonic() + 30
            def progress(status, remaining, total):
                if time.monotonic() > deadline:
                    raise error("Backup exceeded 30 seconds; retry when writers are idle")
            db.backup(target, pages=128, progress=progress, sleep=0.05)
            # Materialize one self-contained SQLite file, even if source uses WAL.
            mode=target.execute("PRAGMA journal_mode=DELETE").fetchone()[0]
            if mode.lower()!="delete":
                raise error("Could not make a self-contained database snapshot")
        finally:
            target.close()
        result = verify(tmp)
        # Same-directory hard link is atomic and fails if another writer created dest.
        os.link(tmp, dest)
        return result
    finally:
        db.close()
        if tmp is not None:
            tmp.unlink(missing_ok=True)
            for suffix in ("-journal","-wal","-shm"):
                Path(str(tmp)+suffix).unlink(missing_ok=True)
