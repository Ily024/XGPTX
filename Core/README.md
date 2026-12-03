# XGPT OS — workspace guide

XGPT is a local-first, Persian-first assistant scaffold with a loopback-only Python API, a mobile PWA, and an optional Android companion. The implementation in this checkout was built from scratch after the original-source recovery attempt failed. **It is not recovered Phase 09 code and is not verified as a continuation of the historical XGPT runtime.** See the [source-recovery report](docs/mobile/MOBILE-SOURCE-RECOVERY-REPORT.md) and the [current mobile status](docs/mobile/README.md).

## Workspace layout

The repository root is intentionally kept to these visible project entries:

```text
request.py       Local run/status/pairing entry point
Installer.py     Prerequisite check and explicitly approved installer
AGENTS.md        Project engineering instructions loaded by OpenCode (not a runtime entry point)
Core/            Application, web, Android, docs, tests, and project configuration
```

Hidden Git metadata and the root ignore file are repository administration, not application entry points.

Within `Core/`:

- `xgpt_os/` — Python API, policy, mission lifecycle, SQLite, provider routing, and device probes.
- `frontend/` — React/TypeScript PWA, service worker, icons, and Vite configuration.
- `android-companion/` — optional Kotlin companion foundation.
- `tests/` — Python and Android manifest/capability contract tests.
- `docs/mobile/` — audit, product design, source-recovery evidence, and milestone status.
- `scripts/` — project maintenance helpers, including PWA icon generation and the opt-in Andronix/Ubuntu bootstrap.
- `pyproject.toml`, `requirements.txt`, `package.json`, and `package-lock.json` — Python and JavaScript package metadata kept beside the code they describe.

## Check and install

From the repository root:

```bash
python Installer.py --check
python Installer.py --install --add-to-path
```

The installer asks before changing project dependencies, creates/reuses `Core/.venv`, installs Python dependencies there, installs the locked npm workspace dependencies, runs the available Python and PWA checks, and installs a per-user `Xgpt` command (normally in `~/.local/bin`, or `$PREFIX/bin` in Termux). `--add-to-path` explicitly adds the command directory to POSIX shell startup files so it is found in new terminals. For a non-interactive install, pass `--install --yes --add-to-path` only when you intend to authorize both dependency changes and PATH setup. On Windows, add `%LOCALAPPDATA%\XGPT\bin` to the user PATH manually. Use `--skip-frontend` to install and verify only the Python Core.

The project installer itself does not use `sudo`, install system/Android tools, configure a model provider, connect to a phone, or build an APK. Android validation is separate.

For an Andronix/Ubuntu shell, first clone into the separate, case-sensitive `~/XGPT` path; then run the bootstrap from that checkout:

```bash
git ls-remote git@github.com:Ily024/XGPT.git HEAD
git clone --branch main git@github.com:Ily024/XGPT.git "$HOME/XGPT"
cd "$HOME/XGPT"
bash Core/scripts/bootstrap-ubuntu.sh
```

The bootstrap checks Python 3.11+, Python venv support, and Node.js 22.12+; it refuses to update a dirty checkout or touch an unrelated existing destination. If `~/XGPT` already exists and is not this checkout, choose a fresh location with `XGPT_HOME` rather than deleting or moving it. If system tools are missing, the script asks before using `apt-get`; `--system-deps` explicitly authorizes that step (which may use `sudo`). Project dependencies still require the installer prompt unless you pass `--yes`. PATH setup is also opt-in: answer its prompt or pass `--add-to-path`. `--yes` does not authorize system-package or PATH changes. The existing, differently cased `~/Xgpt` directory is not targeted by the default `~/XGPT` path on Linux. If `git ls-remote` fails, set up GitHub SSH access before cloning; never share a private key.

## Run the dashboard by typing `Xgpt`

After installation (and, if needed, opening a new terminal after `--add-to-path`):

```bash
Xgpt
```

`Xgpt` starts the local API, waits for its health check, opens the dashboard in the default browser, and prints the one-time pairing code in the terminal. It stays in the foreground so **Ctrl+C** shuts the runtime down cleanly. If the browser cannot be opened automatically, use the printed local URL. The command is idempotent: when XGPT is already running, it opens the existing dashboard instead of starting a second server.

Useful variants:

```bash
Xgpt --no-browser        # print the dashboard URL; do not open a browser
Xgpt --daemon            # run in background (acquires Termux wake-lock automatically)
Xgpt open                # open the running dashboard in Android/desktop browser
Xgpt status              # check the local API without starting it
Xgpt doctor              # comprehensive Python, venv, PATH & Termux diagnostics
Xgpt repair              # self-heal broken .venv, rebuild frontend, fix launcher paths
Xgpt pairing-code        # display (and auto-copy on Termux) active one-time pairing code
Xgpt termux info         # inspect Termux runtime, battery, Wi-Fi, and disk storage
Xgpt termux shortcuts    # install 1-tap Termux:Widget home-screen shortcuts (~/.shortcuts)
Xgpt termux boot         # install Termux:Boot auto-start script (~/.termux/boot)
Xgpt provider list       # list configured providers & presets (ollama, github, openrouter, groq)
Xgpt provider detect     # report credential env vars (names/status only, never values)
Xgpt serve               # run only the API in the foreground
Xgpt stop                # stop background runtime & release Termux wake-lock
python request.py run    # compatible root entry point
```

The API binds to loopback (`127.0.0.1:41813` by default); it is not intended to be exposed directly to a network. `pairing-code` prints a one-time secret. Keep it private and enter it only in your own XGPT UI. The API serves the built PWA from `Core/frontend/dist/` when present. Local state defaults to `~/.local/share/xgpt-os`; configure non-secret settings in `Core/.env` (start from `Core/.env.example`) or through environment variables. Provider credentials belong only in environment variables, not Git or the example file. Since v0.3.0, if `XGPT_PROVIDERS_JSON` is empty, XGPT auto-discovers providers from `GITHUB_TOKEN`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`, or a custom `XGPT_CUSTOM_PROVIDER_*` triplet; run `Xgpt provider detect` for a status-only report. No provider is active until one of those credentials is actually present. See the [v0.3.0 release notes](docs/XGPT-OS-0.3.0-RELEASE.md).

### Central model gateway and Kilo free routing

`ModelRouter` is the single central gateway: it discovers live catalogs, filters free models from metadata, scores routes by verified capabilities, and applies retries, circuit breakers, 429 cooldowns, timeouts, and verified fallback. A confirmed 401/403 marks the route `AUTH_FAILED` and keeps it out of automatic routing even after the circuit half-opens; only an explicit verification (dashboard or `POST /api/v1/models/verify`) can clear it. The dashboard's **دروازه** (Gateway) view exposes catalog, capability, circuit, and usage evidence.

Typing `/model` (or `/مدل`) in the assistant chat runs a live, local-only probe: each free configured model is pinged (`GET /models`, HTTP 200), then asked for a tiny real completion whose HTTP status and latency are measured. Only responsive free models appear, ranked by speed, verified capabilities and priority; paid and silent models are counted but never listed. The same report is available as `GET /api/v1/model` and as the **تشخیص زنده** button in the Gateway view. `/model deep` also runs the real capability probes for the top five routes.

To opt into Kilo AI Gateway free models, set `XGPT_ENABLE_KILO_FREE=1` (optionally `XGPT_KILO_MODEL`, and `KILO_API_KEY` only if you have one). Existing `XGPT_PROVIDERS_JSON` providers are preserved. See [docs/MODEL-GATEWAY.md](docs/MODEL-GATEWAY.md). Free routes may have `mayTrainOnYourPrompts: true`; never send secrets or private keys to them.

### Runtime detection and supervisor integration

`Xgpt`, `python -m xgpt_os`, `request.py`, and the runit service all share one launcher and one Uvicorn entry point (`xgpt_os/server.py`), which loads `Core/.env` in every mode. Runtime state is reconciled from the API self-report, the supervisor (runit/systemd/launchd), a validated PID artifact, and a loopback port probe; a recycled PID is never trusted or killed. `Xgpt status` / `Xgpt doctor` show state, mode, PID, uptime, and supervisor; `Xgpt stop` / `Xgpt restart` are supervisor-aware. See [docs/RUNTIME.md](docs/RUNTIME.md).

### Device capabilities and automatic repair

The Capabilities tab is evidence-based: Termux:API probes retry once and then distinguish a missing Android app (`NOT_INSTALLED`) from an app whose socket bridge is blocked by Android (`BLOCKED_BY_SYSTEM`). Shizuku `rish` failures are classified the same way, and read-only telemetry falls back to the Shizuku shell (`transport: shizuku`) when the native socket is denied by SELinux/app-domain mismatch. When Shizuku is reachable, XGPT also exposes real privileged telemetry (device model/Android version, screen wakefulness, Doze allowlist) and three typed actions: open the dashboard, bring Termux forward, and exempt the critical packages from Doze. There are no placeholder cards: an unreachable bridge is reported with a Persian reason and the exact MIUI/Shizuku steps. A bounded auto-check runs at startup, and `POST /api/v1/capabilities/{id}/remediate` is a read-only re-check that persists fresh sanitized evidence (naming `shizuku.doze.whitelist` as the required next step when the Doze allowlist is incomplete). Applying a change such as the Doze allowlist happens only through the typed `shizuku.doze.whitelist` action via the execution gateway with a one-time approval. See [docs/CAPABILITIES.md](docs/CAPABILITIES.md). Probe evidence is sanitized and persisted in Core (`probe_kind`, `transport`, `test_detail`), so the dashboard still proves native vs Shizuku after reload without storing raw shell output.

### Operating layer: intent, autopilot, terminal, tools, diagnostics

Colloquial Persian requests are classified locally (no model required) into a
reviewable plan. Autonomous intents run real probes and produce a grounded
report; anything that changes configuration or files becomes a one-use approval.
The same gateway also exposes typed workspace tools (read/list/search/git/test/
write) with path-traversal and secret filtering, a reversible Terminal
Intelligence layer with four profiles and automatic rollback, and real backend
diagnostics with an allowlisted repair set. New dashboard views: «مغز پروژه»,
«ترمینال», «ابزارها» and «سلامت». Endpoints: `/api/v1/intent/analyze`,
`/api/v1/brain`, `/api/v1/terminal`, `/api/v1/tools`, `/api/v1/diagnostics`.
See [docs/OPERATING-LAYER.md](docs/OPERATING-LAYER.md), the
[dashboard experience guide](docs/UI.md), and the
[assistant scenario evidence report](docs/ASSISTANT-SCENARIOS.md).

### Self-audit and root-cause diagnosis

The Core audits itself from real runtime evidence: diagnostics checks, runtime
log signatures, SQLite integrity, SPA build freshness, capability probes,
recent mission outcomes, process memory, and file permissions. Each finding
explains the cause and remediation in Persian, links to the evidence, and may
offer an allowlisted repair. Findings are compiled into an ordered upgrade plan
with explicit risk levels: only allowlisted repairs are automatic, everything
else is a manual step. A scheduler refreshes the report periodically and applies
only safe, rate-limited repairs; code and configuration upgrades stay explicit. See [docs/OPERATING-LAYER.md](docs/OPERATING-LAYER.md#self-audit-and-root-cause-diagnosis).

### Verifying a change

One gate covers the whole stack:

```bash
cd Core
./scripts/verify.sh
```

It stops the supervised service for exclusive database access, runs the Python
suite, then frontend typecheck, unit tests (schema + jsdom interaction tests),
and a production build, restarts the service, and finishes with a read-only
live contract smoke test. Add `--with-write` to `scripts/live_smoke.py` to also
exercise the one-use approval write flow.

### Configuring free model providers (including GitHub Models)

XGPT routes requests through configured providers with automatic fallback. Add free providers through `XGPT_PROVIDERS_JSON` — never hard-code keys. Example for GitHub Models (free tier) and OpenRouter (free models):

```bash
export XGPT_PROVIDERS_JSON='[
  {
    "id": "github-free",
    "name": "GitHub Models (free)",
    "base_url": "https://models.inference.ai.azure.com",
    "model": "gpt-4o-mini",
    "api_key_env": "GITHUB_TOKEN",
    "tasks": ["chat", "analysis", "code"],
    "cost_class": "free",
    "priority": 10
  },
  {
    "id": "openrouter-free",
    "name": "OpenRouter (free models)",
    "base_url": "https://openrouter.ai/api/v1",
    "model": "meta-llama/llama-3.1-8b-instruct:free",
    "api_key_env": "OPENROUTER_API_KEY",
    "tasks": ["chat", "analysis", "code"],
    "cost_class": "free",
    "priority": 20
  }
]'
export GITHUB_TOKEN="ghp_your_github_token_here"
export OPENROUTER_API_KEY="sk-or-your_openrouter_key_here"
```

The auto-router picks the lowest-priority configured provider that supports the requested task kind. If the first provider fails, it transparently falls back to the next. Credentials are read only from environment variables by the backend — the browser never sees them.

Verify a provider from the dashboard settings page or via `Xgpt pairing-code` + settings → providers → verify.


For PWA development, keep the API running and start Vite from `Core/` in a second terminal:

```bash
cd Core
npm run dev
```

The development server proxies API requests to the loopback API. Do not treat that development server as a production deployment.

## Tests and builds

Python checks, from `Core/`:

```bash
./.venv/bin/python -m pyflakes xgpt_os tests
./.venv/bin/python -m pytest -q
```

PWA checks, also from `Core/`:

```bash
npm run typecheck
npm test
npm run build
```

`pytest` includes contract checks for the Android manifest and Kotlin capability boundary. They are source-level checks, not an Android APK build or a real-device test.

## Current scope and limits

- The original Phase 09 source remains **unrecovered**. No claim is made that the new scaffold restores it.
- The provider registry is empty by default. A mission that needs a model will not reach a real provider until one is configured.
- On Termux, policy-gated shell execution is enabled by default (`XGPT_ENABLE_SHELL_EXEC=0` to disable): the assistant can run read-only commands in the XGPT workspace via `termux.shell.exec`, `termux.shell.classify` and `termux.shell.history`; writes and dangerous commands are denied or require a user approval through the typed execution gateway. On non-Termux hosts the shell actions are off unless explicitly enabled.
- The Core policy, approvals, and execution-gateway scaffolding exist; Termux:API device actions (toast, vibrate, TTS, notifications, torch, wake-lock, clipboard) are opt-in via `XGPT_ENABLE_TERMUX_ACTIONS=1`, together with three typed Shizuku actions (open dashboard, bring Termux forward, Doze allowlist).
- The Termux adapter covers host/storage and fixed Termux:API probes; the Shizuku adapter covers fixed `rish` telemetry and the three typed actions. Availability is verified on the target phone; PRoot behavior remains environment-dependent.
- The Android companion can inspect local Core health and report optional capability status. Shizuku is used only through fixed, typed commands (no arbitrary shell from the API or model); Accessibility is not exposed. APK packaging and physical-device behavior remain unverified.
- Available build tools in the coding environment did not include Java, Gradle, or ADB. Do not describe the Android module as built or device-tested.

## Product and recovery documents

- [Assistant scenario evidence report](docs/ASSISTANT-SCENARIOS.md)
- [Current mobile implementation status and milestone gates](docs/mobile/README.md)
- [MOBILE-01 — historical repository/runtime audit](docs/mobile/MOBILE-01-repository-audit.md)
- [MOBILE-02 — mobile UI architecture and product design](docs/mobile/MOBILE-02-mobile-product-design.md)
- [XGPT source-recovery report](docs/mobile/MOBILE-SOURCE-RECOVERY-REPORT.md)
