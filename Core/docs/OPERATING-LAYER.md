# Operating Layer: Intent, Autopilot, Terminal, Tools, Diagnostics

XGPT is not only a chat surface. The operating layer turns a colloquial Persian
request into a reviewable plan, runs real probes, performs only safe/reversible
work automatically, and asks for an explicit one-use approval before anything
that changes configuration or writes files.

Nothing here is a second backend: every mutation is an `ActionSpec` on the
existing `ExecutionGateway`, so Core policy, approvals, audit and observers stay
authoritative.

## Intent engine (`core/intent.py`)

Deterministic and dependency-free. It never needs an LLM to classify a request
and it cannot invent a capability.

* Normalizes Persian/Arabic letters, ZWNJ, diacritics and Persian digits.
* Bounded fuzzy matching (ratio ≥ 0.84) tolerates small typos.
* Extracts entities: terminal profile, packages, capability ids, paths,
  percentages, requested state, and whether repair was requested.
* Resolves short follow-ups («اعمال کن», «درستش کن», «ادامه بده») from the most
  recent classified mission in the **same Core conversation**; pending approvals
  are also scoped that way.
* Emits a plan whose capability names are fixed registry ids only.

Intents: `device.inspect`, `device.diagnose`, `device.optimize`, `device.capabilities`,
`terminal.improve`, `project.audit`, `memory.recall`, `tool.run`,
`conversation_act`, `general.chat`. `conversation_act` is never autonomous and
never receives model tool schemas.

`POST /api/v1/intent/analyze` returns the understanding and explicitly reports
`executed: false`.

## Unified Orchestrator (`core/orchestrator.py`)

This is a **facade**, not a second router. It reads the same `IntentEngine`,
`CapabilityRegistry`, `ExecutionGateway` and probe evidence that the rest of
Core uses, and normalizes them into one assistant-facing contract:

* `capability_id`, `provider`, `environment`, `availability`,
  `permission_status`, `last_verified_at`, `evidence`, `error`,
  `supported_actions`, `risk_level`.
* Availability is always one of `AVAILABLE`, `DEGRADED`, `BLOCKED`,
  `UNAVAILABLE`, `UNKNOWN`; adapter-specific states are projected onto them.
* `plan()` explains what Core would do and never executes anything.
* `verify_device_check()` refuses to set `verified=True` unless real Core
  probe records exist. Model prose is never evidence.

A plain «گوشیم رو بررسی کن» uses `SAFE_INSPECTION_CAPABILITIES`: runtime,
storage, battery, Wi-Fi, audio, the Shizuku bridge, device identity and screen
state. Location coordinates, camera, notification bodies, clipboard contents
and telephony identifiers are excluded from autonomous inspection; they remain
available through explicit capability checks, with sanitized evidence only.

## Autopilot (`core/autopilot.py`)

Runs autonomous intents with evidence from the same execution:

| Intent | Real work |
| --- | --- |
| `device.inspect` | Runs the conservative read-only allowlist and writes a Persian report grounded in Core probe evidence |
| `device.diagnose` | Runs the same safe probes and explains the root cause; it never applies a repair, even when one is requested |
| `device.capabilities` | Read-only probe report with per-capability state |
| `device.optimize` | Reads the Doze allowlist and stops at a one-time approval proposal; it never mutates directly |
| `terminal.improve` | Audits shell/tools/config/startup time, suggests a profile, and creates an approval only when asked to apply |
| `project.audit` | Runs backend diagnostics and lists registered typed tools |
| `memory.recall` | Searches only explicitly saved memory and cites source/time |

Reports are grounded: a sentence is emitted only from a probe result collected in
that run. Failures are reported with their real cause (for example, Android
blocking the Shizuku server), never as a fake success.

Missions persist `intent_json`, emit `intent_recognized`, and complete through
the deterministic path without a model provider. A proposed change stops at
`awaiting_review` with `pending_tool_json`. Core serializes the one live approval
as `pending_tool` (id, action, call id, canonical params, expiry, status and
source); the dashboard renders its card from that field, not from an old event.

Approval decisions are typed and single-use. `POST /missions/{id}/approve-tool`
and `deny-tool` accept the card's `approval_id`. Core checks the live approval,
canonical action parameters, expiry and prior consumption before acting. A
replayed approval returns `200 already_applied` / `200 already_denied` instead of
a false error; expired, consumed-elsewhere, denied, mismatched and stale states
return a typed `409` and fail closed without executing anything. Every applied
decision emits durable `approval_applied` evidence, so a reconnect or second tab
cannot trigger a duplicate action.

## Terminal Intelligence (`device/terminal_intel.py`)

Measures the actual host: shell path/version, installed tools (starship,
fastfetch, eza, bat, fd, fzf, zoxide, rg), configuration files, syntax validity
and interactive startup time.

Four profiles: `cyber`, `pro-glass`, `minimal-pro`, `developer`.

Apply is reversible:

1. Write the generated profile under the private data dir.
2. Validate it with `zsh -n`.
3. Back up the rc file with a timestamp.
4. Replace one marked `# >>> xgpt-terminal-profile >>>` block.
5. Validate the rc file and a real interactive startup.
6. Roll back automatically on any failure; `terminal.profile.rollback` restores
   the backup.

`terminal.profile.apply` is MEDIUM risk and requires a one-use approval.

## Workspace tools (`core/tools.py`)

Typed tools registered on the same gateway:

| Tool | Risk | Notes |
| --- | --- | --- |
| `workspace.file.read` | LOW | relative path, size cap, binary refusal, SHA-256 |
| `workspace.file.list` | LOW | filters VCS internals, secrets and databases |
| `workspace.code.search` | LOW | bounded literal search |
| `workspace.git.status` | LOW | branch status and recent commits |
| `workspace.test.run` | MEDIUM | argv list, no shell, bounded timeout, approval |
| `workspace.frontend.build` | MEDIUM | rebuilds the dashboard bundle with the project's own build script; parameterless, argv only, approval |
| `workspace.file.write` | HIGH | timestamped backup, optional expected SHA-256, approval |

Path traversal, absolute paths, `.env`, keys, databases and cookies are
rejected. Writes refuse to overwrite a file that changed since it was read.

## Diagnostics and self-repair (`core/diagnostics.py`)

`GET /api/v1/diagnostics` checks the database, data-dir writability, disk space,
loopback port, critical imports, provider routes, capability freshness, Shizuku,
terminal syntax, gateway registrations, memory and the local log tail.

Repairs are an explicit allowlist, audited before/after:

* `capabilities.recheck`
* `dirs.ensure`
* `catalog.refresh`

Unknown repair ids are rejected.

## API surface

All endpoints require the normal session and CSRF protection.

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/intent/analyze` | Explain understanding; never executes |
| GET | `/api/v1/assistant/capability-model` | Unified capability descriptors with five availability states |
| POST | `/api/v1/assistant/plan` | Explain the plan for a sentence; never executes an action |
| POST | `/api/v1/assistant/inspect` | Run only the conservative read-only device probes |
| GET | `/api/v1/brain` | Project DNA, memory tiers, decisions, knowledge-graph summary, tools, OpenCode presence |
| GET | `/api/v1/brain/graph?limit=50` | Bounded, evidence-backed knowledge-graph slice |
| GET | `/api/v1/brain/search?q=...&limit=50` | Bounded lexical search over real graph nodes |
| GET | `/api/v1/terminal` | Real audit and profile list |
| GET | `/api/v1/terminal/profiles/{id}` | Preview a profile snippet |
| GET | `/api/v1/tools` | Typed tool registry with schemas and risk |
| GET | `/api/v1/diagnostics` | Real health checks |
| POST | `/api/v1/diagnostics/{id}/repair` | Allowlisted repair |

## Dashboard

New views: **مغز پروژه** (Project Brain), **ترمینال** (Terminal Intelligence),
**ابزارها** (Tool Registry), **سلامت** (Diagnostics & Self-Repair). The assistant
shows an expandable understanding card with confidence, rationale and plan, and
mission timelines record the same events.

## Knowledge graph

`core/knowledge.py` builds a deterministic, read-only graph in Core's SQLite from
allowlisted local sources (`Core/xgpt_os`, `Core/tests`, `Core/frontend/src`,
`Core/docs`, `Installer.py`, `request.py`) plus existing audit and explicit memory
evidence. Node kinds are `file`, `symbol`, `test`, `decision` and `memory`; edge
relations are `defines`, `imports`, `tests`, `informs` and `mentions`. Python is
parsed with `ast`, TypeScript/TSX with conservative regexes, and no project code
is imported or executed.

The build is bounded (600 files, 1500 symbols, 400-character snippets, 50
nodes/edges/results per response) and cached in `knowledge_nodes`,
`knowledge_edges` and `knowledge_meta` under database `user_version=8`. A bounded
fingerprint of allowlisted file paths/sizes/mtimes plus audit/memory identity is
stored alongside the snapshot; startup rebuilds only when it changes, so the
graph follows the project without an untrusted model write or a new mutating API.
Secrets,
`.env`, credentials, `.git`, `.venv`, `node_modules`, `dist`, databases, binary
and oversized files are skipped; any secret-looking value in derived text is
redacted. Search ranks only real title/path/summary/tag text with a bounded boost
from real graph neighbours and returns no invented facts. Startup builds the
snapshot off the event loop and a failure is a warning, never a startup gate.

## OpenCode / Kilo

`GET /api/v1/brain` reports whether the `opencode` binary is present. XGPT does
not shell into OpenCode and does not expose an arbitrary-shell tool. On this
Termux host the upstream Kilo CLI is a glibc aarch64 binary; `~/.kilo/bin/kilo`
is a launcher that runs it inside the installed Ubuntu PRoot
(`proot-distro login --shared-home ubuntu`). That is an external CLI convenience,
not part of the Core execution path.

## Self-audit and root-cause diagnosis

`xgpt_os/core/self_audit.py` turns runtime evidence into diagnoses instead of a
pass/fail list. It collects:

* the existing diagnostics checks (database, data dir, disk, port, imports,
  providers, capabilities, Shizuku, terminal, gateway, memory, log);
* signature counts and a redacted sample from the last 128 KB of the runtime
  log (`Traceback`, `database is locked`, `Address already in use`,
  `ModuleNotFoundError`, permission errors, connection failures, OOM/kill);
* SQLite `PRAGMA quick_check`, journal mode, database size and WAL size;
* SPA build freshness: missing assets and `index.html` older than `src/`;
* capability states, failure reasons and whether each capability was ever
  probed, plus action/tool coverage;
* missions failed or blocked in the last 24 hours with their reasons;
* process RSS/threads and file permissions for the data directory and `.env`.

Each finding carries a Persian cause, a remediation path, the exact evidence,
a confidence level, and an optional allowlisted repair. Findings are also
compiled into an ordered **upgrade plan**: allowlisted repairs are marked
automatic and low-risk, everything else is a manual step with its risk level
and, when present, the exact command from the remediation. The plan never
promises a code or configuration change the service cannot make safely. The scheduler runs the
audit shortly after startup and then every `XGPT_SELF_AUDIT_INTERVAL` seconds
(default 900). Auto-healing only applies repairs already allowed by
`SystemDiagnostics` and only when the finding marks them safe, with a one-hour
cooldown per repair; code or configuration upgrades are always reported as a
manual step.

The autonomous `project.audit` intent reuses one fresh audit pass: it returns
the check list, the root-cause findings, and the ordered plan, so asking XGPT to
audit the project never falls back to a pass/fail summary.

Endpoints:

* `GET /api/v1/selfcheck?fresh=true` — latest report or a fresh recomputation of
  runtime/provider/mission evidence. It does not run pytest/vitest; test results
  are a separate dimension and are never used to raise the score.
* `POST /api/v1/selfcheck/heal` — apply safe allowlisted repairs and re-audit.

`health_score` remains `100 − 25×critical − 10×warning`. Historical mission
failures in a rolling 24-hour `updated_at` window stay as warnings; `health_dimensions`
separates current runtime health, provider state, recent mission outcomes, and
test freshness so a historical warning cannot be mistaken for a live failure.

The dashboard exposes this under «سلامت → خودآزمایی» with the health score,
dimension strip, coverage chips, diagnosis cards, evidence details, and the
auto-heal button.

## Conversation persistence

XGPT Core owns one durable `conversation` per continuous chat. Each user message
still creates a distinct `mission` (task) with its own approvals, events, and
execution state, but every mission and message also carries a `conversation_id`.
The model receives the last 16 sanitized turns from that conversation as
untrusted reference context; the current user message is never duplicated.

Legacy SQLite files are migrated on startup: each pre-existing mission becomes
one legacy conversation, and all old messages are attached to it without loss.
Authentication sessions keep a separate `active_conversation_id`, so browser
refresh and runtime restart restore the same thread while `POST /conversations`
starts a genuinely new one. Conversations are owned by the session that first
claims them; another session cannot read, activate, or inject missions into them.

Endpoints:

* `GET /api/v1/conversations/current` — active conversation plus ordered history.
* `GET /api/v1/conversations?query=…&archived=1` — searchable, archive-aware list.
* `POST /api/v1/conversations` — explicit New Conversation; old history is kept.
* `POST /api/v1/conversations/{id}/activate` — reuse an earlier conversation.
* `PATCH /api/v1/conversations/{id}` — rename while keeping the stable ID.
* `POST /api/v1/conversations/{id}/archive` / `.../restore` — reversible archiving.
* `DELETE /api/v1/conversations/{id}?confirm=1` — explicit, confirmed deletion.
* `GET /api/v1/conversations/{id}/messages` — durable conversation history.

The mobile dashboard's conversation manager exposes all of these actions inside
the Assistant experience; approval cards also stay inside the chat. The dashboard
does not cache message bodies in browser storage; the SQLite file remains the
single source of truth.

Verbatim maintenance commands never fetch or auto-commit:

* `Xgpt backup [destination]` writes a consistency-checked SQLite copy (default:
  `data_dir/backups/`) and verifies integrity plus foreign keys before reporting.
* `Xgpt import-legacy <old.sqlite3>` imports missing missions, messages, mission
  events, approvals and memories from an older XGPT database. The source is opened
  read-only, is never modified, and authentication rows are never copied. Repeating
  the command is a no-op.

## OpenCode backend evidence

XGPT keeps OpenCode integration typed-tool-only and never shells into it. The
dashboard's «حافظهٔ پروژه» panel now reads a Core-owned snapshot from
`GET /api/v1/opencode?fresh=true`. The adapter reads the local OpenCode service
state, checks that the recorded PID belongs to an `opencode serve` process, and
probes only loopback `healthz`, `api/info`, and `api/model`. It reports version,
port, PID liveness, Basic-auth success, catalog size, the stale 41814 port, and
whether a runit service exists. It never returns the service password or any
secret-bearing field. The same snapshot is embedded in `/system` and `/brain` so
the status survives reloads without browser-local state.

On this device the verified live backend is `http://127.0.0.1:52031` with
`opencode v2.3.2`; it self-daemonizes (PPID 1) and is not supervised by runit.
The old 41814 port is deliberately reported as unreachable instead of being
presented as an active service.

## Safe Git sync from the CLI

Dashboard Git sync is **opt-in**. By default `Xgpt` never commits, pushes, or
fast-forwards anything; unreviewed work stays exactly where the user left it.
Set `XGPT_UPDATE_CHECK=1` explicitly to enable the legacy bounded sync before
opening the UI:

1. Inspect tracked and untracked changes with `--porcelain=v1 --untracked-files=all`.
2. Refuse automatic commit/push when a path looks like a credential, signing
   material, local database, or a file over 5 MB. `.gitignore` remains the first
   line of defense.
3. Commit ordinary local changes with a bounded, generated message.
4. Fetch `origin/<current branch>` (or `XGPT_UPDATE_BRANCH` when set).
5. Push local commits only when the branch is not diverged.
6. Apply a clean behind branch through the existing verified update flow, then
   open the dashboard.

Nothing prompts, and every step is logged. A protected path, failed push,
diverged branch, or failed verification never blocks the dashboard: XGPT reports
the real reason and continues with the installed code. `XGPT_UPDATE_CHECK=0`
(or leaving it unset) disables the entire startup sync. Explicit
`Xgpt update` still follows its own conservative contract and is unaffected.

Explicit `Xgpt update` keeps its original conservative contract: dirty refusal,
fetch, fast-forward merge, installer refresh, `verify`, pytest, rollback on
failure, and restart of a previously running runtime. `Xgpt update --check`
remains read-only.
