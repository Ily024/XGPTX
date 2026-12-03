# XGPT mobile product — current status and milestone plan

- **Status date:** 2026-11-22 (UTC)
- **Source-recovery outcome:** original XGPT / Phase 09 source remains unrecovered.
- **Current implementation:** a new, clean-slate scaffold exists in `Core/`; it must not be represented as restored historical code.

## Important provenance note

The [MOBILE-01 audit](MOBILE-01-repository-audit.md) and [source-recovery report](MOBILE-SOURCE-RECOVERY-REPORT.md) record what was visible at their audited revisions and during the recovery attempt. Their statements that no application implementation existed describe that historical point in time. The backend, PWA, and Android foundation now in `Core/` were written afterward as a separate clean-slate implementation. They do not establish the provenance, behavior, or architecture of the claimed Phase 09 runtime. No Phase 09 source has been recovered.

## Current implementation inventory

- **Core/API:** FastAPI local service, loopback-only configuration, pairing/session protections, SQLite persistence, provider registry, policy and approval scaffolding, and mission lifecycle.
- **PWA:** Persian-first RTL React/TypeScript interface, local API client, installable manifest/icons, offline shell service worker, and Vite development proxy.
- **Android companion:** Kotlin activity, local health probe, Shizuku capability/permission status adapter, and an optional Accessibility service deliberately restricted from reading window content or performing gestures.
- **Termux:** narrow runtime detection and fixed, allowlisted `termux-*` probes (battery, Wi-Fi, audio, location verification, camera info, sensors, notification count, storage endpoint and torch capability); no caller-supplied shell command in a probe.
- **Andronix/Ubuntu bootstrap:** a separate Bash helper checks Python/Node prerequisites and asks before apt/sudo or PATH changes. It leaves an unrelated non-Git `~/Xgpt` untouched and uses a separate default `~/XGPT` checkout.
- **Desktop/Andronix/Termux launch:** the `Xgpt` command starts the loopback API, waits for health, opens the local dashboard, and prints the one-time pairing code; it stays attached so Ctrl+C stops the runtime.
- **Free model providers:** configure free providers (Kilo, OpenRouter free tier, Unorouter catalog-discovered free models, etc.) via `XGPT_PROVIDERS_JSON` environment variable with per-provider `api_key_env` and `cost_class: "free"`. GitHub Models was retired upstream on 2026-07-30. The auto-router selects the lowest-priority configured provider and falls back automatically.
- **Safety boundary:** only typed Termux/Shizuku/terminal actions are registered with the Core execution gateway; consequential actions require exact, single-use approval. Model output cannot grant permission. No unrestricted device API is exposed to the PWA.

The exact entry points, install steps, commands, and limitations are documented in the [workspace guide](../../README.md).

## Milestones

| Milestone | Scope | Current state |
|---|---|---|
| **MOBILE-01** | Audit repository, source provenance, runtime boundaries, ports, and available tools. | **Historical audit complete; source limitation still applies.** The audit was made against the initial documentation-only checkout, not the newly created scaffold. |
| **MOBILE-02** | Define mobile information architecture, Persian RTL experience, truthful status, and PWA/native/Termux boundaries. | **Design documented; partial clean-slate implementation.** This is not evidence of compatibility with the missing original application. |
| **MOBILE-03** | Implement the mobile-first PWA, manifest, icons, shell service worker, and update/offline behavior. | **Implemented in the scaffold.** Typecheck, four frontend tests, and production build are available; actual Android installability still needs device/browser validation. |
| **MOBILE-04** | Provide the canonical local API with loopback binding, pairing/session security, request limits, and truthful health/capability status. | **Implemented in the scaffold; source-level tests available.** No historical API was recovered, and physical-device integration remains unverified. |
| **MOBILE-05** | Establish the Kotlin companion foundation, user-facing permission boundaries, and local Core health check. | **Foundation implemented.** Gradle/APK build and real Android lifecycle behavior have not been verified in this environment. |
| **MOBILE-06** | Probe only explicitly supported Termux:API capabilities and report evidence/errors. | **Fixed-command probe family implemented with sanitized evidence.** Termux, PRoot, permission dialogs and physical-device behavior have not been tested on the target phone. |
| **MOBILE-07** | Use the official Shizuku API for explicit permission and binder-state reporting. | **Capability/permission adapter scaffold present.** It does not run shell commands; Shizuku server and permission flows have not been verified on a device. |
| **MOBILE-08** | Add optional Accessibility with clear consent and strict limits. | **No-op restricted service scaffold present.** It does not retrieve window content or perform gestures; Android settings/revocation behavior needs device validation. |
| **MOBILE-09** | Route any future device action through one Core policy, exact approvals, execution gateway, adapter, verification, and audit path. | **Core policy/approval gateway is wired to registered typed device actions.** Read-only inspection stays outside consequential actions; no bypass around Core is allowed. |
| **MOBILE-10** | Produce a repeatable, signed Android build and release workflow. | **Blocked / unverified.** Java, Gradle, ADB, and Android SDK were not available in the coding environment; no APK has been built. |
| **MOBILE-11** | End-to-end validation across PWA, API, approvals, adapters, recovery, security, and the target phone. | **Blocked / unverified.** No attached physical Android device was available. Contract tests are not a substitute. |
| **MOBILE-12** | Controlled self-upgrade with isolated diff, tests, human approval, known-good version, and rollback. | **Blocked / last.** Only consider after the source/provenance, authority boundaries, and device integration are independently established. |

## Invariants for future work

- Keep the Core API on loopback by default; do not expose it publicly or create a second authority.
- Model output is untrusted. It never grants permission or approves an operation.
- Unknown operations are denied. Exact, expiring, single-use approvals must be enforced by Core.
- Keep provider credentials outside Git and outside the browser.
- Report device/provider availability only after a real, bounded check; distinguish unknown, unavailable, denied, and failed states.
- Shizuku, Accessibility, and Termux remain optional. Do not add arbitrary shell, screen scraping, gesture automation, or privilege escalation.
- Do not claim APK, installability, Shizuku, Accessibility, PRoot, or physical-device validation without the corresponding build/test evidence.

## Next gates

1. Obtain and provenance-check the original source/archive if historical Phase 09 continuity is required; otherwise continue to label all work as clean-slate.
2. Install a reproducible Android toolchain and build the companion; then test install, permission grant/revocation, lifecycle, and local health checks on a real target device.
3. Validate the Termux battery probe in the actual Termux and PRoot configurations before treating it as available.
4. Only then consider narrowly scoped device actions, with explicit product approval and Core-owned policy/approval/audit enforcement.
