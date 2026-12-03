# XGPT OS — documentation index

One entry point per document so no report becomes orphan truth. When a
document conflicts with the live source or tests, the live source wins and
this index is updated.

## Governing documents (read in this order)

1. `XGPT-PRODUCT-CONSTITUTION.md` — product intent, status labels.
2. `XGPT-MASTER-ARCHITECTURE.md` — canonical subsystems and boundaries.
3. `XGPT-MASTER-ROADMAP.md` — workstreams A–J and dependencies.
4. `XGPT-ENGINEERING-BASELINE.md` — verified baseline and commands.
5. `XGPT-SECURITY-INVARIANTS.md` — hard boundaries (I1–I10).
6. `XGPT-ENGINEERING-REGISTRY.json` — machine-readable task state.
7. `XGPT-VERIFICATION-LOG.md` — dated evidence and exit codes (append-only).
8. `XGPT-PHASE-2-VERIFICATION.md` — Phase 2 detail.

## Subsystem documents

- `CAPABILITIES.md` — device/Termux capability registry and evidence model.
- `MODEL-GATEWAY.md` — provider router, fallbacks, model probing.
- `OPERATING-LAYER.md` — OpenCode operating layer and legacy port notes.
- `RUNTIME.md` — runtime startup, supervisor, entry points.
- `INSTALLER.md` — install/repair/diagnose, isolation and recovery.
- `XGPT-UPDATE-ENGINE.md` — `Xupdate` stages, typed failures and recovery.
- `UI.md` — dashboard structure and view inventory.
- `ASSISTANT-SCENARIOS.md` — 16 end-to-end assistant scenarios.
- `XGPT-PERMISSION-CENTER.md` — permission/approval center behavior.
- `PROJECT-CYCLE.md` — project DNA lifecycle.

## Point-in-time reports (historical; never current evidence)

- `OPENCODE-LIVE-MODELS.md`
- `XGPT-DEEP-TERMUX-INTEGRATION.md`
- `XGPT-DEVICE-CONTROL-CENTER-REPORT.md`
- `XGPT-ENGINEERING-REGISTRY.md` (superseded by the `.json` registry)
- `XGPT-FINAL-ACCEPTANCE.md`
- `XGPT-OS-0.3.0-RELEASE.md`

For current numbers, run the gates in `AGENTS.md` §4 and read
`XGPT-VERIFICATION-LOG.md`.
