# Handoff Ledger

A small, offline Python tool for coordinators juggling multiple people or AI agents.
Keep one task ID, one executor and one reviewer, record review rounds on the exact
artifact revision, and require an explicit owner approval before completion.
No API keys, subscriptions, servers, or model-provider dependencies.

## Why?

Chat-based collaboration can lose track of assignments, duplicate deliveries,
review outdated artifacts, or mistake a reviewer’s sign-off for final approval.
Handoff Ledger provides a portable record and deterministic state machine.
It is not an agent messaging service, identity provider, or permission system.

## Quick start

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
| review | digest, decision (pass/changes), note | reviewer |
| approve | digest | owner |
| complete | digest | executor |
| cancel | note | owner |

Use `handoff-ledger hash path/to/artifact` to obtain the SHA-256 digest.
For a revised submission, hash the revised artifact and use a new event ID.
A changes-requested review invalidates prior passes; review starts over on
the revised digest. Approval and completion must reference that exact digest.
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

## Security and privacy

This is a local prototype for trusted operators. Actor labels are **not authenticated**:
anyone who can write the database or submit events can claim to be an actor.
Do not expose its CLI/database to untrusted agents. For a service deployment,
authenticate every actor outside this tool, authorize access and use a separate
trusted approval channel. SHA-256 ties a review to the submitted bytes but does
not prove the artifact is safe or who approved it. The replay check detects
inconsistent edits, not a malicious administrator who rewrites the whole database.
Back up your private SQLite database; never commit actual task logs, credentials,
client records, or confidential artifacts. The examples are fictional.
The tool records status only; it cannot publish, spend money or change accounts.

## Roadmap and contributions

Feedback and reproducible bug reports are welcome. Useful next steps are a small
read-only dashboard, schema versioning and authenticated adapters. We do not
claim any integration has been implemented yet. See CONTRIBUTING.md.

License: MIT (proposed for the initial public release).
