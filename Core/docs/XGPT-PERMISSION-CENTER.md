# XGPT Permission Center — Design and Evidence

Status: IMPLEMENTED (backend + frontend), VERIFIED by automated tests.
Canonical Core: `Core/xgpt_os/app.py` → `create_app()`.

## Why a separate consent layer

XGPT already had two safety layers:

1. `PolicyEngine` / `ExecutionGateway` — decides whether an action needs a
   one-time Operation Approval (and audits it).
2. Android capability registry — probes the OS for real availability.

What was missing was the *user's own* answer to "may XGPT use this whole
group of capabilities at all?" That answer used to live in a latent
`user_consent` column that was hardcoded to `NOT_REQUESTED` and never written.
The Permission Center is that answer, persisted once and re-checked afterwards,
without touching the database schema (schema stays v9).

## Storage

- File: `{data_dir}/permissions.json`, mode `0600`, written atomically
  (tmp file + `os.replace`). No migration of the live SQLite DB.
- Survives restarts (re-read on construction).
- Four grant groups, each covering one or more registered actions:

| Group | Grant id | Covers |
|---|---|---|
| A | `termux.base` | Termux environment + storage probes (no registered actions; capability only) |
| B | `shizuku.bridge` | `shizuku.dashboard.open`, `shizuku.doze.whitelist`, `shizuku.termux.foreground` |
| C | `device.readout` | `termux.toast`, `termux.vibrate`, `termux.tts.speak`, `termux.notification`, `termux.clipboard.set/get` |
| D | `advanced.ops` | `termux.shell.exec/classify/history`, `termux.torch`, `termux.wake_lock`, `terminal.profile.*`, `workspace.*`, `memory.*` |

Every registered action is explained: device capabilities are mapped to exactly
one grant, and the owner's own records (conversations, provider configuration,
consent, mission lifecycle) are listed in `SELF_MANAGED_ACTIONS` — typed and
audited, but never blocked by revoking a capability group, because a revoked
group must not lock the owner out of re-granting it or managing their own data.
`coverage()` reports `registered`, `covered`, `self_managed`, `uncovered == []`
and `stale == []`.

## Enforcement

- `ExecutionGateway(permission_gate=permission_center.gate, …)` is wired in
  `app.py`. The gate is **optional** (default `None`) so existing callers and
  tests keep working.
- `gate(action_id, params)` returns a Persian refusal string only when the
  action's grant is explicitly `DENIED` or `REVOKED`. `NOT_REQUESTED` (the
  default) does **not** block — this is deliberate so the 26 pre-existing
  actions and all tests keep working, and so onboarding can be completed
  afterwards without bricking the device tab.
- When refused, `execute()` and `request_approval()` raise/return a
  `PolicyDenied` with a Persian reason naming the action and the group, and an
  `permission_revoked` audit row is written.
- A grant can **never** downgrade an Operation Approval: torch, clipboard,
  wake lock, shell exec (write level), terminal profile apply, workspace write,
  memory save/update/delete still raise `ApprovalRequired` even after every
  grant is `GRANTED`.

## Status semantics (OS vs XGPT)

`status()` merges the probed availability map with the stored grants:

- `state` — what the user answered (`NOT_REQUESTED` / `GRANTED` / `DENIED`).
- `os_status` — what the OS probe says (`AVAILABLE` / `DEGRADED` / `BLOCKED` /
  `UNAVAILABLE` / `UNKNOWN`).
- `effective` — `DENIED_BY_USER` / `OS_REVOKED` / `GRANTED_DEGRADED` /
  `GRANTED` / `NOT_REQUESTED`.

The two answers are never merged into one badge, so a revoked OS permission
is visible as "سیستم عامل مجوز را گرفته است" while XGPT still remembers the
grant.

## One-time onboarding

- `onboarding_completed` is a single boolean with a timestamp. `complete_onboarding()`
  is idempotent (the timestamp is kept). The frontend shows the onboarding
  banner only while it is false and hides the "finish" button afterwards, so
  the user is never re-asked.
- `grant(acknowledge=True)` requires an explicit acknowledgement of the
  purpose text; `grant(acknowledge=False)` raises `ValueError`.

## Revocation and detection

- `revoke()` flips a grant to `DENIED` and records `revoked_at`.
- Re-calling `revoke()` raises `ValueError` (HTTP 409) — no silent no-op.
- `status()` with a changed availability map reports `OS_REVOKED` without
  changing `state`, so the dashboard can show "Android took the permission
  away" while XGPT keeps the audit trail.

## API

- `GET  /api/v1/permissions` — full status (auth + session required).
- `POST /api/v1/permissions/{id}/grant` body `{purpose_acknowledged: bool}`.
- `POST /api/v1/permissions/{id}/deny` — explicit "not now".
- `POST /api/v1/permissions/{id}/revoke` — revoke a previously granted one.
- `POST /api/v1/permissions/onboarding/complete`.

All mutations are audited (`permission.grant` / `permission.deny` /
`permission.revoke` / `permission.onboarding`).

## Frontend

- `Core/frontend/src/PermissionCenter.tsx` — grouped grants, purpose text,
  scope list, OS badge vs grant badge, grant/deny/revoke/re-check buttons,
  one-time onboarding banner, progress counter.
- `App.tsx` — `permissionStatus` state loaded in the initial bundle, wired
  into `CapabilitiesView`, which now splits registered actions into
  "device (Termux:API, Shizuku, terminal, shell)" vs "Core (memory, workspace)".
- Action buttons no longer fire empty payloads: when Core declares a parameter
  schema, a schema-driven JSON prompt (`toolSchemaDefaults` + `parseToolParams`)
  is shown first. `/api/v1/actions` now exposes `parameters` from `TOOL_SCHEMAS`
  for all 26 actions.

## Security hardening in this mission

- `ShellService._safe_env` now also scrubs `XGPT_PROVIDERS_JSON` /
  `PROVIDERS_JSON` (and the existing `KEY/TOKEN/SECRET/PASSWORD/CREDENTIAL`
  hints) from the child environment.
- `redact_secrets` now masks `gsk_…` (Groq/xAI style) and quoted JSON values
  such as `{"api_key":"…"}` in addition to `sk-…`, `ghp_…`, env-var names and
  PEM blocks.

## Evidence

- Backend: `Core/tests/test_permission_center.py` (10 tests) — grant/persist/
  restart/revoke/gate/one-time onboarding/no repeated prompts/OS-revocation
  detection/26-action coverage/approval not weakened.
- Security regression tests added to `Core/tests/test_security.py` (gsk + quoted
  JSON) and `Core/tests/test_shell_service.py` (env scrub).
- Frontend: `Core/frontend/src/PermissionCenter.test.tsx` (4 tests) — onboarding
  banner, completed state, OS-vs-grant separation, revoke click.
- Full suites re-run after the changes (see verification log).

## Out of scope / still blocked

- Real device mutations (toast/vibrate/tts/torch/wake_lock/clipboard/foreground/
  doze) were **not** executed; they are proved via adapter probe + `ApprovalRequired`
  on a temp DB, per the mission's safety rules.
- Commit/push requires explicit user approval (BLOCK-5).
- Pixel-level visual review on a physical phone is unavailable (BLOCK-6).
- Invalid provider keys (BLOCK-2) are a user action, not engineering work.
- `BLOCK-4` (live DB v9) is stale: `PRAGMA user_version` is 9 on the live DB.
