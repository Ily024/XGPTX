# XGPT OS — Product Constitution

This is the single authoritative product specification for XGPT OS. It separates
what the user confirmed, what the source implements, what tests verified, what is
only a proposal, and what is externally blocked. A phase name or a file is never
treated as proof of a working capability.

Status labels used throughout:

- **CONFIRMED** — established by the user or verified directly in source.
- **IMPLEMENTED** — present in source; not necessarily verified end-to-end.
- **VERIFIED** — passed a defined test or operational check at the recorded revision.
- **PROPOSED** — engineering recommendation; not a user-approved requirement.
- **BLOCKED** — requires external credentials, a physical device, or human approval.
- **UNRESOLVED** — cannot be determined from current evidence.

Last reconciled: 2026-12-01 · revision `fab7cbb3956e9b49610a09a2967fec1905adf1ec`
plus preserved uncommitted worktree changes (the earlier `dd6fa7e7…` base is an
ancestor of this revision).

---

## 1. Product purpose and identity

- **CONFIRMED** — XGPT is an independent, mobile-first personal AI operating
  system. It is not a wrapper around OpenCode; OpenCode is only the engineering
  environment used to build it.
- **CONFIRMED** — the canonical repository is
  `/data/data/com.termux/files/home/XGPT`.
- **CONFIRMED** — the user-facing language is Persian; source code, identifiers,
  technical documentation, and commit messages may be English.
- **CONFIRMED** — XGPT must own its Core, runtime, Brain, Memory, Project DNA,
  mission architecture, policy/approval system, provider routing, tool
  orchestration, device adapters, diagnostics, and dashboard.
- **IMPLEMENTED** — the product identity is carried by the `Xgpt` launcher
  (`Core/xgpt_os/launcher.py`) and the single FastAPI application
  (`Core/xgpt_os/app.py` → `create_app()`).

## 2. Canonical architecture boundaries

- **CONFIRMED** — there must be one canonical runtime, one Core, one database,
  one API, and one dashboard.
- **VERIFIED** — the canonical runtime entry point is
  `Core/xgpt_os/server.py` / `create_app()`; the launcher, `python -m xgpt_os`,
  and `request.py` share it (see `Core/docs/RUNTIME.md`).
- **VERIFIED** — the single SQLite database is
  `~/.local/share/xgpt-os/xgpt.sqlite3`; schema `user_version = 9` is additive
  from v8 (`Core/xgpt_os/database.py`).
- **CONFIRMED** — the dashboard/API port is `41813`; the historical OpenCode
  engine port `41814` is not part of the product.
- **VERIFIED** — no second Core, memory engine, database, mission engine, or
  dashboard exists in the inspected tree
  (`Core/docs/XGPT-MASTER-ARCHITECTURE.md`).

## 3. Final user experience

- **CONFIRMED** — the product has exactly two primary experiences inside one
  canonical mobile-first dashboard:
  1. **Brain / System Control** — Brain and Memory state, Project DNA,
     harness/capabilities, active and unavailable tools, model/provider status,
     Core/runtime health, mission and autonomy status, security/approval status,
     diagnostics, and verified progress.
  2. **Chat / Task Workspace** — Persian RTL conversation, mission creation and
     progress, execution visibility, approval requests, tool activity, memory
     proposals/context, and clear errors, blockers, and recovery.
- **CONFIRMED** — no second dashboard may be created.
- **CONFIRMED** — no new frontend framework may be introduced merely for
  aesthetics; the existing React/TypeScript app in `Core/frontend` is the
  product UI.
- **IMPLEMENTED** — both experiences exist in partial form: the assistant view
  and the `BrainPanel`/`SystemPanel`/`ToolsPanel`/`TerminalPanel`/`DiagnosticsPanel`
  views are served by the same SPA.
- **PROPOSED** — polish the two experiences into a single coherent navigation
  shell without adding a parallel app.

## 4. Mission lifecycle

- **IMPLEMENTED** — missions are created, classified, planned, executed,
  verified, and completed through `MissionManager`
  (`Core/xgpt_os/core/missions.py`).
- **VERIFIED** — terminal mission states and approval resume are covered by
  backend tests (`tests/test_missions.py`).
- **CONFIRMED** — sensitive actions require an explicit, single-use human
  approval; a model suggestion must never mutate state by itself.
- **IMPLEMENTED** — approval is bound to action id + parameters and consumed once
  (`PolicyEngine` / `ApprovalManager` in `Core/xgpt_os/core/policy.py`).
- **PROPOSED** — richer mission checkpointing and dependency-aware planning;
  not yet verified with a real provider.

## 5. Brain, Memory, and Project DNA responsibilities

- **CONFIRMED** — Memory is persistent, explicit, consent-gated, and never
  silently written by a model.
- **VERIFIED** — memory schema v9, version history, secret rejection, Persian
  retrieval, save/update/soft-delete/restore, and active-only knowledge-graph
  derivation are implemented and tested
  (`tests/test_memory_phase15.py`, `test_memory_phase15b.py`,
  `test_phase2_memory_integration.py`).
- **VERIFIED** — `use_memory` gates both context injection and the
  `memory_retrieved` provenance event; retrieval is deterministic lexical
  ranking, not semantic search.
- **VERIFIED** — the chat approval flow now previews `memory.save`,
  `memory.update`, `memory.delete`, and `memory.restore` proposals, distinguishes
  the action, shows the target/change where available, masks secret-like text,
  and only executes after the existing explicit approve action
  (`Core/frontend/src/memoryProposal.ts`, `MemoryProposalCard.tsx`,
  `memoryEvents.ts`; tests `memoryProposal.test.ts`,
  `MemoryProposalCard.test.tsx`, `memoryEvents.test.ts`).
- **VERIFIED** — after a memory approval executes, the existing `MemoryPanel`
  reloads from the canonical API through the `xgpt:memory-changed` signal.
- **IMPLEMENTED** — Project DNA/Brain is derived from the audit and memory
  (`GET /api/v1/brain`, `KnowledgeGraph`).
- **PROPOSED** — deeper repository/dependency awareness for Project DNA.
- **BLOCKED** — FTS5 is unavailable in this SQLite build; deterministic lexical
  fallback is canonical here.

## 6. Autonomy model

- **CONFIRMED** — autonomy is bounded and resumable; no infinite loops.
- **CONFIRMED** — a model actor cannot execute MEDIUM/HIGH actions directly.
- **VERIFIED** — device optimization is proposal-only and remediation is a
  read-only re-probe (`Core/xgpt_os/device/registry.py`,
  `tests/test_device_security_invariants.py`).
- **IMPLEMENTED** — autopilot produces grounded reports and one-use approvals for
  memory/configuration mutations (`Core/xgpt_os/core/autopilot.py`).
- **PROPOSED** — verified end-to-end autonomy with a real provider remains future
  work.

## 7. Model and provider routing

- **IMPLEMENTED** — `ModelRouter` discovers catalogs, filters free models,
  scores routes, applies retries/circuit breakers/cooldowns, and reports route
  state honestly (`Core/xgpt_os/providers/router.py`).
- **CONFIRMED** — availability must never be fabricated; a 401/403 route stays
  out of automatic routing until explicitly re-verified.
- **BLOCKED** — real provider credentials are not present in this environment;
  live routing cannot be claimed as verified.
- **CONFIRMED** — the user may enter their own provider API key in the Models
  tab; the UI must show only configuration state, never the secret. One-tap
  presets cover OpenRouter, Unorouter, Groq, OpenAI and Kilo (GitHub Models retired upstream on 2026-07-30).
- **IMPLEMENTED** — provider credentials are read from environment variables
  and are not returned to the UI or logs. User-supplied keys are stored in a
  private 0600 file in the data directory and injected into the process
  environment; explicit operator variables take precedence.
- **VERIFIED (logic only, HTTP mocked in tests)** — the live-model report ranks
  free models only when an HTTP 200 ping and a usable response are observed;
  paid and silent models are excluded and counted. Real live availability stays
  **BLOCKED** until a provider and outbound network are present.
- **IMPLEMENTED** — the Models tab shows a real key check (HTTP status, latency,
  discovered free models) and never labels a stored key as "connected" before a
  successful probe.

## 8. Tool and device capability model

- **VERIFIED** — tools are typed, registered actions; arbitrary shell is not
  exposed to the model, and MEDIUM actions are approval-gated
  (`Core/xgpt_os/core/tools.py`, `Core/xgpt_os/core/policy.py`).
- **VERIFIED** — Termux:API, Shizuku, and Termux adapters classify
  `NOT_INSTALLED`, `BLOCKED_BY_SYSTEM`, and reachable states with sanitized
  evidence (`Core/xgpt_os/device/`). The 2026-11-27 live re-test observed
  `uid=2000(shell)` with EXIT 0 in native Termux and through Ubuntu/PRoot.
- **CONFIRMED** — no real Shizuku/ADB mutation may be executed without explicit
  approval; no direct mutation bypass is allowed.
- **BLOCKED** — only the physical device *mutation* path: the read bridge is
  verified, but changing Doze/battery settings still needs one-time approval.

## 9. Security and approvals

- **CONFIRMED** — every mutation goes through `ExecutionGateway`; the gateway is
  the security boundary.
- **CONFIRMED** — authentication, CSRF, ownership, and secret-handling rules
  must be preserved.
- **VERIFIED** — Phase 0 device-execution invariants pass
  (`tests/test_device_security_invariants.py`).
- **VERIFIED** — memory mutation actions are `RiskLevel.MEDIUM`,
  `model_callable=False`, and require one-time approval.
- **CONFIRMED** — diagnostic events must not log raw memory content, credentials,
  tokens, or private user data.

## 10. Error handling and recovery

- **IMPLEMENTED** — the SPA shows loading, empty, error, and success states for
  chat, approvals, memory, diagnostics, and providers.
- **VERIFIED** — memory proposal approval/rejection exposes busy, error, and
  success notices, and a rejected proposal performs no mutation.
- **PROPOSED** — unify remaining ad-hoc error surfaces into a single recovery
  pattern.

## 11. Mobile-first requirements

- **CONFIRMED** — the dashboard must be usable on a phone, with correct Persian
  RTL.
- **VERIFIED** — the memory proposal card uses `dir="auto"` for content, wraps
  actions, and stacks its metadata on narrow screens.
- **PROPOSED** — a broader mobile layout audit of every panel.

## 12. Acceptance criteria (product level)

A capability is **READY** only with evidence for all of the following that apply:

1. One canonical runtime and Core. — **VERIFIED**
2. One canonical API and dashboard. — **VERIFIED**
3. Clear architecture and ownership boundaries. — **VERIFIED**
4. Brain/Memory/Project DNA in real workflows. — **PARTIALLY VERIFIED**
5. Mission planning/execution through the canonical gateway. — **VERIFIED**
6. Secure approvals and permission enforcement. — **VERIFIED**
7. Honest model/provider routing. — **IMPLEMENTED, BLOCKED for live proof**
8. Tool registry and real capability discovery. — **VERIFIED**
9. Android capabilities reported honestly. — **VERIFIED for read bridge; mutation approval-gated**
10. Controlled diagnostics and repair. — **VERIFIED**
11. Persistent, resumable missions. — **PARTIALLY VERIFIED**
12. Two-experience mobile dashboard. — **PARTIALLY VERIFIED**
13. Chat/approval workflows integrated with backend. — **VERIFIED**
14. Automated regression tests and static checks. — **VERIFIED**
15. Documented install/recovery/upgrade. — **IMPLEMENTED** (README/installer docs
    present; installer not re-run in this session)
16. No known critical security defects. — **VERIFIED within tested scope**
17. No unreported external blockers. — **VERIFIED (blockers recorded)**
18. Final end-to-end verification report. — **PARTIALLY VERIFIED**

Overall verdict for this revision: **PARTIALLY VERIFIED**.
Critical untested paths: real provider routing and authorized physical-device
mutation. Shizuku/rish read execution is verified in both native Termux and
Ubuntu/PRoot; no mutation was executed.

---

## Decision log

- **CONFIRMED** — preserve all uncommitted user work; no destructive Git or DB
  operations without approval.
- **CONFIRMED** — memory mutations are user actions or gateway-approved actions;
  models cannot call them.
- **PROPOSED** — semantic retrieval can be added later without replacing the
  deterministic fallback.
- **UNRESOLVED** — the final production release process and signing/distribution
  path are not defined in the repository.
