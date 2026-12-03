# XGPT Standalone Capsule (`com.xgpt.os`)

A minimal, security-bound Android app that renders the **canonical XGPT
dashboard** served by the local runtime at `http://127.0.0.1:41813`. It adds
no second backend, no second dashboard and no competing runtime: the app is a
*view* on the product that already exists in this repository.

## What it is (and is not)

| | |
|---|---|
| ✅ Does | Opens the live dashboard, survives rotation, hands external links to the system browser, shows a Persian self-healing card when the runtime is down |
| ❌ Does not | Ship its own server, bundle a second UI, store credentials, or bypass `ExecutionGateway` / `PolicyEngine` / `ApprovalManager` |

## Security boundaries

- WebView loads **only** `http://127.0.0.1:41813` (and `localhost:41813`);
  any other origin is opened in the system browser, never rendered in-app.
- File / content / universal access from the page is disabled.
- Cleartext is permitted **only** to loopback via
  `res/xml/network_security_config.xml`; every other host must use TLS.
- Mixed content is refused (`MIXED_CONTENT_NEVER_ALLOW`).
- `allowBackup=false` so the capsule never exports app data.

## Build (Termux, reproducible)

```bash
cd android && ./build_apk.sh
# → app/build/outputs/xgpt.apk   (zipaligned, v2+v3 signed, debug key)
```

The script prints `BUILD OK` and the package badging on success.

### Why a hand-rolled pipeline instead of `gradle assembleDebug`?

`dl.google.com` — the host for the Android SDK and the Android Gradle
Plugin — is unreachable from this device (verified: HTTP 404 for the
repository index, with and without a browser User-Agent). AGP therefore
cannot provision `build-tools` or `platforms` here.

The standard Gradle module files are still present
(`settings.gradle.kts`, `build.gradle.kts`, `app/build.gradle.kts`,
`gradle/wrapper/gradle-wrapper.properties`) so the project opens normally in
Android Studio on a machine with SDK access. The Termux pipeline uses the
same sources with the tools already installed:

| step | tool | input |
|---|---|---|
| resources | `aapt` | manifest, `res/`, `assets/`, `-I` the **device's own** `/system/framework/framework-res.apk` |
| compile | `javac --release 8` | `android.jar` (Robolectric `android-all`, 53k classes) |
| dex | `dx` | compiled classes |
| package | `aapt add` | `classes.dex` at the APK root |
| align | `zipalign -p 4` | — |
| sign | `apksigner` (v2+v3) | locally generated debug key (never committed) |

Inputs are external to the repository:
- `android.jar` → `$XGPT_ANDROID_SDK/platforms/android-35/android.jar`
  (default `/data/data/com.termux/files/usr/tmp/opencode/android-sdk/…`)
- `framework-res.apk` → `$XGPT_FRAMEWORK_RES` (default `/system/framework/…`)

## Install (device action — requires user approval)

```bash
# one command: build from source, install, verify the upgrade happened
python3 Installer.py --install-app

# or manually
adb install -r app/build/outputs/xgpt.apk      # or copy + `pm install`
```

`--install-app` tries three routes and stops at the first one that is
**witnessed** (the package manager's own `Success` for that command, plus a
moved `lastUpdateTime` when it is readable):

1. `pm install -r` directly — works on stock devices; on this MIUI build it
   fails with `SecurityException: MANAGE_USERS … XSpaceManagerServiceImpl`;
2. Shizuku `rish` → APK shipped as base64 to `/data/local/tmp` → `pm install`
   — **this is the route that succeeds here**;
3. `termux-open` hands the APK to the system installer (one tap).

A pre-existing install can never make a failed route look successful: the
check compares `lastUpdateTime` before/after rather than mere presence.

Installing on a device other than the one used for the recorded evidence has
**not** been verified in this session; the build, signing, package metadata,
install, upgrade and relaunch on this device were.

## Offline behaviour

When `127.0.0.1:41813` is not listening, the app shows
`assets/offline.html` — a Persian card that explains `Xgpt start`, offers a
copy button, re-probes `/api/v1/health` every 5 seconds and returns to the
dashboard automatically as soon as the runtime answers.
