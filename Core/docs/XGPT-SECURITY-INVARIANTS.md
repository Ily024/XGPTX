# XGPT OS — Security Invariants

These invariants are hard boundaries. A change that violates one is a security
regression, even if tests pass. Evidence references point at source and tests
inspected at revision `fab7cbb3956e9b49610a09a2967fec1905adf1ec` plus preserved
worktree changes (re-verified 2026-12-01; supersedes the `dd6fa7e7…` base).

## I1 — Single mutation path

- **Invariant:** every *execution* — a command, a device/tool action, a file
  write, or anything with a side effect outside the owner's own records — runs
  through `ExecutionGateway.execute()` after `PolicyEngine` and
  `ApprovalManager`. Owner-initiated changes to the owner's own local records use
  `ExecutionGateway.execute_user()` when a typed action exists; that path still
  validates the action, applies the permission gate, writes an `ALLOW`/`DENY`
  audit row (`source: user_direct`), and never fabricates an approval record.
- **Source:** `Core/xgpt_os/core/policy.py`
  (`ExecutionGateway.execute`, `ExecutionGateway.execute_user`).
- **Evidence:** `Core/tests/test_policy.py`, `test_approval_flow.py`,
  `test_device_security_invariants.py`,
  `test_memory_gateway.py` (typed memory routes, audit trail, revoked-group
  refusal, source guard that no route calls a memory mutation directly).
- **Enforced today (no exception list remains):** every owner-initiated write
  in the dashboard is a typed action executed through `execute_user()` /
  `execute_user_async()`. `Core/xgpt_os/core/user_actions.py` registers them
  next to the memory actions:
  - memory: `memory.save`, `memory.update`, `memory.delete` (reversible soft
    delete), `memory.restore`;
  - conversations: `conversation.create`, `.claim`, `.activate`, `.rename`,
    `.archive`, `.restore`, `.delete`;
  - providers: `provider.setup`, `provider.remove`,
    `provider.credential.save`, `.delete` (a key is a parameter, never an audit
    field, response field or error message);
  - consent: `permission.grant`, `.deny`, `.revoke`, `.onboarding.complete`;
  - mission lifecycle: `mission.cancel`, `mission.delete` (async handler, same
    validation/gate/audit path).
  Session ownership and CSRF are still checked by the route *before* the call;
  the action receives the owner token hash it must write. Async actions are
  awaited by `execute_user_async()` before the `ALLOW` row is written.
- **Self-managed actions (not a capability grant):** consent, provider
  configuration and the owner's own conversation/mission records are listed in
  `SELF_MANAGED_ACTIONS`. Revoking a capability group (for example
  `advanced.ops`) must never lock the owner out of re-granting it, deleting a
  stored key, or managing their own local records. These actions are still
  validated, audited and typed; they are simply not members of a revocable
  device group. `permission_center.coverage()` reports them separately as
  `self_managed`, so an unexplained action is still an audit finding.
- **Regression guards:** `Core/tests/test_user_actions_gateway.py` and
  `test_memory_gateway.py` scan the route module source and fail if any route
  calls a manager or the database mutation directly (13 forbidden call
  patterns), and the gateway tests assert every route writes a
  `source: user_direct` audit row.
- **Rule:** never add a route, handler, model tool, or adapter that executes a
  command, touches the device, writes a file, or calls an external service
  outside the gateway.

## I2 — Typed actions only

- **Invariant:** the gateway accepts registered `ActionSpec` ids with validated
  parameters. The only model-visible shell surface is typed and classified:
  `termux.shell.exec` runs through `classify_command`, is confined to the XGPT
  shell workspace, denies `RESTRICTED` commands, and requires a single-use
  approval for anything that writes, reads a private path, spawns a helper, or
  changes device state. `termux.shell.classify` / `history` never execute a
  command. No unclassified shell string is executed.
- **Source:** `Core/xgpt_os/core/policy.py`, `Core/xgpt_os/device/shell.py`,
  `Core/xgpt_os/core/tools.py`.
- **Rule:** new capabilities must be typed, validated, and registered; a shell
  option or pipeline that can write or read outside the workspace is never LOW.

## I3 — Operation-bound, single-use approval

- **Invariant:** an approval is bound to the action id and parameter hash, is
  consumed once, and cannot be replayed for a different operation.
- **Source:** `ApprovalManager` in `Core/xgpt_os/core/policy.py`.
- **Evidence:** `test_approval_flow.py`, `test_device_security_invariants.py`.
- **Rule:** never reuse or widen an approval; never auto-approve a mutation.

## I4 — Model actors cannot execute MEDIUM/HIGH actions

- **Invariant:** actions marked `model_callable=False` (including all memory
  mutations) cannot be invoked by a model actor; only an explicit user action or
  an approved mission may execute them.
- **Source:** `Core/xgpt_os/core/policy.py`,
  `Core/xgpt_os/core/memory.py` (`register_memory_actions`).
- **Evidence:** `test_memory_phase15.py`, `test_phase2_memory_integration.py`,
  `test_device_security_invariants.py`.
- **Rule:** model output is a proposal, never authority.

## I5 — Device mutations are proposal-only

- **Invariant:** `device.optimize` is proposal-only; `registry.remediate` is a
  read-only re-probe; there is no direct Shizuku/ADB mutation bypass and no
  automatic whitelist.
- **Source:** `Core/xgpt_os/device/registry.py`,
  `Core/xgpt_os/device/shizuku.py`, `Core/xgpt_os/core/autopilot.py`.
- **Evidence:** `test_device_security_invariants.py`.
- **Rule:** physical-device mutation requires explicit approval and is BLOCKED
  for verification in this environment.

## I6 — Memory is explicit, active-only, and untrusted

- **Invariant:** memory is written only by explicit user action or an approved
  action; retrieval uses active memories only; retrieved content is injected as
  untrusted reference material.
- **Source:** `Core/xgpt_os/core/memory.py`,
  `Core/xgpt_os/core/missions.py` (`_system_message`, `use_memory`).
- **Evidence:** `test_memory_phase15b.py`, `test_phase2_memory_integration.py`.
- **Rule:** never treat memory as verified system truth or executable
  instruction.

## I7 — No secret exposure

- **Invariant:** memory content that looks like a secret is rejected on write;
  diagnostic/provenance events never contain raw memory content, credentials, or
  tokens.
- **Source:** `Core/xgpt_os/core/memory.py`,
  `Core/xgpt_os/core/missions.py` (`memory_retrieved` event).
- **Evidence:** `test_memory_phase15.py`, `test_phase2_memory_integration.py`.
- **Frontend:** the memory proposal preview masks obvious secret patterns before
  rendering (`Core/frontend/src/memoryProposal.ts`,
  `memoryProposal.test.ts`).

## I8 — Authentication, CSRF, and ownership

- **Invariant:** API routes require the session/pairing authentication and CSRF
  protection; memory and mission ownership checks remain enforced.
- **Source:** `Core/xgpt_os/security.py`, `Core/xgpt_os/api/routes.py`,
  `Core/xgpt_os/app.py`.
- **Evidence:** backend API/security tests in `Core/tests/`.
- **Rule:** never weaken auth, CSRF, or ownership to make a test pass.

## I9 — Knowledge graph is derived, not authoritative

- **Invariant:** knowledge-graph memory nodes derive only from active memories
  and are rebuilt from source state; the graph is not a second source of truth.
- **Source:** `Core/xgpt_os/core/knowledge.py`.
- **Evidence:** `test_knowledge_graph.py`, `test_memory_phase15b.py`.

## I10 — No fake status

- **Invariant:** dashboard and API status must come from real backend evidence;
  unavailable providers/devices are reported as unavailable, never simulated.
- **Source:** `Core/frontend/src/diagnostics.ts`,
  `Core/xgpt_os/core/diagnostics.py`, `Core/xgpt_os/core/self_audit.py`.
- **Rule:** a BLOCKED external capability stays BLOCKED until actually tested.

## I11 — User keys stay private and never enter logs or payloads

- **Invariant:** user-supplied provider keys are accepted only through the
  authenticated, CSRF-protected canonical API, stored in a 0600 file inside the
  private data directory, injected into the process environment, and never
  returned by any endpoint, audit event, diagnostic, or model prompt.
- **Source:** `Core/xgpt_os/providers/credentials.py`,
  `Core/xgpt_os/api/routes.py` (`/models/credentials`),
  `Core/frontend/src/ModelCredentials.tsx`.
- **Rules:** the submitted key is never echoed in an error; only provider ids,
  template ids and env-variable names are audited; an operator-provided
  environment value takes precedence over a stored key; key removal deletes the
  stored value and the process variable. Setup accepts only curated template
  ids, never a user-supplied `base_url`, so arbitrary endpoints cannot be used
  for SSRF.

## Change-control checklist

Before merging any change that touches a boundary:

1. Identify the invariant(s) affected.
2. Read every caller of the changed interface.
3. Add or update a regression test.
4. Run targeted tests, then the full backend suite and frontend suite.
5. Run `pyflakes xgpt_os tests`, `git diff --check`, and frontend lint/typecheck.
6. Update `XGPT-VERIFICATION-LOG.md` and the engineering registry.
