# MOBILE-01 — Repository and Runtime Audit

- **Status:** PARTIALLY VERIFIED
- **Audit date:** 2026-11-22 (UTC)
- **Branch:** `arena/c621635d-xgpt`
- **Audited revision:** `029601d387b51a2367788acfb059fcdf8d869ff5`

> **Historical snapshot:** This audit describes the repository at the audited revision. A separate clean-slate scaffold was added later under `Core/`; it is not recovered Phase 09 source. See the [current status](README.md).

## Executive finding

The accessible checkout is not an existing XGPT application/runtime. At the audited baseline revision it contained one tracked file, `README.md`, whose only content was `# XGPT`. The configured GitHub remote exposes only `main` at the same initial commit. This delivery adds documentation only; it adds no application code. No frontend, backend, runtime, dashboard, API, supervisor, model router, execution gateway, tests, build system, PWA, or Android module is present in the inspected repository.

This means the requested existing architecture—including the Phase 09 runtime—cannot be verified or preserved from this checkout. The absence is verified for the repository and remote refs visible during this audit; it is **not** evidence about any unprovided local files or a different repository. No application code was created in MOBILE-01/02. Creating a new runtime or API now would violate the instruction not to introduce a second authority and to preserve the existing project.

## Scope and method

Inspected the complete working tree and tracked tree, repository instructions, Git history and remote refs, likely frontend/backend/Android manifests, executable files, running application processes, listening TCP sockets, and available local build tools. No `AGENTS.md` or other project-specific instruction file was found in the inspected parent tree. The checkout was clean before this documentation work.

## Evidence-based inventory

| Area | Finding | Status |
|---|---|---|
| Tracked source | `git ls-files` and `git ls-tree -r HEAD` list only `README.md`. | VERIFIED |
| Git history/remotes | One visible commit; checkout is shallow/grafted. `git ls-remote --heads --tags origin` returned only `refs/heads/main`, at the audited commit; no tags were returned. | VERIFIED |
| Project instructions | No `AGENTS.md`, `CONTRIBUTING*`, or `CLAUDE.md` was found. | VERIFIED |
| Frontend/dashboard | No framework files, routes, source tree, frontend assets, or dashboard code. | NOT PRESENT IN CHECKOUT |
| Backend/API | No server source, API routes, schema, authentication, origin/CSRF controls, or API documentation. | NOT PRESENT IN CHECKOUT |
| XGPT Core/supervisor | No runtime, supervisor, lifecycle script, process manager, or configuration. | NOT PRESENT IN CHECKOUT |
| Models/providers/router | No provider catalog, credentials handling, router, or fallback logic. | NOT PRESENT IN CHECKOUT |
| Execution Gateway | No implementation or policy/approval/audit path to inspect. | NOT PRESENT IN CHECKOUT |
| Phase 09 | No Phase 09 code, docs, test, tag, or history is available in this checkout. | UNVERIFIED / BLOCKED |
| PWA | No manifest, service worker, install metadata, icons, or PWA configuration. | NOT PRESENT IN CHECKOUT |
| Android | No Gradle project, Kotlin/Java source, Android manifest, Shizuku integration, or Accessibility service. | NOT PRESENT IN CHECKOUT |
| Termux:API | No Termux-side adapter, capability checks, or device integration. | NOT PRESENT IN CHECKOUT |
| Tests/build | No test files, package/build manifests, CI, or test scripts. | NOT PRESENT IN CHECKOUT |

### Complete inspected tree at the audit revision

```text
README.md
```

The repository contains no package manifest (`package.json`, Python project metadata, Gradle files, etc.) and no tracked executable. Node/npm and Python are installed in the coding sandbox, but there is no project script to run. Java, Gradle, `adb`, and `pytest` are not installed in this sandbox.

## Verified architecture map

### Current checkout — observed, not inferred

```text
README.md only

Browser/PWA       — absent
Canonical API     — absent; canonical port not defined
XGPT Core         — absent
Supervisor        — absent
Model router      — absent
Execution Gateway — absent
Device adapters   — absent
Tests/build       — absent
```

There is therefore no existing source-level architecture map, call graph, startup order, API contract, or security boundary that can be truthfully documented from this repository.

### Required target map — design constraint only, not an implementation claim

```text
Android browser / installed PWA
              |
              | one authenticated, origin-checked local API
              v
      Existing canonical API  <---- exact port/origin still unknown
              |
              v
       Existing XGPT Core  <---- policy, memory, tasks, status
         |             |
         |             +---- existing model router/providers
         v
   Core policy -> approval when required -> existing Execution Gateway
                                                   |
                                +------------------+------------------+
                                |                                     |
                       Termux-side adapter               Typed Android companion
                                                       (Android APIs / Shizuku /
                                                        optional Accessibility)
```

Every “existing” component in this target diagram comes from the requested product constraints, **not** from code found in the audited checkout. The diagram is a preservation rule for future work, not a verified map of a running system. The PWA and native companion must not create a second Core, API authority, supervisor, dashboard, or execution path.

## Runtime, startup, and port observations

- No XGPT-specific application process was found by the filtered process check.
- No startup script, service definition, supervisor config, or canonical port declaration exists in the tree.
- The coding sandbox had listeners on TCP 111 (`rpcbind.socket`), 49983 (`envd.service`), and 22 (`ssh.socket`). These are sandbox services, not XGPT listeners and not evidence about the target POCO device.
- No canonical XGPT port or owner can be established. Do not configure a new API port until the real runtime/API source is available and inspected.
- The sandbox is not the user's Termux/Ubuntu PRoot environment or phone. Device networking and Android localhost behavior remain untested.

## Security-boundary review

No browser/API/Core/Execution Gateway code exists here, so there is no implementation to security-test. In particular, origin validation, session authentication, CSRF protection, request schemas/limits/rate limits, credential handling, model-output rendering, loopback binding, and execution authorization are **unverified**, not implicitly safe. No secrets or credentials were found because no application configuration exists.

For subsequent work, preserve these boundaries:

1. The PWA is an untrusted UI client; it must not contain provider credentials or invoke Android/Termux capabilities directly.
2. The existing Core and its canonical API remain the authority after their source and interfaces are verified.
3. Every device operation remains behind Core policy, explicit approval where required, the existing Execution Gateway, an allowlisted adapter, independent verification, and audit.
4. Native Android code exposes typed capabilities only. It must not expose shell, arbitrary filesystem access, or unrestricted UI automation.
5. Termux:API commands belong to a dedicated Termux-side adapter; Ubuntu PRoot must not be assumed to have direct Android API access.

## Verification results and limitations

| Check | Actual result |
|---|---|
| Full working-tree / tracked-file inspection | One tracked file: `README.md`. |
| Remote branch/tag inspection | One visible remote branch (`main`) at the initial commit; no tags. |
| Project manifest search | No frontend, backend, PWA, test, or Android build manifests found. |
| Application process check | No matching XGPT/runtime process found. |
| Listener check | Only sandbox RPC, environment, and SSH services listed above; none identified as XGPT. |
| Automated project tests | No test suite or test command exists; not runnable. |
| PWA installability | Not testable: no web app exists. |
| API/security tests | Not testable: no API exists. |
| Android/ARM64/HyperOS build/device test | Not testable: no Android module, JDK/Gradle/SDK/adb, or target device is available here. |

## MOBILE-01 outcome and gate

MOBILE-01 is **PARTIALLY VERIFIED**: the repository/remote state and the absence of implementation are verified, but the requested runtime/Phase 09 audit is blocked because the runtime source is not present. MOBILE-03 and implementation work that depends on an existing API are blocked until the actual XGPT source is made available in this repository, or the owner explicitly changes scope to authorize a clean-slate implementation. The latter would be a different architecture decision and is not assumed here.
