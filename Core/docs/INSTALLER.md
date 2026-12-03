# XGPT Installer

`Installer.py` is the only supported entry point for installing, repairing and
diagnosing an XGPT OS installation. It installs the **XGPT product** — never
OpenCode or another engineering agent.

## What it does

| Step | Effect |
| --- | --- |
| Virtual environment | Creates or self-heals `Core/.venv` with the same interpreter that runs the installer. |
| Core package & runtime | Installs `xgpt-os` editable plus the critical runtime dependencies. Termux uses the pure-Python fast path and never compiles Rust `pydantic-core`. |
| Import verification | Executes real imports in the new venv; a broken dependency fails the install instead of surfacing at runtime. |
| Development tools | Installs the ask/test toolchain used by the project gates. |
| Frontend build | `npm ci` → typecheck → test → build. On Android a toolchain failure keeps the verified prebuilt `Core/frontend/dist`. Skipped with `--skip-frontend`. |
| Launchers & metadata | Writes `Xgpt`, `xgpt`, `XGPT`, `Xupdate` into the command directory, plus `~/.config/xgpt/install.json`. |

It never uses `sudo`, never installs Android system tools, never configures a
provider key, never touches a device, and never edits shell startup files unless
`--add-to-path` is supplied.

## Commands

```sh
python Installer.py                  # interactive install (asks for approval)
python Installer.py --install --yes  # non-interactive install
python Installer.py --check          # read-only prerequisite check
python Installer.py --doctor         # read-only diagnostic report
python Installer.py --repair         # rebuild a broken venv, fix launchers, verify
python Installer.py --install-app    # build + install the standalone Android app
```

Useful flags:

- `--skip-frontend` — Python Core only (no npm work).
- `--command-dir PATH` — install launchers into `PATH` and **never rewrite
  launchers in other prefix/PATH directories**. This is the supported isolation
  switch for tests, CI and side-by-side installations.

## Isolated installation (safe acceptance test)

An isolated install proves the whole lifecycle without touching an existing
installation:

```sh
BASE="$TMPDIR/xgpt-clean-install"
mkdir -p "$BASE/home" "$BASE/prefix/bin"
# copy the repository, excluding caches, .git, .venv, node_modules and any .env
rsync -a --exclude .git --exclude Core/.venv --exclude node_modules \
  --exclude __pycache__ --exclude 'Core/.env' ./ "$BASE/repo/"
cd "$BASE/repo"
env HOME="$BASE/home" PREFIX="$BASE/prefix" PATH="$BASE/prefix/bin:$PATH" \
  python Installer.py --install --yes --skip-frontend \
  --command-dir "$BASE/prefix/bin"
```

Because `HOME` and `PREFIX` point into `$BASE`, the created `.env`, the SQLite
data directory, `install.json` and every launcher stay inside `$BASE`. Verify the
real installation is untouched by comparing `sha256sum` of the existing launchers
and `~/.config/xgpt/install.json` before and after.

## Recovery

`--repair` is the documented recovery path:

1. If `Core/.venv/bin/python` does not execute, the venv is removed and rebuilt.
2. Dependencies, imports and launchers are re-installed on the canonical path.
3. Frontend work is skipped when npm is unavailable and a verified `dist` exists.

A recovery test is simply: break the interpreter
(`ln -sfn /nonexistent/python3 Core/.venv/bin/python`), point a launcher at the
missing interpreter, then run `--repair`. The expected result is exit code 0, a
working interpreter, and launchers rewritten to the real venv.

## Honesty rules

- A step is reported as complete only after its command actually ran.
- A failed frontend build on Android keeps the existing verified bundle and says
  so; it is not reported as a fresh build.
- The installer never claims a provider, model or device capability is working;
  those are separate probed checks.
