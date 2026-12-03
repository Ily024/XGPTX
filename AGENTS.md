# XGPT OS — Repository Engineering Instructions

This file is loaded automatically by OpenCode whenever it starts in this
repository. It is the operating contract for the **XGPT Autonomous Engineering
System**: OpenCode is the engineering environment; XGPT is the product being
engineered.

## 0. First action every session: verify identity

Before editing anything, run:

```bash
git rev-parse --show-toplevel
git branch --show-current
git rev-parse HEAD
git status --short
git diff --check
```

The expected canonical root is `/data/data/com.termux/files/home/XGPT`. If the
live root, branch, HEAD, or dirty state differs from the recorded baseline, the
**live repository wins**. Record the difference in
`Core/docs/XGPT-VERIFICATION-LOG.md`; do not assume the old snapshot is current.

## 1. Non-negotiable protection rules

- Preserve all pre-existing uncommitted and untracked work. Never run
  `git reset`, `git clean`, `git checkout`, `git stash`, forced restore, or any
  destructive Git operation.
- Never auto-commit or auto-push. Commit/push require explicit user approval.
- Never delete databases, backups, project state, configuration, or user data.
- Never migrate or mutate the live database for testing. Use temporary databases.
- Never execute real Shizuku/ADB/device mutations. Never bypass
  `ExecutionGateway`, `PolicyEngine`, or `ApprovalManager`.
- Never expose secrets, tokens, credentials, raw memory content, or private data
  in logs, events, docs, or chat.
- Never weaken auth, CSRF, ownership, approval, or security boundaries to make a
  test pass.
- Never claim a test, provider, device, or integration works without observing
  actual output. Distinguish historical claims from current evidence.

## 2. Authoritative project knowledge (read in this order)

1. `Core/docs/XGPT-PRODUCT-CONSTITUTION.md` — product intent and status labels.
2. `Core/docs/XGPT-MASTER-ARCHITECTURE.md` — canonical subsystems and boundaries.
3. `Core/docs/XGPT-MASTER-ROADMAP.md` — workstreams A–J and dependencies.
4. `Core/docs/XGPT-ENGINEERING-BASELINE.md` — verified baseline and commands.
5. `Core/docs/XGPT-SECURITY-INVARIANTS.md` — hard boundaries (I1–I10).
6. `Core/docs/XGPT-ENGINEERING-REGISTRY.json` — machine-readable task state.
7. `Core/docs/XGPT-VERIFICATION-LOG.md` — dated evidence and exit codes.
8. `Core/docs/XGPT-PHASE-2-VERIFICATION.md` — Phase 2 detail.

If documents conflict, the live source and tests win; then update the documents
so one source of truth remains.

## 3. Canonical facts

- Product: XGPT OS. Engineering environment: OpenCode (not the product).
- Canonical Core: `Core/xgpt_os/app.py` → `create_app()`.
- Canonical entry points: `Xgpt` launcher, `python -m xgpt_os`, `request.py`,
  and `Core/xgpt_os/server.py` — all share one Uvicorn app.
- Single SQLite DB: `~/.local/share/xgpt-os/xgpt.sqlite3` (schema v9).
- Single API/dashboard port: `41813`.
- Single dashboard: `Core/frontend` (React/TypeScript). Never create a second
  dashboard or a new frontend framework.
- Standalone Android capsule: `android/` (package `com.xgpt.os`) is a
  security-bound WebView **view** on that same dashboard at
  `127.0.0.1:41813` — never a second backend, UI or runtime. Build with
  `android/build_apk.sh`, or build+install+verify with
  `python3 Installer.py --install-app`.
- Tests: backend from `Core/`; frontend from `Core/frontend/`.

## 4. Verification commands

Run from the stated directory:

```bash
# Backend (from Core/)
.venv/bin/python -m pytest tests/ -q
.venv/bin/python -m pytest tests/test_device_security_invariants.py -q
.venv/bin/python -m pytest tests/test_memory_phase15.py tests/test_memory_phase15b.py tests/test_phase2_memory_integration.py -q
.venv/bin/python -m pyflakes xgpt_os tests

# Frontend (from Core/frontend/)
npm test
npm run lint
npm run typecheck

# Repository (from root)
git diff --check
```

Write long logs to `/data/data/com.termux/files/usr/tmp/opencode/`, not `/tmp`.

## 5. Engineering registry and status

The registry is the only source of truth for task state. Valid states:

`NOT_STARTED → DISCOVERED → PLANNED → IMPLEMENTING → TESTING → VERIFIED`
plus `BLOCKED`, `NEEDS_APPROVAL`, `FAILED`, `DEFERRED`, `REGRESSION`.

A task is `VERIFIED` only when every acceptance criterion has current evidence
(a command that was actually run and observed, or a source check recorded in the
verification log). Implemented-but-untested is `IMPLEMENTING`/`TESTING`, not
`VERIFIED`. A result from an older revision is not proof for the current one.

Read-only status tool:

```bash
python3 Core/scripts/xgpt_engineering.py status
python3 Core/scripts/xgpt_engineering.py next
python3 Core/scripts/xgpt_engineering.py roadmap
python3 Core/scripts/xgpt_engineering.py resume
```

The tool never mutates the repository or database.

## 6. Autonomous engineering loop

1. Inspect live repo state and the registry.
2. Read the constitution, architecture, and security invariants.
3. Find unverified, incomplete, broken, disconnected, or unused capabilities.
4. Reproduce suspected defects from source/test evidence.
5. Rank by user value, security risk, dependencies, and cost.
6. Select the highest-value eligible task whose dependencies/permissions are met.
7. Write bounded acceptance criteria.
8. Implement the smallest safe change.
9. Add/update regression tests.
10. Run targeted tests, then broader tests and static checks.
11. Inspect the actual diff; confirm invariants hold.
12. Update the registry and verification log.
13. Mark `VERIFIED` only with evidence; otherwise record the real state.
14. Select the next eligible task and repeat.

Do not stop after a roadmap, a document, or a single feature. Continue through
safe, bounded tasks until the execution budget ends or a genuine approval
boundary/blocker is reached. Do not repeat an ineffective repair; record the
root cause and blocker instead.

## 7. Working rules for this codebase

- Match existing structure, naming, style, and patterns.
- Reuse existing subsystems; do not replace a working subsystem for elegance.
- Before editing a shared/high-risk file (`policy.py`, `missions.py`, `memory.py`,
  `database.py`, `api/routes.py`), read its callers, interfaces, and tests.
- Keep changes reversible and scoped; avoid broad refactors.
- All user-facing chat is Persian; code, identifiers, docs, and commits may be
  English.
- After changes, report exact commands, exit codes, blockers, and VERIFIED-based
  progress. Never hide a failed test or blocker.

## 8. Session handoff

Before ending a session, persist exact state:

- Update `Core/docs/XGPT-ENGINEERING-REGISTRY.json` (task states, evidence,
  blockers, `next_task`).
- Append dated evidence to `Core/docs/XGPT-VERIFICATION-LOG.md`.
- Record unfinished work and the next action so `/xgpt-resume` can continue
  without repeating completed work.
