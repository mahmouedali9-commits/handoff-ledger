# Changelog

## 0.6.0 — Unreleased candidate

- Revalidate schema version and structure inside the checkpoint transaction so a stale connection cannot issue a checkpoint for an unsupported schema.

- Stream SHA-256 for `hash` and reject observed file changes. Use a stable
  copy because concurrent edits can escape detection.
- Add `--verified` and `--anchor PATH` to show, list, history and pending.
  An anchor requires exact verification. Fast reads remain unverified by default.
- Check stored JSON value types during replay and share one verified snapshot
  with dashboard queries. Actor labels still provide no authentication.

## 0.5.0 — 2026-12-31

- View tasks awaiting approval by owner in the read-only offline dashboard.
  The snapshot does not grant permissions or send notifications.
- The privacy warning explains that filters only change the view.
  The file still contains every task, so keep it private.
- Added a manual walkthrough, updated contributor guidance and included
  issue and pull request templates for repository contributors.

## 0.4.0 — 2026-12-30

- Filter dashboard tasks by who acts next, clear filters and see the matching count.
- Use `pending --brief` for one line per task. Default JSON output is unchanged.
- MIT licensing now uses SPDX metadata. Builds require setuptools>=77.0.1.
  For air-gapped builds, stage a compatible setuptools distribution offline first.
- Use the offline dashboard with trusted local data. It displays a read-only
  snapshot. Mobile checks used emulated viewports and did not cover Safari on a real iPhone.

## 0.3.0 — 2026-12-30

- Standalone English/Arabic mobile HTML dashboard from one verified SQLite snapshot.
- Status and participant filters, text search, role and review details, next action and event timeline.
- Optional exact checkpoint verification, non-overwriting private report creation, escaped dynamic data and restrictive CSP. No schema changes or network server.
- Bilingual offline quickstart and reproducible self-test. Source distributions include documentation and examples.

## 0.2.0 — 2026-12-30

- SQLite schema version 3 and explicit atomic upgrade from the unversioned 0.1.0 schema, requiring a verified non-overwriting backup. Legacy writes fail closed without auto-migrating.
- Bind review/approval/completion to the submission version, preventing stale A→B→A approvals.
- Hash chain for event metadata and an optional independently retained exact-snapshot checkpoint; no digital signatures.
- Non-writable compatibility views block accidental writes by v0.1 clients; verify history/state within the write transaction before applying every event.
- Read-only queries and physical integrity checking in addition to event replay.
- Verified, non-overwriting backups and restores (including a WAL source); refusal of SQLite sidecar filenames. Concurrent initialization of empty ledgers under the write lock.
- Explicit event-based CLI convenience commands, file-backed submit and a pending projection; existing command success JSON preserved.
- Optional JSON operational errors.
- Additional tests for migration, conflicts between processes, interrupted writes, corruption, backup and complete review workflows.
- No new runtime dependencies, no identity/authentication, no messaging integration, no network server, and no external checkpoint.

## 0.1.0

Initial provider-neutral offline ledger, event protocol, review and approval state machine, idempotency and replay verification.
