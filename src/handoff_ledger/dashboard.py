"""Offline HTML report from one verified, read-only ledger snapshot."""
import base64
from collections import Counter
from datetime import datetime, timezone
import hashlib
from html import escape
import os
from pathlib import Path
import tempfile

from .ledger import Ledger, LedgerError, canonical
from .storage import check_schema, check_supported, verify_physical, reject_sidecar_path


LABELS = {
    "en": {
        "title": "Handoff dashboard", "snapshot": "Verified local snapshot",
        "warning": "Read-only export, not live. Actor labels are not authenticated. Keep this full file private. Filters only change the view. Share only with people authorized to see all tasks.",
        "anchor": "External checkpoint matched", "noanchor": "No independent checkpoint supplied",
        "tasks": "Tasks", "events": "Events", "open": "Open", "total": "Total",
        "assigned": "Assigned", "in_review": "In review", "changes_requested": "Changes requested",
        "awaiting_approval": "Awaiting approval", "approved": "Approved · pending completion", "completed": "Completed", "cancelled": "Cancelled",
        "waiting": "Waiting on", "reset": "Clear filters",
        "queue": "Awaiting owner approval", "owners": "All owners", "any": "All tasks",
        "more": "More filters",
        "search": "Search tasks and notes", "status": "Status", "actor": "Participant",
        "all": "All", "shown": "Visible tasks", "empty": "No tasks match your filters.",
        "executor": "Executor", "reviewer": "Reviewer", "owner": "Owner",
        "review_rounds": "Review passes / all rounds", "version": "Submission version", "digest": "Artifact digest",
        "next": "Next action", "history": "Event timeline", "create": "Create", "submit": "Submit",
        "review": "Review", "approve": "Approve", "complete": "Complete", "cancel": "Cancel",
        "pass": "Pass", "changes": "Request changes", "note": "Note", "none": "None",
        "generated": "Generated (UTC)", "schema": "Schema", "checkpoint": "Verification cannot prove identity or prevent an administrator from rewriting both the ledger and checkpoint.",
    },
    "ar": {
        "title": "لوحة متابعة التكليفات", "snapshot": "لقطة محلية متحقق منها",
        "warning": "عرض للقراءة فقط، وليس تحديثًا مباشرًا. أسماء الأدوار غير موثّقة الهوية. الملف الكامل خاص. التصفية للعرض فقط. لا تشاركه إلا مع المصرح لهم برؤية جميع المهام.",
        "anchor": "تطابق المرجع الخارجي", "noanchor": "لم يُقدَّم مرجع خارجي مستقل",
        "tasks": "التكليفات", "events": "الأحداث", "open": "مفتوح", "total": "الإجمالي",
        "assigned": "مُكلّف", "in_review": "قيد المراجعة", "changes_requested": "مطلوب تعديل",
        "awaiting_approval": "بانتظار الاعتماد", "approved": "معتمد بانتظار الإكمال", "completed": "مكتمل", "cancelled": "ملغى",
        "waiting": "المنتظر منه الإجراء", "reset": "مسح الفلاتر",
        "queue": "بانتظار اعتماد المالك", "owners": "كل المالكين", "any": "كل المهام",
        "more": "فلاتر إضافية",
        "search": "ابحث في التكليفات والملاحظات", "status": "الحالة", "actor": "المشارك",
        "all": "الكل", "shown": "التكليفات الظاهرة", "empty": "لا توجد تكليفات مطابقة للفلاتر.",
        "executor": "المنفذ", "reviewer": "المراجع", "owner": "المعتمد",
        "review_rounds": "الجولات الناجحة / إجمالي الجولات", "version": "رقم التسليم", "digest": "بصمة الملف",
        "next": "الخطوة التالية", "history": "سجل الأحداث", "create": "إنشاء", "submit": "تسليم",
        "review": "مراجعة", "approve": "اعتماد", "complete": "إكمال", "cancel": "إلغاء",
        "pass": "ناجح", "changes": "مطلوب تعديل", "note": "ملاحظة", "none": "لا يوجد",
        "generated": "وقت إنشاء التقرير (UTC)", "schema": "إصدار البنية",
        "checkpoint": "التحقق لا يثبت الهوية، ولا يمنع مديرًا قادرًا على إعادة كتابة السجل والمرجع الخارجي معًا.",
    },
}
STATUSES = ("assigned", "in_review", "changes_requested", "awaiting_approval", "approved", "completed", "cancelled")
ROLES = ("executor", "reviewer", "owner")

CSS = """
:root{font:16px system-ui,sans-serif;color:#17334a;background:#f4f6f8;color-scheme:light}
*{box-sizing:border-box}body{margin:0}main{max-width:1050px;margin:auto;padding:1rem}
header{background:#132b40;color:white;border-radius:14px;padding:1.3rem}h1,h2,h3,p{margin:.3rem 0 .7rem}
h1{font-size:clamp(1.5rem,4vw,2.1rem)}.muted{color:#526679;font-size:.92rem}
header .muted{color:#d3dfe8}.warn{padding:.85rem;background:#fff4d6;border:1px solid #c39843;border-radius:10px;margin:1rem 0}
.metrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:.65rem;margin:1rem 0}
.metric,article,.filter{background:white;border:1px solid #dbe3ea;border-radius:12px;padding:.85rem;min-width:0}
.metric strong{display:block;font-size:1.6rem;color:#132b40}
.advanced{grid-column:1/-1;min-width:0}.advanced>div{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:.75rem}
.advanced summary{min-height:44px}
.filter{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:.75rem;margin-bottom:.8rem}
label{display:flex;flex-direction:column;gap:.35rem;font-weight:650}
button{align-self:end;cursor:pointer;background:#17334a;color:white;border:0;border-radius:8px;font:inherit;min-height:44px}
label{min-width:0}dl>div:nth-child(4) bdi,dl>div:nth-child(5) bdi,.metric strong{direction:ltr;unicode-bidi:isolate}
input,select{font:inherit;min-height:44px;width:100%;border:1px solid #8ba3b3;border-radius:8px;padding:.45rem;background:white;color:#132b40}
:focus-visible{outline:3px solid #b47711;outline-offset:2px}.cards{display:grid;gap:.75rem}
article{border-inline-start:4px solid #2a638a;overflow-wrap:anywhere}article[hidden],[hidden]{display:none!important}
article h2{font-size:1.18rem}article[data-status="completed"]{border-inline-start-color:#237a42}article[data-status="cancelled"]{border-inline-start-color:#777}
article[data-status="awaiting_approval"],article[data-status="changes_requested"]{border-inline-start-color:#ad650b}
.timestamp{display:inline-block;direction:ltr;unicode-bidi:isolate;white-space:nowrap;max-width:100%;font-variant-numeric:tabular-nums}
.badge{display:inline-block;background:#e2edf5;border-radius:999px;padding:.2rem .65rem;font-weight:650}
dl{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:.65rem;margin:.6rem 0}
dt{font-weight:650;font-size:.85rem;color:#526679}dd{margin:0;overflow-wrap:anywhere}
.next{padding:.65rem;border-radius:8px;background:#edf4fa}details{margin-top:.6rem}summary{padding:.55rem;cursor:pointer;font-weight:650}
ol{padding-inline-start:1.4rem;margin:.3rem 0}li{margin:.45rem 0;overflow-wrap:anywhere}code{overflow-wrap:anywhere;white-space:pre-wrap}bdi{overflow-wrap:anywhere}
footer{margin:1rem 0}.footer{line-height:1.5}
@media(max-width:420px){main{padding:.6rem}.filter{grid-template-columns:1fr}header{padding:1rem}dl{grid-template-columns:1fr 1fr}}
"""
SCRIPT = """
'use strict';
const query=document.getElementById('query'), status=document.getElementById('status'),
 actor=document.getElementById('actor'), count=document.getElementById('count'), empty=document.getElementById('empty');
const waiting=document.getElementById('waiting');
const queue=document.getElementById('queue');
const cards=Array.from(document.querySelectorAll('article[data-status]'));
function applyFilters(){
 const q=query.value.trim().toLocaleLowerCase();let n=0;
 for(const card of cards){
  const matches=(!q||card.textContent.toLocaleLowerCase().includes(q))&&
   (!queue.value || (card.dataset.status==='awaiting_approval' &&
     (queue.value==='*' || queue.value===card.dataset.owner)))&&
   (!waiting.value||waiting.value===card.dataset.waiting)&&
   (!status.value||status.value===card.dataset.status)&&
   (!actor.value||[card.dataset.executor,card.dataset.reviewer,card.dataset.owner].includes(actor.value));
  card.hidden=!matches;if(matches)n++;
 }
 count.textContent=String(n);empty.hidden=n!==0;
}
const controls=[query,status,actor,waiting,queue];
// Switching queues clears secondary filters but keeps the search text.
queue.addEventListener('input',()=>{
 for(const control of [status,actor,waiting]) control.value='';
});
status.addEventListener('input',()=>{
 if(status.value && status.value!=='awaiting_approval') queue.value='';
});
document.getElementById('reset').addEventListener('click',()=>{
 for(const control of controls) control.value='';
 applyFilters();
 query.focus();
});
for(const control of controls)control.addEventListener('input',applyFilters);
applyFilters();
"""

def _hash_source(source):
    return "'sha256-" + base64.b64encode(hashlib.sha256(source.encode("utf-8")).digest()).decode("ascii") + "'"


def snapshot(path, anchor=None):
    """Verify and collect tasks and all events in the *same* read transaction."""
    ledger = Ledger(path, readonly=True)
    try:
        ledger.db.execute("BEGIN")
        try:
            schema = check_supported(ledger.db, LedgerError)
            check_schema(ledger.db, LedgerError)
            verify_physical(ledger.db, LedgerError)
            if anchor is None:
                result = ledger._replay()
            else:
                result, checkpoint = ledger._replay(with_checkpoint=True)
                if not isinstance(anchor, dict) or canonical(anchor) != canonical(checkpoint):
                    raise LedgerError("External checkpoint does not match this exact snapshot")
            tasks = ledger.list()
            pending = {t["task"]:t for t in ledger.pending()}
            histories = {t["task"]:ledger.history(t["task"]) for t in tasks}
            # Never render partially verified, mixed-snapshot data.
            if len(tasks) != result["tasks"] or sum(map(len,histories.values())) != result["events"]:
                raise LedgerError("Dashboard data does not match verified snapshot")
            ledger.db.execute("COMMIT")
            return {"result":result, "schema":schema, "tasks":tasks, "pending":pending,
                    "histories":histories, "anchored":anchor is not None}
        except BaseException:
            if ledger.db.in_transaction:
                ledger.db.execute("ROLLBACK")
            raise
    finally:
        ledger.close()


def render_report(data, language="en"):
    """Escape every dynamic string. No network, external resources or user scripts."""
    if language not in LABELS:
        raise LedgerError("Dashboard language must be en or ar")
    L = LABELS[language]
    H = lambda v: escape(str(v), quote=True)
    tasks = data["tasks"]
    status_counts = Counter(t["status"] for t in tasks)
    participants = sorted({t[role] for t in tasks for role in ROLES})
    options = lambda items: "".join(f'<option value="{H(k)}">{H(v)}</option>' for k,v in items)
    statuses = options((s,L[s]) for s in STATUSES)
    actors = options((a,a) for a in participants)
    owners = sorted({t["owner"] for t in tasks if t["status"] == "awaiting_approval"})
    owner_options = options((owner,owner) for owner in owners)
    next_actors = sorted({item["waiting_for"] for item in data["pending"].values()})
    waiting_options = options((a,a) for a in next_actors)
    metrics = [
        (L["approved"],status_counts["approved"]),
        (L["total"],len(tasks)),(L["open"],len(data["pending"])),
        (L["awaiting_approval"],status_counts["awaiting_approval"]),
        (L["completed"],status_counts["completed"]),(L["events"],data["result"]["events"]),
    ]
    stats = "".join(f'<div class="metric"><strong>{H(v)}</strong>{H(k)}</div>' for k,v in metrics)
    cards = []
    for t in tasks:
        key = t["task"]
        timeline = []
        for row in data["histories"][key]:
            event = row["event"]
            fields = [f'<bdi>{H(row["recorded_at"])}</bdi>',f'<bdi>{H(event["actor"])}</bdi>']
            if "version" in event:
                fields.append(f'{H(L["version"])} {H(event["version"])}')
            if "decision" in event:
                fields.append(H(L[event["decision"]]))
            if "digest" in event:
                fields.append(f'<code dir="ltr">{H(event["digest"])}</code>')
            if "note" in event:
                fields.append(f'{H(L["note"])}: <bdi>{H(event["note"])}</bdi>')
            timeline.append(f'<li><strong>#{H(row["seq"])} · {H(L[event["type"]])}</strong><br>'+' · '.join(fields)+'</li>')
        rows = [(L[role],t[role]) for role in ROLES]
        rows += [(L["review_rounds"],f'{t["passed"]}/{t["rounds"]}'),(L["version"],t["version"] if t["version"] else L["none"])]
        detail = "".join(f'<div><dt>{H(k)}</dt><dd><bdi>{H(v)}</bdi></dd></div>' for k,v in rows)
        action = data["pending"].get(key)
        waiting_for = action["waiting_for"] if action else ""
        next_text = f'{H(L[action["next_action"]])} · <bdi>{H(action["waiting_for"])}</bdi>' if action else H(L["none"])
        digest = f'<code dir="ltr">{H(t["digest"])}</code>' if t["digest"] else H(L["none"])
        cards.append(
            f'<article data-status="{H(t["status"])}" data-waiting="{H(waiting_for)}" data-executor="{H(t["executor"])}" data-reviewer="{H(t["reviewer"])}" data-owner="{H(t["owner"])}">'
            f'<h2><bdi>{H(t["title"])}</bdi></h2><p class="muted"><bdi>{H(key)}</bdi> · <span class="badge">{H(L[t["status"]])}</span></p>'
            f'<dl>{detail}</dl><p class="next"><strong>{H(L["next"])}:</strong> {next_text}</p>'
            f'<p class="muted">{H(L["digest"])}: {digest}</p>'
            f'<details><summary>{H(L["history"])} ({len(timeline)})</summary><ol>{"".join(timeline)}</ol></details></article>'
        )
    direction = "rtl" if language == "ar" else "ltr"
    csp = ("default-src 'none'; script-src "+_hash_source(SCRIPT)+"; style-src "+_hash_source(CSS)
           +"; base-uri 'none'; form-action 'none'; connect-src 'none'; object-src 'none'")
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    verified = L["anchor"] if data["anchored"] else L["noanchor"]
    return f"""<!doctype html>
<html lang="{language}" dir="{direction}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="{H(csp)}"><title>{H(L["title"])}</title>
<style>{CSS}</style></head><body><main>
<header><h1>{H(L["title"])}</h1><p>{H(L["snapshot"])} · {H(verified)}</p>
<p class="muted">{H(L["generated"])}: <bdi class="timestamp" dir="ltr">{H(timestamp)}</bdi> · {H(L["schema"])} {H(data["schema"])}</p></header>
<p class="warn">{H(L["warning"])}</p><section class="metrics" aria-label="{H(L["tasks"])}">{stats}</section>
<section class="filter" aria-label="{H(L["search"])}">
<label>{H(L["search"])}<input id="query" type="search" autocomplete="off"></label>
<label>{H(L["queue"])}<select id="queue">
<option value="">{H(L["any"])}</option><option value="*">{H(L["owners"])}</option>{owner_options}
</select></label>
<button type="button" id="reset">{H(L["reset"])}</button>
<details class="advanced"><summary>{H(L["more"])}</summary><div>
<label>{H(L["status"])}<select id="status"><option value="">{H(L["all"])}</option>{statuses}</select></label>
<label>{H(L["actor"])}<select id="actor"><option value="">{H(L["all"])}</option>{actors}</select></label>
<label>{H(L["waiting"])}<select id="waiting"><option value="">{H(L["all"])}</option>{waiting_options}</select></label>
</div></details></section>
<p aria-live="polite">{H(L["shown"])}: <bdi dir="ltr"><strong id="count">{len(tasks)}</strong> / {len(tasks)}</bdi></p>
<p id="empty" {"hidden" if tasks else ""}>{H(L["empty"])}</p>
<section class="cards">{"".join(cards)}</section><footer class="muted footer">{H(L["checkpoint"])}</footer>
</main><script>{SCRIPT}</script></body></html>
"""


def write_dashboard(source, destination, language="en", anchor=None):
    """Create new private report atomically; never overwrite an existing path."""
    dest = Path(destination)
    reject_sidecar_path(dest, LedgerError)
    if dest.suffix.lower() != ".html":
        raise LedgerError("Dashboard destination must end in .html")
    if dest.exists() or dest.is_symlink():
        raise LedgerError("Dashboard destination already exists")
    parent = dest.parent.resolve(strict=True)
    if not parent.is_dir():
        raise LedgerError("Dashboard requires an existing destination directory")
    if not Path(source).is_file():
        raise LedgerError("Dashboard requires an existing ledger")
    if dest.resolve() == Path(source).resolve():
        raise LedgerError("Dashboard cannot replace the ledger")
    data = snapshot(source, anchor)
    report = render_report(data, language)
    fd, temp = tempfile.mkstemp(prefix=".handoff-report-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(report)
            stream.flush()
            os.fsync(stream.fileno())
        # Exclusive publication of completed contents; failure leaves original untouched.
        try:
            os.link(temp, parent / dest.name)
        except FileExistsError as exc:
            raise LedgerError("Dashboard destination already exists") from exc
    finally:
        Path(temp).unlink(missing_ok=True)
    return {**data["result"], "destination":str(dest), "language":language,
            "anchored":data["anchored"], "read_only":True}
