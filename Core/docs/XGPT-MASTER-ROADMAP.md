# XGPT OS — Master Roadmap

Status is source-evidence based. No completion percentages are invented.
Effort: S/M/L. Parallelizable indicates independent workstreams with exclusive
file ownership; this session used sequential implementation only.

## A — Secure Core and execution architecture
- State: IMPLEMENTED_AND_TESTED (Phase 0 + 1.5 verified).
- Deliverables: `ExecutionGateway`, `PolicyEngine`, `ApprovalManager`, typed actions.
- Acceptance: no mutation outside gateway; single-use approval; model cannot execute MEDIUM/HIGH.
- Tests: `tests/test_policy.py`, `test_approval_flow.py`, `test_device_security_invariants.py`.
- Security: Phase 0 invariants are a hard boundary.
- Effort: S (maintain). Parallelizable: no (shared `policy.py`).
- Blocking: none.

## B — Memory intelligence and context management
- State: IMPLEMENTED_AND_TESTED; Phase 2 provenance/conflict detection added;
  frontend proposal preview added and verified.
- Deliverables: `MemoryManager`, intents, retrieval, lifecycle v9, provenance events,
  memory-aware approval preview (`memoryProposal.ts`, `MemoryProposalCard.tsx`).
- Acceptance: consent-gated mutations; active-only retrieval; conflict clarification; no unrelated filler; no mutation before explicit approval.
- Tests: `test_memory_phase15.py`, `test_memory_phase15b.py`, `test_phase2_memory_integration.py`, `src/memoryProposal.test.ts`, `src/MemoryProposalCard.test.tsx`, `src/memoryEvents.test.ts`.
- Security: secret rejection, untrusted injection, model restrictions, preview secret masking.
- Effort: M (maintain/extend). Parallelizable: limited (`memory.py` single owner).
- Blocking: none.

## C — Project DNA and repository understanding
- State: VERIFIED for the current scope; `/brain` now reports live git revision,
  schema version, and canonical module presence from read-only source evidence.
- Deliverables: authoritative repo facts from source scans + `core/provenance.py`; no duplicate store.
- Acceptance: brain output matches source/audit evidence; no sensitive content or absolute-path leak.
- Tests: `test_knowledge_graph.py`, `test_core_intelligence.py`, `test_brain_provenance.py`.
- Effort: M. Parallelizable: yes (read-only analysis).
- Blocking: deeper dependency graphs remain future work.

## D — Autonomous mission planning and execution
- State: IMPLEMENTED_AND_TESTED for deterministic intents; model planning unverified with real providers.
- Deliverables: mission lifecycle, autopilot, approval resume.
- Acceptance: grounding evidence, approval resume, no silent mutation.
- Tests: `test_missions.py`, `test_autopilot.py`, `test_assistant_scenarios.py`.
- Effort: L. Parallelizable: no (shared `missions.py`).
- Blocking: real provider credentials for end-to-end verification.

## E — Model Router, provider fallback, free-model reliability
- State: IMPLEMENTED_BUT_UNVERIFIED (real provider paths not exercised).
- Deliverables: router, probe/catalog, fallback chain.
- Acceptance: verified route state before use; no fake success.
- Tests: `test_model_gateway.py` (if present), `test_intelligence_api.py`.
- Effort: L. Parallelizable: yes (read-only analysis).
- Blocking: external credentials — mark BLOCKED for live verification.

## F — Tool orchestration and capability discovery
- State: IMPLEMENTED_AND_TESTED (read-only probes vs typed actions separated).
- Deliverables: tool schemas, registry, capability checks.
- Acceptance: allowed tools unchanged; MEDIUM actions gated.
- Effort: M. Parallelizable: yes (isolated docs/tests).

## G — Android / Termux / Shizuku / Termux:API adapters
- State: IMPLEMENTED_AND_TESTED (read-only probes verified; two witnessed
  device mutations only — see below).
- Deliverables: fixed read-only probes + typed actions; standalone capsule.
- Acceptance: Phase 0 boundary; no direct whitelist.
- Witnessed device mutations (2026-12-01, each explicitly user-approved):
  `pm install -r` of the `com.xgpt.os` capsule through Shizuku, observed via
  moved `lastUpdateTime` and a clean relaunch; nothing else was mutated.
- Still BLOCKED: mission-driven / operation-bound mutations (G.2) need an
  approval bound to a concrete operation, and physical pixel review (BLOCK-6).
- Effort: L. Parallelizable: no device access in this environment.

## H — Self-diagnostics and controlled repair
- State: IMPLEMENTED_AND_TESTED.
- Acceptance: allowlisted repairs only; no silent mutation.
- Effort: M. Parallelizable: yes (read-only review).

## I — Mobile-first interface
- State: automated mobile/RTL invariants VERIFIED; memory proposal preview
  integrated and verified; physical-device pixel review externally blocked.
- Deliverables: reuse BrainPanel/MemoryPanel/chat approval flow; memory proposal preview; `mobileRtl.test.ts`.
- Acceptance: no second dashboard; mobile usable; server confirmation before success UI; `dir="auto"` on user text.
- Tests: `src/mobileRtl.test.ts`, `src/MemoryProposalCard.test.tsx`, `src/memoryProposal.test.ts`, `src/memoryEvents.test.ts`, `src/components/a11y.test.tsx`.
- Effort: M. Parallelizable: yes (frontend files only, exclusive owner).
- Blocking: physical phone not available for visual confirmation.

## J — Integration, performance, release readiness
- State: frontend gates verified (61 tests, lint, typecheck); full backend and
  static-check recording in progress; no release performed.
- Acceptance: full suite EXIT 0; `git diff --check` clean; no live DB changes.
- Effort: M. Parallelizable: no (integration owner only).

## K — Autonomous engineering companion (additive)
- State: VERIFIED.
- Deliverables: root `AGENTS.md`, `.opencode/commands/xgpt*.md`, machine-readable
  registry, read-only `Core/scripts/xgpt_engineering.py`.
- Acceptance: automatic project recognition; real registry-backed status; no
  second runtime/database/dashboard.
- Tests: `xgpt_engineering.py status|audit` observed; OpenCode instruction load observed.

## L — User-owned provider keys and live model discovery (additive)
- State: L.1/L.2/L.4 VERIFIED; L.3 BLOCKED (no outbound provider network here).
- Deliverables: 0600 credential store, CSRF-protected save/delete endpoints,
  curated one-tap presets for OpenRouter/GitHub/Groq/OpenAI/Kilo, RTL/mobile
  key forms, shared responsive live-model cards.
- Acceptance: secrets never echoed or logged; only preset ids accepted (no SSRF);
  live free models come from real HTTP evidence; paid/silent models stay excluded.
- Tests: `test_model_credentials.py` (8), `ModelCredentials.test.tsx`,
  `ProviderSetup.test.tsx`, `LiveModelsList.test.tsx`.
- Blocking: real live response needs a provider key plus reachable network.

## Dependency-critical path
`A (gateway) → B (memory) → D (missions) → J (integration)`.
C/F/H/K are read-only or verified; E/G are externally blocked.

## Parallelization actually used
Sequential specialist workstreams only. No parallel agents were used for code
changes in this session; no conflicting file ownership occurred.
