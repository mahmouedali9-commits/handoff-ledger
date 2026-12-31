import argparse
from contextlib import nullcontext
import json
import sqlite3
import sys
from pathlib import Path
from .ledger import Ledger, LedgerError
from .storage import HASH_CHUNK_SIZE, artifact_digest, copy_verified, stable_file_digest
from .dashboard import write_dashboard

def output(value):
    print(json.dumps(value,ensure_ascii=False,indent=2,sort_keys=True))

def file_digest(path):
    return stable_file_digest(path, LedgerError, allow_empty=True)

def brief_pending(tasks):
    if not tasks:
        return "No pending tasks."
    # repr keeps printable Unicode and escapes line breaks and control characters.
    return "\n".join(
        f"{item['task']!r} | next: {item['next_action']!r} | waiting on: {item['waiting_for']!r}"
        for item in tasks
    )

def verify_file(path):
    ledger=Ledger(path,readonly=True)
    try:
        return ledger.verify()
    finally:
        ledger.close()

def unique_pairs(pairs):
    obj={}
    for key,value in pairs:
        if key in obj: raise LedgerError(f"Duplicate JSON key: {key}")
        obj[key]=value
    return obj

def main(argv=None):
    p=argparse.ArgumentParser(description="Local task handoff ledger")
    p.add_argument("--db",default="handoffs.sqlite3",help="Local SQLite file")
    p.add_argument("--json-errors",action="store_true",help="Emit operational errors as JSON on stderr")
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("apply",help="Apply one JSON event from a file or stdin")
    a.add_argument("file",help="Use - for stdin")
    reads = argparse.ArgumentParser(add_help=False)
    reads.add_argument("--verified", action="store_true", help="Verify the entire snapshot before reading (default: unverified)")
    reads.add_argument("--anchor", metavar="PATH", help="Require exact checkpoint JSON and imply --verified")
    for command in ("show","history"):
        sub.add_parser(command, parents=[reads]).add_argument("task")
    sub.add_parser("list", parents=[reads])
    dash=sub.add_parser("dashboard",help="Export a verified read-only offline HTML snapshot")
    dash.add_argument("destination",help="New .html report path")
    dash.add_argument("--lang",choices=("en","ar"),default="en")
    dash.add_argument("--anchor",help="Compare independently retained exact checkpoint JSON")
    sub.add_parser("verify").add_argument("--anchor",help="Compare an externally stored exact checkpoint JSON")
    sub.add_parser("checkpoint",help="Print verified snapshot checkpoint JSON")
    sub.add_parser("upgrade",help="Explicit upgrade; verified backup required").add_argument("--backup",required=True,help="New path for the verified pre-upgrade backup")
    sub.add_parser("hash").add_argument("file")
    pending = sub.add_parser("pending", parents=[reads], help="Show outstanding tasks and next action")
    pending.add_argument("--as", dest="actor")
    pending.add_argument("--brief", action="store_true", help="Print one line per pending task")
    sub.add_parser("backup",help="Write a verified snapshot to a new file").add_argument("destination")
    sub.add_parser("restore",help="Restore a verified backup to a new --db path").add_argument("source")
    for command in ("create","submit","review","approve","complete","cancel"):
        parser=sub.add_parser(command)
        parser.add_argument("task")
        parser.add_argument("--actor",required=True,help="Explicit actor label, not authentication")
        parser.add_argument("--event-id",required=True,help="Unique event ID; reuse only for identical retries")
        if command == "create":
            for option in ("title","executor","reviewer"):
                parser.add_argument("--"+option,required=True)
            parser.add_argument("--rounds",type=int,default=3)
        elif command == "submit":
            parser.add_argument("--file",required=True)
        elif command in ("review","approve","complete"):
            parser.add_argument("--digest",required=True,help="Exact reviewed artifact SHA-256")
            parser.add_argument("--version",required=True,type=int,help="Exact submission version")
            if command == "review":
                parser.add_argument("--decision",choices=("pass","changes"),required=True)
                parser.add_argument("--note",required=True)
        elif command == "cancel":
            parser.add_argument("--note",required=True)
    args=p.parse_args(argv)
    ledger=None
    try:
        if args.command=="hash":
            print(file_digest(args.file))
            return 0
        if args.command in ("backup","restore"):
            source,dest = (args.db,args.destination) if args.command=="backup" else (args.source,args.db)
            result=copy_verified(source,dest,verify_file,LedgerError)
            output({"ok":True,"verified":result,"destination":str(dest)})
            return 0
        if args.command=="dashboard":
            anchor=json.loads(Path(args.anchor).read_text(encoding="utf-8"),object_pairs_hook=unique_pairs) if args.anchor else None
            if args.anchor and not isinstance(anchor,dict):
                raise LedgerError("External checkpoint must be an object")
            output(write_dashboard(args.db,args.destination,args.lang,anchor))
            return 0
        if args.command=="upgrade":
            output(Ledger.upgrade(args.db,args.backup))
            return 0
        event=None
        if args.command=="apply":
            raw=sys.stdin.read() if args.file=="-" else Path(args.file).read_text(encoding="utf-8")
            event=json.loads(raw,object_pairs_hook=unique_pairs)
        elif args.command in ("create","submit","review","approve","complete","cancel"):
            event={"id":args.event_id,"task":args.task,"actor":args.actor,"type":args.command}
            if args.command=="create":
                event.update(title=args.title,executor=args.executor,reviewer=args.reviewer,
                             owner=args.actor,rounds=args.rounds)
            elif args.command=="submit":
                event["digest"]=artifact_digest(args.file,LedgerError)
            elif args.command in ("review","approve","complete"):
                event["digest"]=args.digest
                event["version"]=args.version
                if args.command=="review":
                    event.update(decision=args.decision,note=args.note)
            elif args.command=="cancel":
                event["note"]=args.note
        ledger=Ledger(args.db,readonly=args.command in ("show","history","list","verify","pending","checkpoint"))
        if args.command=="apply" or event is not None:
            result=ledger.apply(event)
            if args.command!="apply":
                result={**result,"event":event}
        elif args.command in ("show", "history", "list", "pending"):
            anchor = None
            if args.anchor is not None:
                anchor = json.loads(Path(args.anchor).read_text(encoding="utf-8"),
                                    object_pairs_hook=unique_pairs)
                if not isinstance(anchor, dict):
                    raise LedgerError("External checkpoint must be an object")
            verified = args.verified or anchor is not None
            with ledger.verified_snapshot(anchor) if verified else nullcontext():
                if args.command == "show":
                    result = ledger.get(args.task)
                    if result is None:
                        raise LedgerError("Task does not exist")
                elif args.command == "history":
                    result = ledger.history(args.task)
                elif args.command == "list":
                    result = ledger.list()
                else:
                    result = ledger.pending(args.actor)
        elif args.command=="checkpoint":result=ledger.checkpoint()
        elif args.command=="verify":
            anchor=json.loads(Path(args.anchor).read_text(encoding="utf-8"),object_pairs_hook=unique_pairs) if args.anchor else None
            if args.anchor and not isinstance(anchor,dict):
                raise LedgerError("External checkpoint must be an object")
            result=ledger.verify(anchor)
        else:result=ledger.verify()
        if args.command == "pending" and args.brief:
            print(brief_pending(result))
        else:
            output(result)
        return 0
    except (LedgerError,ValueError,OSError,sqlite3.Error,RecursionError) as e:
        if args.json_errors:
            print(json.dumps({"ok":False,"error":str(e)},ensure_ascii=False),file=sys.stderr)
        else:
            print(f"Error: {e}",file=sys.stderr)
        return 2
    finally:
        if ledger is not None:ledger.close()

if __name__=="__main__":
    raise SystemExit(main())
