"""Offline example for Handoff Ledger 0.3."""
import argparse
import json
import sys
from contextlib import closing
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    src = args.project.resolve() / "src"
    if not (src / "handoff_ledger/dashboard.py").is_file():
        parser.error("Select the project folder containing src")
    sys.path.insert(0, str(src))
    from handoff_ledger.ledger import Ledger, fingerprint
    from handoff_ledger.dashboard import write_dashboard

    out = args.output
    try:
        out.mkdir(mode=0o700)
    except FileExistsError:
        parser.error("Output already exists. Choose a new name.")
    db = out / "sample.sqlite3"
    digest = fingerprint(b"Fictional library opening times")
    with closing(Ledger(db)) as ledger:
        def record(n, actor, kind, **fields):
            event = dict(id=f"sample-{n}", task="LIB-01", actor=actor, type=kind)
            if n > 1:
                event["digest"] = digest
            if n > 2:
                event["version"] = 1
            return ledger.apply(event | fields)["task"]

        record(1, "lead", "create", title="Library hours / مواعيد المكتبة",
               executor="writer", reviewer="editor", owner="lead", rounds=3)
        record(2, "writer", "submit")
        for i, note in enumerate(["Hours checked", "Language checked", "Layout checked"]):
            record(3+i, "editor", "review", decision="pass", note=note)
        record(6, "lead", "approve")
        result = record(7, "writer", "complete")
        if result["passed"] != 3 or result["status"] != "completed":
            raise ValueError(result)
    with closing(Ledger(db, readonly=True)) as ledger:
        check = ledger.verify()
    if check != dict(ok=True, tasks=1, events=7):
        raise ValueError(check)
    for lang, direction in (("ar", "rtl"), ("en", "ltr")):
        page = out / f"{lang}.html"
        write_dashboard(db, page, lang)
        html = page.read_text(encoding="utf-8")
        if f'<html lang="{lang}" dir="{direction}">' not in html or "LIB-01" not in html:
            raise ValueError(page)
    with (out / "verify.json").open("x", encoding="utf-8") as stream:
        json.dump(check, stream)
    print(json.dumps(check))


if __name__ == "__main__":
    main()
