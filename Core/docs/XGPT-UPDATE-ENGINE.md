# XGPT update engine (`Xupdate` / `Xgpt update`)

Canonical path: `Core/xgpt_os/update_engine.py`.
`Xupdate` and `Xgpt update` both delegate to `UpdateEngine.run()` through
`xgpt_os.launcher._update_dashboard()`. There is no second updater, no second
runtime and no second dashboard.

## What the old flow did (root cause)

The previous `_update_dashboard()` in `Core/xgpt_os/launcher.py`:

1. fetched via `_git_update_state()` but printed success purely from subprocess
   exit codes;
2. declared `XGPT updated successfully` without probing the live API, the
   running PID, or the HTML actually served on `127.0.0.1:41813`;
3. "restarted" a previously running runtime with a detached `Popen` using
   `stdout/stderr=DEVNULL` and printed success without any health check;
4. on any verification failure ran `git reset --hard <old>` — a destructive
   operation that can discard user work;
5. injected `--skip-frontend` when `npm` was missing and still reported a
   generic success, while `Installer.py` masked Android frontend build failures
   as "prebuilt kept".

The old baseline evidence (Installer v0.3.0, 43.9 s, frontend 32.9 s) only
proved that one installer run succeeded. It did not prove that a newer remote
commit was fetched, built, or activated.

## Canonical stages

Measured with `time.monotonic()`; progress = real completed stages / 8.
No invented percentages and no ETA.

| Stage | Status label | Action |
| --- | --- | --- |
| 1 | `CHECKING` | Resolve repo, verify git, canonical remote URL, branch, upstream, clean tree, record local HEAD |
| 2 | `FETCHING` | `git fetch --prune origin <branch>` (explicit branch), read fresh `origin/<branch>`, ahead/behind |
| 3 | `UPDATING` | `merge --ff-only` only when clean and strictly behind; block on dirty/diverged; never push or discard |
| 4 | `INSTALLING` | Verify venv + `Installer.py --install --yes --skip-frontend`; verify critical imports |
| 5 | `BUILDING` | Compare frontend paths between old/new commits; rebuild with `npm ci` + `npm run build`; validate `dist/index.html` and referenced assets |
| 6 | `VERIFYING` | `python -m xgpt_os.launcher verify` (in-process smoke test). The full backend suite is a separate QA gate and only runs with `XGPT_UPDATE_RUN_TESTS=1`; on a slow Android device the 580-test suite exceeded a 900 s update timeout and made a healthy install look failed |
| 7 | `ACTIVATING` | Probe live health/dashboard, restart through `launcher restart --daemon --no-browser` when code changed **or when the process started before the current HEAD commit** (version strings do not change on every commit), require a new PID and matching served HTML |
| 8 | final | `COMPLETED`, `UP_TO_DATE`, `BLOCKED` or `FAILED` with typed reason |

Final states are reported separately: Git sync, backend install, frontend
build, backend verify, runtime activation, dashboard served, APK status.
`UP_TO_DATE — no new GitHub commit` is used when the tree is healthy but the
remote has no newer commit; `UPDATED SUCCESSFULLY` is never printed.

## Typed failures (never collapsed to "check internet connection")

`NETWORK_FAILURE`, `GIT_AUTH_FAILURE`, `REMOTE_BRANCH_MISSING`, `WRONG_REMOTE`,
`WRONG_BRANCH`, `WRONG_UPSTREAM`, `DIRTY_TREE`, `DIVERGED_HISTORY`,
`GIT_MERGE_FAILURE`, `DEPENDENCY_FAILURE`, `IMPORT_FAILURE`, `NODE_MISSING`,
`FRONTEND_BUILD_FAILURE`, `INVALID_DIST`, `VERIFY_FAILURE`, `TEST_FAILURE`,
`API_HEALTH_FAILURE`, `STALE_DASHBOARD`, `STALE_RUNTIME`, `RESTART_REQUIRED`,
`RESTART_FAILURE`, `PERMISSION_FAILURE`, `TOOL_MISSING`, `NOT_A_REPOSITORY`.

Credentials and token-like strings are redacted from every printed line.

## Safety

No `git reset`, `git clean`, `git checkout`, `git stash`, rebase, merge of
diverged history, database mutation, deletion of user data or killing of
unrelated processes. A dirty tree is reported with the exact blocking paths and
no automatic stash/overwrite. A diverged branch is reported with both histories.

Remote identity is compared after normalisation: scheme and credentials are
dropped, `git@github.com:owner/repo` and `https://github.com/owner/repo.git`
are the same remote, and case/trailing `.git`/slash differences are ignored.
The repository was renamed `ilya024as/XGPT` → `Ily024/XGPT`; both names are
accepted so a rename never blocks an update, while a foreign URL still fails
with `WRONG_REMOTE`. Credentials in a remote URL are never printed.

Environment overrides (all optional):

- `XGPT_UPDATE_BRANCH` — expected branch (default `arena/2c1e7357-xgpt`)
- `XGPT_UPDATE_REMOTE` — expected remote URL; a comma-separated list replaces
  the built-in aliases (default: the canonical repository, including the
  pre-rename `ilya024as` name that GitHub still redirects)
- `XGPT_UPDATE_REMOTE_NAME` — remote name (default `origin`)
- `XGPT_UPDATE_NO_RESTART=1` — block instead of restarting an active runtime
- `XGPT_UPDATE_RUN_TESTS=1` — opt into the full backend suite during an update
  (default: off; run it separately as QA)
- `XGPT_UPDATE_SKIP_TESTS=1` — hard kill switch for the optional suite

## Recovery

- `BLOCKED / DIRTY_TREE`: commit or move your tracked changes, then rerun
  `Xupdate`. Nothing was stashed or overwritten.
- `BLOCKED / DIVERGED_HISTORY`: reconcile histories explicitly, then rerun.
- `FAILED / STALE_RUNTIME` or `STALE_DASHBOARD`: run `Xgpt restart` and
  `Xgpt status`; the API must report the installed version and the dashboard
  must match `Core/frontend/dist/index.html`.
- `BLOCKED / RESTART_REQUIRED`: the live process started before the current
  HEAD commit even though the version string is unchanged. Run `Xgpt restart`
  (automatic restart was disabled with `XGPT_UPDATE_NO_RESTART=1`).
- APK is never rebuilt or installed by `Xupdate`, but its status is now
  measured instead of assumed: the engine reads `versionCode` from
  `android/app/src/main/AndroidManifest.xml` and the installed value from
  `pm list packages --show-versioncode com.xgpt.os` (read-only), then reports
  `CURRENT`, `STALE`, `AHEAD`, `NOT_INSTALLED` or `UNKNOWN`. A `STALE` line
  means the Python runtime is up to date but the capsule predates `android/`.
  Rebuild and install only with explicit approval:
  `python3 Installer.py --install-app`.
