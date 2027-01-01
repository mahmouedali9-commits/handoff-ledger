# Handoff Ledger

**Interactive tour** · [English](docs/handoff-en.html) · [العربية](docs/handoff-ar.html)

GitHub does not run the HTML inline. Choose Download raw file and open the saved file offline. Swipe or use the arrow keys.

**Version 0.6.0.**

Use a stable file for streaming SHA-256 with `hash`. A changing file has no
guaranteed snapshot. For ledger queries, [verified reads](#verified-reads)
are opt-in. Actor labels identify claimed roles only.

A small, offline Python tool for coordinators juggling multiple people or AI agents.
Keep one task ID, one executor and one reviewer, record review rounds on the exact
artifact digest and submission version, and require an explicit owner approval before completion.
No API keys, subscriptions, servers, or model-provider dependencies.

## v0.4 dashboard and manual walkthrough

**Waiting on** filters by the person responsible for the next action. Check the
matching count and use **Clear filters** to restore all tasks. The offline HTML
snapshot still contains every task. Keep the whole file private even when filtered.
Building from source requires setuptools>=77.0.1. Stage it locally for offline builds.

For the [automated example](examples/quickstart/) use the separate quickstart.
For this manual exercise use Bash, Python 3.10+ and the installed handoff-ledger
command on PATH. Run each block separately in the same shell. Stop on errors.
Use only the fictional file below. Each new run gets its own temporary directory.

```bash
work=$(mktemp -d) && cd "$work" || exit 1
printf '%s\n' 'Fictional library opens at 09:00.' > notice.txt
handoff-ledger --db demo.db create LIB-1 --actor lead --event-id c1 --title "Check opening time" --executor writer --reviewer checker --rounds 1
handoff-ledger --db demo.db submit LIB-1 --actor writer --event-id s1 --file notice.txt > submission.json
cat submission.json
digest=$(python -c 'import json; print(json.load(open("submission.json"))["task"]["digest"])')
version=$(python -c 'import json; print(json.load(open("submission.json"))["task"]["version"])')
cat notice.txt
python -c 'import hashlib; print(hashlib.sha256(open("notice.txt","rb").read()).hexdigest())'
```

The reviewer should read the notice, confirm 09:00 and compare the printed hash
with the submission digest. Only record a pass if both checks succeed.

```bash
handoff-ledger --db demo.db review LIB-1 --actor checker --event-id r1 --digest "$digest" --version "$version" --decision pass --note "Checked opening time and file hash"
handoff-ledger --db demo.db show LIB-1
```

Expect awaiting_approval and one passed round. If the version is stale, run
the show command above, check the current digest and version, and review the
current bytes again. Never substitute a newer version into an old decision.

Only the exercise owner should run the next command after explicitly deciding
to approve this exact submission. Otherwise stop here. Actor labels do not
authenticate people. This exercise grants no real-world authorization.

```bash
handoff-ledger --db demo.db approve LIB-1 --actor lead --event-id a1 --digest "$digest" --version "$version"
```

After approval succeeds, the executor can close the task and verify the ledger.

```bash
handoff-ledger --db demo.db complete LIB-1 --actor writer --event-id x1 --digest "$digest" --version "$version"
handoff-ledger --db demo.db verify
```

Expect completed, then ok=true, one task and five events.

## Why?

Chat-based collaboration can lose track of assignments, duplicate deliveries,
review outdated artifacts, or mistake a reviewer’s sign-off for final approval.
Handoff Ledger provides a portable record and deterministic state machine.
It is not an agent messaging service, identity provider, or permission system.

## Quick start

[Offline quickstart and self-test](examples/quickstart/)

Python 3.10+, standard library only. From this directory:

```sh
PYTHONPATH=src python examples/demo.py
PYTHONPATH=src python -m handoff_ledger --db demo.sqlite3 apply examples/demo.json
PYTHONPATH=src python -m handoff_ledger --db demo.sqlite3 show DOC-01
PYTHONPATH=src python -m handoff_ledger --db demo.sqlite3 verify
PYTHONPATH=src python -m unittest discover -s tests -v
```

Alternatively install locally using `python -m pip install .` and use
`handoff-ledger`. On Windows PowerShell, set `$env:PYTHONPATH='src'`
instead of using the inline shell environment syntax.

## Event protocol

Each event is a single JSON object, passed from a file or via stdin.
The required fields are `id` (globally unique delivery ID), `task` (stable task
ID), `actor` (local role label), and `type`. The rest depend on the type:

| Type | Additional fields | Allowed actor |
|---|---|---|
| create | title, executor, reviewer, owner, rounds (1–10) | owner |
| submit | digest | executor |
| review | digest, version, decision (pass/changes), note | reviewer |
| approve | digest, version | owner |
| complete | digest, version | executor |
| cancel | note | owner |

Use `handoff-ledger hash path/to/artifact` to obtain the SHA-256 digest.
Use stable regular files for `hash` and `submit`. Only `hash` accepts empty files.
Both stream the bytes and reject observed size, identity or timestamp changes.
These checks cannot provide a snapshot or detect every concurrent edit.
If the file changes, wait for writes to finish and retry on a stable copy.

For a revised submission, hash the revised artifact and use a new event ID.
A changes-requested review invalidates prior passes; review starts over on
the revised digest. Review, approval and completion must reference that exact digest **and submission version** (a positive integer from the task state). This rejects a delayed review even when a later submission has identical bytes to an earlier one. Historical v0.1 events remain replayable; new events require the version.
The three role labels must be distinct. Text notes are local records, not commands.

An identical retry with the same event ID returns `duplicate: true` and makes
no change, even after completion. Reusing that ID with different content fails.
Each accepted pass is a distinct human- or agent-recorded review, not proof
the review was actually performed. Use the same event ID for retries.

```
assigned -> in_review -> awaiting_approval -> approved -> completed
                   | 
                   +-> changes_requested -> in_review (new digest)
```

The owner may cancel any nonterminal task. `history TASK` provides the recorded
event sequence; `list` lists current snapshots; `verify` replays the accepted
events and checks stored digests and task snapshots. Failed transitions roll back.
Exit 2 indicates invalid input or a failed operation.

## Verified reads

`checkpoint` rechecks the schema version and structure in the transaction that computes the checkpoint. An incompatible change since opening the connection stops the command. A checkpoint covers that snapshot only. Keep it independently to detect later changes.

By default, `show`, `list`, `history` and `pending` use fast, **unverified**
reads. Add `--verified` after the command to check the schema, SQLite
quick_check, event replay, stored state and available chain in the same
read-only transaction as the query. For example:

```sh
python -m handoff_ledger --db demo.db show T1 --verified
python -m handoff_ledger --db demo.db pending --brief --anchor trusted.json
```

`--anchor PATH` implies verification and requires an independently retained
exact checkpoint. Schemas 0 and 1 support replay only without a chain or
anchor. Schemas 2 and 3 support both. Reads never initialize or upgrade a
ledger. Operational failures exit 2 with no results and diagnostics on stderr
(use global `--json-errors` for JSON). Dashboard verification remains mandatory.

In Python, open `Ledger(path, readonly=True)` and materialize results inside
`with ledger.verified_snapshot(anchor):` on that same ledger. Omit the
argument for unanchored replay. Close the ledger when finished. Each verified
read scans the full history and rebuilds task state without caching across
transactions. Verification does not authenticate actors.

## Security and privacy

This is a local prototype for trusted operators. Actor labels are **not authenticated**:
anyone who can write the database or submit events can claim to be an actor.
Do not expose its CLI/database to untrusted agents. For a service deployment,
authenticate every actor outside this tool, authorize access and use a separate
trusted approval channel. SHA-256 ties a review to the submitted bytes but does
not prove the artifact is safe or who approved it. Replay and the local hash chain detect inconsistent edits, not a malicious administrator who rewrites the whole database. Compare a checkpoint retained independently by a trusted owner to detect coherent rewriting or truncation of the anchored snapshot.
Back up your private SQLite database; never commit actual task logs, credentials,
client records, or confidential artifacts. The examples are fictional.
The tool records status only; it cannot publish, spend money or change accounts.

## Roadmap and contributions

Feedback and reproducible bug reports are welcome. Useful next steps are improving the offline
dashboard, a separately designed authentication boundary and adapters. We do not
claim any integration has been implemented yet. See CONTRIBUTING.md.

License: MIT.

## v0.2: Quick start without hand-written JSON

Run with `PYTHONPATH=src python -m handoff_ledger` or the installed
`handoff-ledger` executable. This example uses fictional data only.

```sh
handoff-ledger --db demo.db create DOC-01 --actor lead --event-id c1 --title "Review demo" --executor writer --reviewer checker --rounds 3
handoff-ledger --db demo.db submit DOC-01 --actor writer --event-id s1 --file README.md
handoff-ledger --db demo.db pending --as checker
```

The submission prints the event as well as the resulting task. Copy its exact
`digest` into `DIGEST` below; the first submission has version 1, the reviewer must actually inspect the artifact
bytes in their possession before recording each distinct review.

```sh
handoff-ledger --db demo.db review DOC-01 --actor checker --event-id r1 --digest DIGEST --version 1 --decision pass --note "Review 1"
handoff-ledger --db demo.db review DOC-01 --actor checker --event-id r2 --digest DIGEST --version 1 --decision pass --note "Review 2"
handoff-ledger --db demo.db review DOC-01 --actor checker --event-id r3 --digest DIGEST --version 1 --decision pass --note "Review 3"
handoff-ledger --db demo.db pending --as lead
handoff-ledger --db demo.db approve DOC-01 --actor lead --event-id a1 --digest DIGEST --version 1
handoff-ledger --db demo.db complete DOC-01 --actor writer --event-id x1 --digest DIGEST --version 1
handoff-ledger --db demo.db verify
```

A retry uses the same explicit event ID and content, not a new ID. New review
rounds need new IDs. No command generates approvals or infers an actor from
messages. `submit` rejects missing, empty or observably changing files, but
cannot guarantee that another local process does not change the artifact
after hashing; verify the actual reviewed bytes independently. Record a new
submission with a new digest after changes are requested.

Use `pending --brief` or `pending --as checker --brief` for one line per task showing its ID, next action and responsible actor.

`pending` returns a JSON array and projects the next actor/action from
existing task states. `--as` matches a specific actor label, not a permission
check. `list`, `show`, `history`, `verify`, and `pending` open existing
ledgers read-only. Unlike 0.1 they do not create a missing database or
automatically migrate it. These read-only projections do **not** verify the full history; use `verify` (and a trusted exact checkpoint when applicable) on a stable copy before relying on sensitive results. Direct SQLite file bytes outside logical records are not authenticated. New review, approval and completion events require `version` even through `apply` (an intentional protocol change; exact retries of recorded legacy events still work). Existing success output of `apply`, `show`,
`list`, `history`, and `verify` is unchanged. Use `--json-errors` before the
command for operational errors as JSON on stderr; argparse usage errors
retain their regular format.

## Backup and restore

```sh
handoff-ledger --db demo.db backup demo-backup.db
handoff-ledger --db restored.db restore demo-backup.db
handoff-ledger --db restored.db verify
```

Backup and restore produce a consistent SQLite snapshot via the SQLite backup
API and verify physical integrity and event replay before exposing the output.
They never replace an existing destination and refuse names ending in SQLite's reserved `-journal`, `-wal` or `-shm` suffixes, even when the sidecar does not yet exist. They require an existing parent
directory and a filesystem that supports same-directory hard links; if that
operation fails, the original stays untouched. Backups are unencrypted and
contain the full task data; protect them as sensitive files. A process crash
may leave a private temporary snapshot in that directory; inspect and remove
it only after making sure no copy is running.

The new schema prevents the original 0.1 writer from accidentally changing a
0.2 ledger, even though 0.1 does not check schema version. Before every write,
the current client checks the event history and materialized task state within
the same transaction. The restored source and historical events remain
unchanged. Neither safeguard authenticates a malicious database administrator.

Writes against an existing legacy database are refused until the operator explicitly
runs `handoff-ledger --db old.db upgrade --backup old-before-upgrade.db` (ideally
on a restored copy). The program requires a new destination for the verified
pre-upgrade backup before atomically migrating the original. Normal reads and writes never migrate an existing populated legacy database automatically. An empty schema (including a pre-existing empty file) may be initialized safely, under the SQLite write lock.

See [schema and migration](docs/storage.md) before upgrading a real database.


## Independent snapshot checkpoint (optional)

```sh
handoff-ledger --db demo.db checkpoint > checkpoint.json
handoff-ledger --db demo.db verify --anchor checkpoint.json
```

The local chain covers sequence, event ID, task ID, payload, event digest, and
recording time. The checkpoint contains its format, event count, last chain
digest, and the legacy boundary. Retain that JSON **outside the ledger and
outside any agent's write access** in a trusted owner-controlled location.
The tool does not provide that location, authentication, signatures, or
automatic trust. The comparison is for an exact snapshot: legitimate new
events also change the checkpoint, and the owner must independently verify
and retain a new trusted checkpoint when appropriate. The chain cannot
authenticate history that predated migration, and an attacker who can
rewrite both a ledger and its stored checkpoint can evade detection.

## v0.3: Offline mobile dashboard

Generate a standalone, private HTML report for a verified snapshot:

```sh
handoff-ledger --db demo.db dashboard dashboard.html
handoff-ledger --db demo.db dashboard dashboard-ar.html --lang ar
handoff-ledger --db demo.db dashboard dashboard-anchored.html --anchor checkpoint.json
```

Open the HTML in a modern browser. Search task titles, IDs and notes;
filter by status or participant; inspect the next action, review passes,
submission version, artifact digest, and event timeline. Arabic reports
use a right-to-left layout. All data is obtained from one read-only SQLite
transaction after integrity checking and replay. An optional independent
exact-snapshot checkpoint must match. Invalid ledgers and checkpoints
produce no report. No changes are made to core event-writing logic or
schema, and existing output files are never overwritten.

The report is a **point-in-time, read-only export**, not a live dashboard,
messaging service, database editor, phone app or authenticated approval
channel. Regenerate it to see updates. No network access or runtime
dependencies are required. It includes task titles, actors, notes,
digests and history; save and transfer only to trusted recipients.
No external fonts, analytics, images or scripts are loaded. The report
escapes dynamic content and applies a restrictive Content Security Policy.
Use a browser supporting JavaScript for interactive filtering; the task
cards and timelines are still readable without JavaScript. Reports are
not encrypted. For a live multi-device service, authentication and a
separate authorization design are required.

For a fictional example, run:

```sh
PYTHONPATH=src python examples/dashboard_demo.py /path/to/new-demo-directory
```
