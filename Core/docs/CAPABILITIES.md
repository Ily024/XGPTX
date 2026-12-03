# Device Capabilities: Detection, Auto-Repair, and Honest States

XGPT reports device capabilities from **evidence**, never from the mere presence
of a package name. The Capabilities tab is backed by `CapabilityRegistry`
(`Core/xgpt_os/device/registry.py`) and the Termux/Shizuku adapters.

## What appears in the dashboard

The Capabilities tab only lists capabilities that have a **real probe** in this
runtime. Cards for a native companion, native Shizuku bridge, Accessibility
service, or notification listener were removed because no such component is
connected; showing them would be a placeholder, not a capability.

| Capability | Probe |
| --- | --- |
| `termux.runtime` | Host/runtime detection (Termux, PRoot, Linux) |
| `termux.storage` | Disk usage and shared-storage symlink |
| `termux_api.battery.read` | `termux-battery-status` |
| `termux_api.wifi.read` | `termux-wifi-connectioninfo` |
| `termux_api.audio.read` | `termux-volume` + `termux-tts-engines` |
| `termux_api.clipboard` | `termux-clipboard-get` binary presence |
| `termux_api.feedback` | Notification/toast/vibrate/torch binaries |
| `termux_api.telephony.read` | `termux-telephony-deviceinfo` (sanitized) |
| `termux_api.location.read` | `termux-location -p network -o`; coordinates are discarded, only access is recorded |
| `termux_api.camera.info` | `termux-camera-info`; camera count only |
| `termux_api.sensors.read` | `termux-sensor -l`; sensor count only |
| `termux_api.notifications.read` | `termux-notification-list`; pending count only, notification bodies are never stored |
| `termux_api.storage.read` | `termux-storage-get` binary presence; reading a file needs a URI and approval |
| `termux_api.torch.capability` | `termux-torch` binary presence; toggling needs approval |
| `termux.shizuku` | Official `rish -c id`, shell uid required |
| `shizuku.device.info` | `getprop` manufacturer/model/Android/SDK via rish |
| `shizuku.screen.state` | `dumpsys power` wakefulness/interactive via rish |
| `shizuku.doze.whitelist` | Read-only `cmd deviceidle whitelist` probe via rish; mutation only through the typed action with a one-time approval |

### One assistant-facing model

`GET /api/v1/assistant/capability-model` projects every registry row into the
same durable shape: `capability_id`, `provider`, `environment`,
`availability`, `permission_status`, `last_verified_at`, `evidence`, `error`,
`supported_actions`, `risk_level`. Only five availability values are exposed:
`AVAILABLE`, `DEGRADED`, `BLOCKED`, `UNAVAILABLE`, `UNKNOWN`. They are derived
from the real adapter state and survive a dashboard restart because the source
is SQLite, not browser state.

`POST /api/v1/assistant/inspect` and the `device.inspect` intent deliberately
use `SAFE_INSPECTION_CAPABILITIES`, not the whole registry. They never request
location coordinates, camera frames, notification text, clipboard contents or
device identifiers. «بررسی یکجای دستگاه» in the advanced panel still checks
every registered endpoint and records sanitized evidence for each one.

### Real Shizuku actions

The same card set is backed by three typed gateway actions (visible in the
dashboard's «عملیات فعال دستگاه» panel):

| Action | What it really does |
| --- | --- |
| `shizuku.dashboard.open` | `am start` opens the local dashboard with a fresh one-use handoff token |
| `shizuku.termux.foreground` | `monkey -p com.termux` brings Termux to the foreground |
| `shizuku.doze.whitelist` | `cmd deviceidle whitelist +…` exempts Termux, Termux:API, Shizuku and the XGPT app (`com.xgpt.os`) from Doze, then re-reads the list |

Actions are registered only when `rish` exists; no placeholder button is
shown otherwise. Every handler re-checks the bridge and returns a short Persian
reason when Shizuku is stopped or unauthorized.

### Operating-layer actions

Capabilities are consumed by the autonomous layer. These typed actions are
registered on the same gateway and follow the same policy:

| Action | Risk | What it really does |
| --- | --- | --- |
| `terminal.profile.preview` | LOW | Renders a profile snippet; writes nothing |
| `terminal.profile.apply` | MEDIUM | Backs up rc, validates with `zsh -n`, applies, re-tests, rolls back on failure |
| `terminal.profile.rollback` | MEDIUM | Restores the last rc backup or removes the marked block |
| `workspace.file.read` / `.list` / `code.search` / `git.status` | LOW | Bounded reads inside the project; secrets and traversal rejected |
| `workspace.test.run` | MEDIUM | Runs pytest through an argv list with a bounded timeout |
| `workspace.frontend.build` | MEDIUM | Runs the project's own `npm run build` (argv, fixed cwd) and reports exit code, duration and emitted assets; always requires approval |
| `workspace.file.write` | HIGH | Timestamped backup plus optional expected SHA-256 |

`GET /api/v1/tools` returns the live registry (schema, risk, timeout,
permissions). `GET /api/v1/diagnostics` runs real backend checks and
`POST /api/v1/diagnostics/{id}/repair` performs only the allowlisted repairs
`capabilities.recheck`, `dirs.ensure` and `catalog.refresh`. See
[OPERATING-LAYER.md](OPERATING-LAYER.md).

## States

| State | Meaning | UI |
| --- | --- | --- |
| `AVAILABLE` | A real probe succeeded. | «در دسترس» |
| `BLOCKED_BY_SYSTEM` | The app/tool exists, but Android is not answering (usually battery optimization / background freeze). | «نیازمند اجازهٔ اندروید» + «رفع خودکار» |
| `NOT_INSTALLED` | The CLI package or the Android companion app is missing. | «نصب نیست» |
| `DISCONNECTED` | A bridge (Shizuku) is not reachable. | «قطع» |
| `DEGRADED` | The command answered but the result was invalid. | «مختل» |
| `UNKNOWN` | No evidence yet. Never treated as enabled. | «نامشخص» |

## Fast, precise probing

* Termux:API probes first use a short timeout, then retry once with a longer
  timeout. Before reporting a block, XGPT runs the allowlisted
  `termux-api-start` helper once (it starts the app's KeepAliveService), then
  checks whether the **Android app** (`com.termux.api`) is installed via
  `pm list packages`.
  * App present → `BLOCKED_BY_SYSTEM` with a socket/battery remediation.
  * App absent → `NOT_INSTALLED` with an install remediation.
* When the native socket is blocked, read-only capabilities fall back to the
  **Shizuku shell** (`dumpsys battery`, `cmd wifi status`,
  `cmd media_session volume --get`, `dumpsys telephony.registry`). Results are
  parsed into a small schema and labeled `probe_kind: shizuku-fallback` plus
  `transport: shizuku`; the UI shows the durable probe path after reload.
* Shizuku probes classify `rish` failures:
  * `uid=2000(shell)` → `AVAILABLE`.
  * “Request timeout / battery optimization” → `BLOCKED_BY_SYSTEM`.
  * “service is not running” → `DISCONNECTED`.
* The capability model exposes `runtime_environment` (`NATIVE_TERMUX`,
  `UBUNTU_PROOT`, `OTHER`, `UNKNOWN`) from the probe's own evidence. Installed,
  connected, native-bridge, PRoot-bridge, read, and mutation facts stay separate;
  a PASS in one environment is never relabelled as a PASS in the other.
* In Ubuntu/PRoot, the official `rish` launcher mistakes a read-only (mode 0400)
  DEX for writable and aborts. XGPT detects that false positive and invokes the
  same fixed Shizuku shell loader via `/system/bin/app_process`; no arbitrary
  shell or host-side command service is introduced.
* `termux.runtime` records the same canonical environment values; the assistant
  report translates them to Persian labels, and Shizuku telemetry inherits the
  bridge's measured environment instead of being mislabelled `UNKNOWN`.
* The assistant's typed shell panel follows the host default in
  `config.py`: `termux.shell.exec` is registered automatically on a native
  Termux host and stays off elsewhere unless `XGPT_ENABLE_SHELL_EXEC=1` is
  set; `XGPT_ENABLE_SHELL_EXEC=0` disables it everywhere. When disabled, the
  dashboard says so and does not issue commands; it never silently changes
  the policy setting.
* A bounded auto-check runs at runtime startup (non-blocking), so the tab
  shows live evidence instead of stale `UNKNOWN`.
* Core persists sanitized probe evidence at the adapter boundary. `capability_checks`
  stores `probe_kind`, `transport`, and bounded `evidence_json`; `GET /api/v1/capabilities`
  returns them as `test_detail` after refresh or restart. Raw `dumpsys`/`rish`
  text, commands, executable paths, unknown fields, and device identifiers are
  never written to SQLite.

### Why the native socket can stay blocked

On Android 11+ the result socket is protected by SELinux. Termux and
Termux:API can share a Linux UID while their **processes run in different app
domains** when their `targetSdkVersion` differ, e.g. on this device:

```
com.termux      u:r:untrusted_app_25:s0:c512,c768
com.termux.api  u:r:untrusted_app_27:s0:c73,c257,c512,c768
termux-api      u:r:untrusted_app_25:s0:c512,c768   (socket creator)
```

The app receives the broadcast and then `LocalSocketImpl.connectLocal` fails
with `EACCES` because `untrusted_app_27` may not `connectto` a socket owned by
`untrusted_app_25`; the extra categories also differ. Battery whitelisting and
Doze exemptions cannot change this. The durable fixes are a Termux/Termux:API
pair built with matching target SDKs, or the Shizuku transport implemented
here. XGPT therefore reports the truth and uses Shizuku whenever its server is
reachable.


## Read-only re-check

`POST /api/v1/capabilities/{id}/remediate` (authenticated, audited) is now a
read-only re-check:

1. Re-probes the capability.
2. Persists the new sanitized evidence with its probe kind and transport.
3. When the probe proves the Doze allowlist is incomplete, the evidence names
   `shizuku.doze.whitelist` as the required next step.

The endpoint never changes a device setting. The dashboard exposes the mutation
as **«رفع خودکار»**, which creates a one-time approval for the typed
`shizuku.doze.whitelist` action; nothing runs until the owner approves it. No
arbitrary shell is exposed.

When Shizuku’s server is not running, Android does not let an ordinary app
start it (no root, no ADB). Open Shizuku once and tap **Start**, and enable
**Start on boot** so the privileged bridge survives reboots. On MIUI/HyperOS
also set both **Termux** and **Shizuku** to **No restrictions** and enable
**Autostart**; the standard Doze allowlist alone is not always enough. After
that, XGPT’s startup auto-check and fallback probes recover automatically.

If `rish` itself is missing, copy `rish` and `rish_shizuku.dex` from the
Shizuku app into `$PREFIX/bin` (or set `XGPT_RISH`). If authorization was
revoked, open Shizuku and approve the shell request for Termux. The dashboard
shows these three cases separately (`NOT_INSTALLED`, `DISCONNECTED`,
`BLOCKED_BY_SYSTEM`) instead of a generic failure.

## Why some capabilities still need one Android action

Android does not let an app grant itself battery-optimization exemption or start
a privileged Shizuku server. When `BLOCKED_BY_SYSTEM` persists:

* Shizuku’s server must be started once (wireless debugging / ADB / root).
* Termux and Termux:API should be exempted from battery optimization.

Once either becomes reachable, XGPT’s next read-only check reports the missing
packages. Applying the whitelist is a typed action that needs an explicit,
one-time approval; after it runs, a fresh probe must prove the blocked
capabilities are `AVAILABLE` before success is claimed.

Useful one-time commands (run on a PC with USB debugging, or after enabling
wireless debugging):

```sh
adb shell dumpsys deviceidle whitelist +com.termux
adb shell dumpsys deviceidle whitelist +com.termux.api
adb shell dumpsys deviceidle whitelist +moe.shizuku.privileged.api
```

## Safety

* Probes are fixed commands inside `$PREFIX/bin`, `shell=False`, with a scrubbed
  environment and strict timeouts.
* Clipboard contents are never read automatically.
* Telephony probes strip unique identifiers (IMEI/device IDs).
* Re-checks and approved mutations are written to the audit log.
* Direct Doze mutations outside `ExecutionGateway` are not exposed.

## XGPT Permission Center

Alongside the OS capability registry, XGPT now keeps the *user's own* answer to
"may XGPT use this group of capabilities at all?" in
`{data_dir}/permissions.json` (mode 0600, atomic write, no DB schema migration).
Four revocable grant groups cover the device capabilities. The owner's own
records (conversations, provider configuration, consent, mission lifecycle)
are typed, audited actions outside those groups, so revoking a capability
never locks the owner out of their own data:

| Group | Grant id | Requires | Actions |
| --- | --- | --- | --- |
| A | `termux.base` | none | (capability only) |
| B | `shizuku.bridge` | Shizuku bridge | `shizuku.dashboard.open`, `shizuku.doze.whitelist`, `shizuku.termux.foreground` |
| C | `device.readout` | termux-api | `termux.toast`, `termux.vibrate`, `termux.tts.speak`, `termux.notification`, `termux.clipboard.set/get` |
| D | `advanced.ops` | shell/workspace/memory | `termux.shell.*`, `termux.torch`, `termux.wake_lock`, `terminal.profile.*`, `workspace.*`, `memory.*` |

Three authorities are always shown separately and never merged:
OS answer (`os_status`, from a real probe), XGPT grant (`state`), and the
per-operation approval (unchanged in the policy engine). A grant can never
downgrade an Operation Approval. OS revocation is reported as `OS_REVOKED`
while `state` stays `GRANTED`.

Onboarding is recorded once (`onboarding_completed` + timestamp, idempotent) and
never re-asked. Only an explicit `DENIED`/`REVOKED` blocks an action (Persian
`PolicyDenied` reason, `permission_revoked` audit row); `NOT_REQUESTED` does not
block, so the device tab keeps working before onboarding is finished.

Endpoints: `GET /api/v1/permissions`, `POST /api/v1/permissions/{id}/grant|deny|revoke`,
`POST /api/v1/permissions/onboarding/complete`. `GET /api/v1/actions` now exposes
`parameters` for all 26 actions so the dashboard renders one schema-driven input
form instead of 14 always-failing buttons.

See Core/docs/XGPT-PERMISSION-CENTER.md for the full design and evidence.
