"""Create a fictional local ledger and two dashboard reports in a new directory."""
import argparse
from pathlib import Path
from handoff_ledger.ledger import Ledger, fingerprint
from handoff_ledger.dashboard import write_dashboard

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path,help="New demo directory (must not exist)")
    args=parser.parse_args()
    args.directory.mkdir(mode=0o700,exist_ok=False)
    db=args.directory/"fictional.db"
    ledger=Ledger(db)
    try:
        cases=[("DEMO-01","مراجعة نص إعلان تجريبي","assigned"),("DEMO-02","تصميم بطاقة تجريبية","in_review"),
               ("DEMO-03","تحديث وصف خدمة افتراضية","changes_requested"),("DEMO-04","مراجعة دليل استعمال","awaiting_approval"),
               ("DEMO-05","تجهيز قائمة اختبارات","approved"),("DEMO-06","تنسيق ملف توضيحي","completed"),
               ("DEMO-07","مسودة أُلغيت","cancelled")]
        for task,title,state in cases:
            def record(typ, actor, suffix, **data):
                ledger.apply(dict(id=task+"-"+suffix,task=task,type=typ,actor=actor,**data))
            executor="designer" if task=="DEMO-02" else "writer"
            record("create","coordinator","create",title=title,owner="coordinator",executor=executor,reviewer="checker",rounds=2)
            if state=="assigned":continue
            if state=="cancelled":
                record("cancel","coordinator","cancel",note="Fictional task cancelled");continue
            digest=fingerprint(("Fictional artifact for "+task).encode())
            record("submit",executor,"submit",digest=digest)
            record("review","checker","r1",digest=digest,version=1,decision="changes" if state=="changes_requested" else "pass",note="مراجعة تجريبية فقط")
            if state in ("in_review","changes_requested"):continue
            record("review","checker","r2",digest=digest,version=1,decision="pass",note="تمت مراجعة المثال")
            if state=="awaiting_approval":continue
            record("approve","coordinator","approve",digest=digest,version=1)
            if state=="completed":record("complete",executor,"complete",digest=digest,version=1)
        anchor=ledger.checkpoint()
    finally:ledger.close()
    for lang in ("ar","en"):
        print(write_dashboard(db,args.directory/f"dashboard-{lang}.html",lang,anchor))

if __name__=="__main__":main()
