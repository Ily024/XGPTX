# XGPT OS — Engineering Baseline

Baseline reconciled on 2026-11-26 against the live worktree. Historical claims
are kept only where current source/tests still support them.

## Repository protection (observed)

- Canonical root: `/data/data/com.termux/files/home/XGPT`.
- Branch: `arena/2c1e7357-xgpt`.
- HEAD: `fab7cbb3956e9b49610a09a2967fec1905adf1ec` (refreshed 2026-12-01;
  the previously recorded `dd6fa7e7…` is an ancestor of this revision).
- Pre-existing uncommitted/untracked work preserved; no destructive Git
  operation was run.
- `git diff --check`: clean (exit 0).
- Live DB not migrated or modified for testing; only temporary test databases
  were used.
- The earlier baseline made no real device call. The 2026-11-27 live
  re-verification did execute read-only Shizuku/rish probes in native Termux and
  Ubuntu/PRoot (`uid=2000(shell)`, EXIT 0 in both); no device mutation, ADB
  mutation, or privileged setting change was performed. See the dated entry in
  `Core/docs/XGPT-VERIFICATION-LOG.md`.

## Canonical facts

- Single Core: `Core/xgpt_os/app.py` → `create_app()`.
- Single runtime: `Core/xgpt_os/server.py`; launcher, `python -m xgpt_os`, and
  `request.py` share it.
- Single SQLite DB: `~/.local/share/xgpt-os/xgpt.sqlite3`; schema v9 is additive
  from v8.
- Single dashboard: `Core/frontend` (React/TypeScript).
- Single API/dashboard port: `41813`.

## Verified phases (current evidence)

- **Phase 0** — gateway/approval/device-execution invariants pass
  (`tests/test_device_security_invariants.py`).
- **Phase 1** — memory v9 schema, version history, secret rejection, Persian
  retrieval, intents (`test_memory_phase15.py`).
- **Phase 1.5/1.5b** — Persian delete routing, `update()` created_at, KG
  active-only filtering (`test_memory_phase15b.py`).
- **Phase 2** — retrieval integration, `use_memory` gating, conflict detection,
  `memory_retrieved` provenance (`test_phase2_memory_integration.py`).
- **Frontend memory proposal preview** — save/update/delete/restore preview,
  explicit approve/reject, secret masking, RTL, MemoryPanel refresh
  (`src/memoryProposal.test.ts`, `src/MemoryProposalCard.test.tsx`,
  `src/memoryEvents.test.ts`; 18 tests).
- **Mobile/RTL invariants** — Persian RTL document, mobile viewport, 320px floor,
  740/390px breakpoints, 44px touch targets, single dashboard mount, and
  `dir="auto"` on user-authored text (`src/mobileRtl.test.ts`; 6 tests).
- **Project DNA provenance** — `/brain` reports live git revision, schema
  version, and canonical module presence (`tests/test_brain_provenance.py`).
- **User provider keys + mobile model report** — 0600 credential store,
  authenticated CSRF-protected endpoints, no secret echo; RTL/mobile key entry
  and shared live free-model cards (`tests/test_model_credentials.py`,
  `src/ModelCredentials.test.tsx`, `src/LiveModelsList.test.tsx`).
- **Engineering companion** — root `AGENTS.md`, seven OpenCode commands,
  machine-readable registry, read-only status tool.

## Commands and evidence

See `Core/docs/XGPT-VERIFICATION-LOG.md` for dated commands and exit codes.
Summary for this session:

- `pytest tests/` — full backend suite: 487 tests, exit 0
  (refreshed 2026-12-01; the earlier sessions recorded 356).
- `pytest` targeted memory/mission/device/provenance tests — exit 0.
- `npm test` — 19 files / 103 tests, exit 0 (was 13 files / 67 tests).
- `npm run lint` — exit 0.
- `npm run typecheck` — exit 0.
- `pyflakes xgpt_os tests` — exit 0.
- `git diff --check` — exit 0.

## Performance baseline (measured earlier, temp DB)

- Retrieval: 120 queries / 100 synthetic memories → total 436.9 ms, average
  3.64 ms/query.
- Context bound: max 4 items; per-item content truncated to 1500 chars;
  `context_chars` recorded per mission event.
- FTS5 availability probe: False in this environment; deterministic
  LIKE+Python scoring fallback verified.

## Confirmed incomplete/deferred

- FTS5 integration (unavailable in this SQLite build).
- Semantic retrieval (not implemented; lexical only).
- Full mobile/RTL audit of every panel (`I.2`) — automated invariants verified;
  physical-device visual review blocked.
- Real provider/device verification (externally blocked).
- Live DB v9 deployment (requires approval).
- Commit/push (requires approval).
