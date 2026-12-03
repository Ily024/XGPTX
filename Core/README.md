# XGPT OS — workspace guide

XGPT is a local-first, Persian-first assistant scaffold with a loopback-only Python API, a mobile PWA, and an optional Android companion. The implementation in this checkout was built from scratch after the original-source recovery attempt failed. **It is not recovered Phase 09 code and is not verified as a continuation of the historical XGPT runtime.** See the [source-recovery report](docs/mobile/MOBILE-SOURCE-RECOVERY-REPORT.md) and the [current mobile status](docs/mobile/README.md).

## Workspace layout

The repository root is intentionally kept to these visible project entries:

```text
request.py       Local run/status/pairing entry point
Installer.py     Prerequisite check and explicitly approved installer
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
git ls-remote git@github.com:ilya024as/XGPT.git HEAD
git clone --branch main git@github.com:ilya024as/XGPT.git "$HOME/XGPT"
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
Xgpt serve               # run only the API in the foreground
Xgpt stop                # stop background runtime & release Termux wake-lock
python request.py run    # compatible root entry point
```

The API binds to loopback (`127.0.0.1:41813` by default); it is not intended to be exposed directly to a network. `pairing-code` prints a one-time secret. Keep it private and enter it only in your own XGPT UI. The API serves the built PWA from `Core/frontend/dist/` when present. Local state defaults to `~/.local/share/xgpt-os`; configure non-secret settings in `Core/.env` (start from `Core/.env.example`) or through environment variables. Provider credentials belong only in environment variables, not Git or the example file. No provider is configured by default.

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
./.venv/bin/python -m ruff check xgpt_os tests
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
- The Core policy, approvals, and execution-gateway scaffolding exist, but no device actions are registered and arbitrary shell execution is not provided.
- The Termux adapter is a narrowly scoped battery probe; its availability has not been verified on the target phone or inside a PRoot environment.
- The Android companion can inspect local Core health and report optional capability status. Shizuku has no command-execution path; Accessibility does not read screen content or perform gestures. APK packaging and physical-device behavior remain unverified.
- Available build tools in the coding environment did not include Java, Gradle, or ADB. Do not describe the Android module as built or device-tested.

## Product and recovery documents

- [Current mobile implementation status and milestone gates](docs/mobile/README.md)
- [MOBILE-01 — historical repository/runtime audit](docs/mobile/MOBILE-01-repository-audit.md)
- [MOBILE-02 — mobile UI architecture and product design](docs/mobile/MOBILE-02-mobile-product-design.md)
- [XGPT source-recovery report](docs/mobile/MOBILE-SOURCE-RECOVERY-REPORT.md)
