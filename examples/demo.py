"""A fictional workflow, using a temporary SQLite file."""
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from handoff_ledger.ledger import Ledger, fingerprint
with TemporaryDirectory() as d:
    l=Ledger(Path(d)/"demo.sqlite3")
    digest=fingerprint(b"# Example public README\n")
    e={"id":"demo-001","task":"DOC-01","actor":"lead","type":"create","title":"Review a fictional README","executor":"writer","reviewer":"checker","owner":"lead","rounds":3}
    print(l.apply(e))
    def apply(id,actor,type,**extra):
        print(l.apply(dict(id=id,task="DOC-01",actor=actor,type=type,digest=digest,**extra) | ({"version":1} if type in ("review","approve","complete") else {})))
    apply("demo-002","writer","submit")
    for n in range(3):apply(f"demo-00{n+3}","checker","review",decision="pass",note=f"Round {n+1} passed")
    apply("demo-006","lead","approve")
    apply("demo-007","writer","complete")
    print(json.dumps(l.verify()))
    l.close()
