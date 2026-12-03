# XGPT OS — Master Architecture Map

Evidence-based map of the canonical Termux repository. Status labels are
assigned only where source and tests were inspected. A file alone is not
evidence of a working capability.

## Canonical identity
- Product: XGPT OS (`/data/data/com.termux/files/home/XGPT`)
- Engineering environment: OpenCode (not the product)
- Single launcher: `Xgpt` (`xgpt_os/launcher.py`)
- Single Core: `xgpt_os/app.py` → `create_app()`
- Single SQLite DB: `~/.local/share/xgpt-os/xgpt.sqlite3` (schema `user_version=9`)
- Single runtime port: 41813

## Subsystems

| Subsystem | Source | Interface | Callers | Status | Security notes |
|---|---|---|---|---|---|
| Core runtime | `xgpt_os/app.py`, `xgpt_os/server.py` | `create_app()` | launcher, uvicorn | IMPLEMENTED_AND_TESTED | auth/CSRF/session middleware |
| Intent classification | `xgpt_os/core/intent.py` | `IntentEngine.analyze` | missions, orchestrator, autopilot, API | IMPLEMENTED_AND_TESTED | deterministic Persian rules; no mutation from classification |
| Mission orchestration | `xgpt_os/core/missions.py` | `MissionManager` | API routes, autopilot | IMPLEMENTED_AND_TESTED | approval scoped to mission; untrusted context boundary |
| Autopilot | `xgpt_os/core/autopilot.py` | `Autopilot.run/after_approval` | missions | IMPLEMENTED_AND_TESTED | proposals only for mutations |
| ExecutionGateway | `xgpt_os/core/policy.py` | `execute/request_approval` | missions, autopilot, routes | IMPLEMENTED_AND_TESTED | typed actions only; no arbitrary shell |
| PolicyEngine | `xgpt_os/core/policy.py` | `decide` | gateway | IMPLEMENTED_AND_TESTED | MEDIUM/HIGH require approval |
| Approval system | `xgpt_os/core/policy.py` (`ApprovalManager`) | `create/approve/consume` | gateway, missions | IMPLEMENTED_AND_TESTED | single-use, action+params hash bound |
| MemoryManager | `xgpt_os/core/memory.py` | `save/search/update/soft_delete/restore/retrieve_detailed` | app, autopilot, missions | IMPLEMENTED_AND_TESTED | secret rejection, active-only retrieval |
| Database/migrations | `xgpt_os/database.py` | `Database`, `initialize` | all | IMPLEMENTED_AND_TESTED | additive v8→v9, FTS5 optional probe |
| Knowledge Graph | `xgpt_os/core/knowledge.py` | `KnowledgeGraph.ensure_built/build` | app, API | IMPLEMENTED_AND_TESTED | active-memory filtering; derived only |
| Project DNA | `xgpt_os/api/routes.py` (`/brain`), `knowledge.py`, `core/provenance.py` | `brain()` | dashboard | IMPLEMENTED_AND_TESTED | derived from audit + memory + live source provenance |
| Model Router | `xgpt_os/providers/router.py` | `ModelRouter.run/probe` | missions | IMPLEMENTED_BUT_UNVERIFIED (real providers) | provider credentials not exposed |
| Provider credentials | `xgpt_os/providers/credentials.py`, `api/routes.py` (`/models/credentials`) | `save/remove/load_into_environ` | Models tab, ModelRouter | IMPLEMENTED_AND_TESTED | 0600 private file, env injection, no echo, audit records ids only |
| Provider setup presets | `xgpt_os/providers/{templates,user_providers}.py`, `/models/templates`, `/models/providers` | curated setup, replace, remove | Models tab, ModelRouter | IMPLEMENTED_AND_TESTED | preset ids only; no arbitrary URLs (SSRF-safe); runtime add/remove |
| Tools/capability registry | `xgpt_os/core/tools.py`, `xgpt_os/device/registry.py` | `tool_registry`, `CapabilityRegistry` | gateway, routes | IMPLEMENTED_AND_TESTED | read-only probes separate from typed actions |
| API routes | `xgpt_os/api/routes.py` | FastAPI router | frontend | IMPLEMENTED_AND_TESTED | session auth + CSRF |
| Dashboard/frontend | `frontend/src/` | React SPA | browser | PARTIALLY_CONNECTED | reuse existing BrainPanel/MemoryPanel; memory proposal preview is integrated |
| Device integrations | `xgpt_os/device/` | Termux/Shizuku adapters | registry, typed actions | IMPLEMENTED_BUT_UNVERIFIED (no real device) | Phase 0 gateway boundary preserved |
| Diagnostics/self-audit | `xgpt_os/core/diagnostics.py`, `self_audit.py` | `DiagnosticRunner`, `SelfAudit` | routes, scheduler | IMPLEMENTED_AND_TESTED | allowlisted repairs only |
| Standalone Android capsule | `android/` (`MainActivity.java`, `build_apk.sh`), `Installer.py --install-app` | WebView view of `http://127.0.0.1:41813` | user (launcher), installer | IMPLEMENTED_AND_TESTED (build, install, upgrade, relaunch witnessed on device) | loopback-only load; foreign origin → system browser; file/content/universal access off; `MIXED_CONTENT_NEVER_ALLOW`; cleartext only to `127.0.0.1`/`localhost`; `allowBackup=false`; no credentials stored |

## Critical dependency graph

```
launcher / uvicorn
        → app.create_app()
            → Database (v9) → MemoryManager → KnowledgeGraph
            → PolicyEngine → ApprovalManager → ExecutionGateway
                ← typed actions (terminal, workspace, device, memory)
            → ModelRouter → providers
            → CapabilityRegistry → device adapters
            → MissionManager → IntentEngine / Autopilot / MemoryManager
        → API routes → frontend
```

Critical path: `Database → PolicyEngine/ExecutionGateway → MissionManager → MemoryManager → API`.
Security-critical boundaries: `ExecutionGateway` (all mutations), `use_memory` toggle
(context injection), `sanitize_for_model` (untrusted content), auth/CSRF (API).

## Duplicate/disconnected implementations
No second Core, memory engine, DB, mission engine, port or dashboard exists.
The standalone Android capsule (`android/`, `com.xgpt.os`) is **not** a second
dashboard: it renders the canonical one over loopback and holds no state,
credentials or backend of its own.
Small helper-level duplication is present and tracked (audit 2026-12-01):

- three secret-pattern sources — `security._SECRET_PATTERNS`,
  `knowledge.SECRET_PATTERNS`, `memory._SECRET_PATTERNS`; `knowledge._redact`
  now composes `security.redact_secrets` and memory rejects `gsk_`/`AIza`
  keys too, with a parity test (`tests/test_secret_redaction_parity.py`).
- two `ShellResult` classes with different fields (`device/shell.py` uses
  `exit_code`, `device/shizuku.py` uses `returncode`).
- duplicated small helpers: `_now` (`providers/router.py`,
  `device/permissions.py`, `core/self_engineering.py`), `_now_iso`
  (`device/providers.py`, `providers/health.py`), `_git`
  (`core/provenance.py`, `launcher.py`), `_parse_time`
  (`core/self_audit.py`, `core/self_engineering.py`).

## Engineering companion
- Root `AGENTS.md` — automatic project recognition and operating contract.
- `.opencode/commands/xgpt*.md` — supported OpenCode commands (`/xgpt`,
  `/xgpt-status`, `/xgpt-next`, `/xgpt-audit`, `/xgpt-roadmap`,
  `/xgpt-verify`, `/xgpt-resume`).
- `Core/docs/XGPT-ENGINEERING-REGISTRY.json` — machine-readable task state.
- `Core/scripts/xgpt_engineering.py` — read-only status/next/roadmap/resume/audit.
The companion is not a second runtime, database, or dashboard.

## Safe to extend
`memory.py` (retrieval/provenance), `missions.py` (event observability),
`knowledge.py` (derived graph), `intent.py` (rules), `frontend/src` (existing panels).
Avoid editing `policy.py` without full regression evidence (Phase 0 boundary).
