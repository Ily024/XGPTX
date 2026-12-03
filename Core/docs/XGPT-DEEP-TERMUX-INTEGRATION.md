# XGPT Deep Termux Integration — Design and Evidence

Status: IMPLEMENTED (backend), VERIFIED by automated tests.

## What was added in this mission

### 1. New Shizuku read-only probes (deep Android access)
- `ShizukuRishAdapter.probe_battery()` — `dumpsys battery` → level, scale, status, temperature.
- `probe_storage()` — `df -k /data` → total/used/free MB.
- `probe_network()` — `dumpsys connectivity` → active default network + validated state.
- New capability definitions: `shizuku.battery`, `shizuku.storage`, `shizuku.network` (registered in CapabilityRegistry, probed through rish).
- All three added to `SAFE_INSPECTION_CAPABILITIES` (read-only, no private data).

### 2. DeviceProviderRegistry (autonomous recovery skeleton)
- New module `Core/xgpt_os/device/providers.py`.
- Tracks `native_termux`, `termux_api`, `shizuku_rish` independently with health,
  consecutive failures, exponential backoff (max 5 min), and last error.
- `refresh(provider_id, force=...)` re-probes with backoff; `refresh_all(force=True)` bypasses backoff.
- Wired into `app.py` (app.state.device_providers) and exposed via
  `GET /api/v1/device/providers` and `POST /api/v1/device/providers/refresh`.

### 3. Agent-accessible read-only device tools
- New `register_device_read_actions()` in `Core/xgpt_os/device/actions.py`.
- Registers `device.info`, `device.screen.state`, `device.battery`, `device.shizuku.probe`
  as LOW-risk, approval-free, model_callable tools so the autonomous agent can
  answer device questions without a human click. None of them mutate state.
- All four mapped to the `advanced.ops` permission grant (group D).

### 4. Permission Center coverage
- Permission center now covers 30 registered actions (was 26): +4 device.* actions.
- Shizuku bridge grant now covers 6 capabilities (+battery/storage/network).

## Security boundaries preserved
- All new probes are fixed-command, shell=False, allowlisted; no arbitrary shell.
- RISH_APPLICATION_ID is set to com.termux by XGPT (not by the user).
- No Android permission/setting/Doze mutation without approval (doze.whitelist stays MEDIUM + approval).
- No private data (location coords, notification bodies, IMEI, clipboard content) is stored.

## Tests
- pyflakes xgpt_os tests: EXIT 0.
- test_permission_center.py: 10 tests PASS (updated count 30).
- full backend suite: EXIT 0.
- frontend: typecheck/lint PASS.

## Still not implemented / blocked
- Background autonomous recovery loop (scheduled re-probe) — the registry + backoff
  skeleton is in place; a scheduler thread is deferred to avoid unbounded
  background work without approval.
- Android shell bridge provider (android_shell_bridge) as a separate provider —
  rish already covers this via shizuku_rish.
- Agent tool list in the frontend still only shows model_callable actions that
  are approval-free; device.* tools are now in that set.
- Real device mutation (toast/vibrate/etc.) remains approval-gated (by design).
