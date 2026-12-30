import argparse
import json
import sqlite3
import sys
from pathlib import Path
from .ledger import Ledger, LedgerError, fingerprint

def main(argv=None):
    p=argparse.ArgumentParser(description="Local task handoff ledger")
    p.add_argument("--db",default="handoffs.sqlite3",help="Local SQLite file")
    sub=p.add_subparsers(dest="command",required=True)
    a=sub.add_parser("apply",help="Apply one JSON event from a file or stdin")
    a.add_argument("file",help="Use - for stdin")
    for command in ("show","history"):
        sub.add_parser(command).add_argument("task")
    sub.add_parser("list")
    sub.add_parser("verify")
    sub.add_parser("hash").add_argument("file")
    args=p.parse_args(argv)
    ledger=None
    try:
        if args.command=="hash":
            print(fingerprint(Path(args.file).read_bytes()))
            return 0
        ledger=Ledger(args.db)
        if args.command=="apply":
            raw=sys.stdin.read() if args.file=="-" else Path(args.file).read_text(encoding="utf-8")
            def unique_pairs(pairs):
                obj={}
                for k,v in pairs:
                    if k in obj:raise LedgerError(f"Duplicate JSON key: {k}")
                    obj[k]=v
                return obj
            result=ledger.apply(json.loads(raw,object_pairs_hook=unique_pairs))
        elif args.command=="show":
            result=ledger.get(args.task)
            if result is None: raise LedgerError("Task does not exist")
        elif args.command=="history":result=ledger.history(args.task)
        elif args.command=="list":result=ledger.list()
        else:result=ledger.verify()
        print(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True))
        return 0
    except (LedgerError,ValueError,OSError,sqlite3.Error) as e:
        print(f"Error: {e}",file=sys.stderr)
        return 2
    finally:
        if ledger is not None:ledger.close()

if __name__=="__main__":
    raise SystemExit(main())
