# MOBILE-02 — Mobile UI Architecture and Product Design

- **Status:** PARTIALLY VERIFIED — the product specification is written against the requested requirements; integration with the existing application is unverified because no application source is present in the audited checkout.
- **Date:** 2026-11-22 (UTC)

> **Historical design context:** The audited checkout was empty of application source when this specification was written. A separate clean-slate scaffold was added later under `Core/`; it is not verified as a continuation of the missing Phase 09 source. See the [current status](README.md).

## 1. Product and architecture decision

The target is a hybrid product:

- **PWA:** the primary Persian-first, mobile UI and the only dashboard. It communicates with XGPT through the canonical local API after that API is found and audited.
- **XGPT Local Runtime:** remains authoritative for Core state, supervision, model routing, policy, approvals, execution, and audit. No replacement runtime or parallel API is proposed.
- **Native Android Companion:** a separate Kotlin Android application for explicitly authorized platform integrations. It exposes typed, restricted capabilities; it is not another assistant/Core and never offers arbitrary shell execution.
- **Termux-side adapter:** a separate, allowlisted adapter in the Termux host environment for supported Termux:API commands. Ubuntu PRoot access to these commands must be demonstrated rather than assumed.

The audited checkout contains none of these application components. This specification therefore defines the **desired product contract**, not a selection of frontend framework, API endpoint, port, or IPC mechanism. Those choices must be made after the real runtime is available for inspection. In particular, no new server, dashboard, supervisor, Core, or Execution Gateway is authorized by this document.

## 2. Experience principles

1. Persian is the default language and the entire application shell is RTL. English identifiers, paths, numbers, URLs, and model IDs are isolated as LTR text to prevent bidi corruption.
2. Phone-first information density: one primary task per screen, readable type, clear hierarchy, thumb-sized controls, and no desktop dashboard scaled down to a phone.
3. Status is evidence-based. “Ready”, “connected”, “available”, “permission granted”, and quota labels are shown only from real API data with source and freshness. Unknown or stale state is not shown as healthy.
4. Risk is visible before action. Approvals state what will happen, what data/device scope is involved, reversibility, and the adapter that will execute it.
5. Offline means shell-only. The UI may explain that the runtime is unreachable, but it must not imply Core, models, device capabilities, or queued actions remain available.
6. Model output and filenames are untrusted. Rendering is safe by default; no model-generated HTML is executed.

## 3. Information architecture and navigation

The seven destinations are peer, top-level routes:

1. Assistant
2. Brain
3. Models
4. Device
5. Tasks
6. Files
7. Settings

On narrow phones, do not compress seven labeled tabs into an unusable strip. Use a persistent four-destination bottom bar for **Assistant, Brain, Models, Device** and an **All sections** destination index for **Tasks, Files, Settings**. The index is a compact navigation presentation, not a nested Settings area: every destination has its own route, title, back behavior, and selected state. Provide shortcuts to Tasks from task cards/approval states and keep the All sections entry available on every screen. Validate this navigation on 320–430 CSS-pixel viewports before implementation.

### Shared application shell

- Safe-area-aware top bar with current screen title, a truthful runtime connection/error indicator, and a section index affordance.
- Main content uses a single readable column on phones; wider layouts may add a secondary panel without changing route authority.
- Bottom navigation respects Android gesture insets and the on-screen keyboard; it must not obscure input, approval buttons, or the last list item.
- Persistent global status is derived from live API state and has explicit loading, unavailable, error, and stale treatments. There is no baked-in “online” state.

## 4. Visual system

A restrained dark system is proposed for implementation; exact contrast ratios must be checked in the rendered PWA.

| Token | Proposed value | Use |
|---|---|---|
| `canvas` | `#0B0F12` | App background |
| `surface` | `#141A1F` | Cards and main panels |
| `surface-raised` | `#1B242B` | Dialogs, focused panels |
| `border` | `#2A353D` | Quiet separators |
| `text-primary` | `#F3F7F8` | Main content |
| `text-secondary` | `#A5B3BA` | Supporting copy |
| `accent-cyan` | `#54D7E6` | Focus, links, active selection |
| `accent-green` | `#76D6A5` | Verified success only |
| `warning` | `#F2BC66` | Caution / approval required |
| `danger` | `#F07878` | Failure / destructive risk |

Use a Persian-capable sans-serif; evaluate a bundled Vazirmatn font only after checking its license and offline asset impact, with platform Persian-capable sans-serif fallbacks. Use an 8 px spacing scale, 12–16 px card radii, restrained shadows, and a minimum 48 dp interactive target. Focus states must be visible. Animation is brief and nonessential, respects `prefers-reduced-motion`, and never communicates state by color alone.

Set document language/direction to Persian/RTL at the application root. Use semantic direction isolation for mixed-script values. Do not reverse icons or charts mechanically; each component's direction must be intentional.

## 5. Screen specifications

### Assistant

- Persian conversation timeline with readable message grouping, timestamps when useful, and a text-first safe renderer.
- Composer with send/cancel, file/image attachment, and voice input/output controls only when the canonical API reports support. Do not request microphone/camera access merely because the UI has an affordance; explain and request an Android permission only through the appropriate explicit companion flow.
- Current model and auto-routing state come from the API; selection is disabled or clearly unavailable when the API says so.
- Streaming has truthful connecting/streaming/complete/error/cancelled states. If a provider cannot stream, use a normal completed response, not a fake streaming animation.
- Task/action cards show Core-reported progress, approval requirement, cancellation/recovery state, and links to the relevant Task detail.
- A pending consequential action opens an explicit review surface with a plain-language summary, scope, risk, reversibility, and approve/reject controls. Approval must be a distinct user action and must pass back through Core policy and the Execution Gateway.
- History behavior, persistence, deletion, and privacy controls must be documented before storage is implemented. No secret or private response is put in web storage or a service-worker cache.

### Brain

- Project DNA/identity, memory status, Core health, runtime health, supervisor/harness status, capability summary, and verification evidence.
- Each item shows its source, last-checked time, and a clear `unknown`, `stale`, or `error` state where appropriate.
- Evidence links open records/details; the UI never synthesizes “verified” from configuration or package presence alone.

### Models

- Provider catalog and free-model discovery as returned by the existing router/catalog; no client-side provider authority.
- Auto-routing state, selected model, fallback history, rate-limit/quota information, and last refresh time.
- Credential display is status-only (for example, configured/not configured/unknown); never reveal, copy, log, or persist a credential in the browser.
- Provider errors and rate limits are actionable, specific, and do not silently imply a fallback succeeded.

### Device

- Separate capability cards for Termux:API, Shizuku, Accessibility, Android platform information, battery, and only other demonstrated APIs.
- Candidate Termux:API operations include battery, notifications, clipboard, text-to-speech, and vibration; location, camera, and microphone are shown only where supported and explicitly permitted. These are possible capabilities, not claims that they are installed or available.
- Show installation, server/process availability, authorization, permission, user consent, and successful operational verification as distinct facts.
- For each capability show risk, supported operations, required platform/permission, last check, last successful safe test, and a human-readable failure reason.
- The PWA cannot enable Android permissions or call Shizuku/Accessibility/Termux commands. Permission education and system-settings intents belong to the companion and require explicit user initiation.
- Accessibility is optional and off until the user explicitly enables it in Android Settings; include an explanation and a direct disable path. No hidden observation, sensitive-app automation, banking/payment/password/authentication actions, or unconfirmed consequential interaction.

### Tasks

- Active and completed work, pending approvals, workflow history, cancellation/recovery state, and verification results from Core.
- Distinguish queued, running, awaiting approval, failed, cancelled, recovered, and completed states. A UI timeout is not evidence that an operation stopped.
- Present action/audit details and recovery controls only if the canonical API supports them and Core authorizes them.

### Files

- Project-scoped file listing and search only through the existing authorized API.
- Show controlled operations, a before/after change preview, affected paths, backup/restore status, and explicit approval when required.
- No arbitrary filesystem browser, raw shell, or path traversal. Treat names and file contents as untrusted data.

### Settings

- Security/session state, providers, privacy/history, runtime connection, Android integrations, and update management.
- Expose revocation and disconnect controls. Explain which controls apply in the PWA versus the Android companion.
- Do not expose secrets in forms, logs, URLs, crash reports, or browser storage.

## 6. Truthful capability and status contract

This is a conceptual UI/data contract, **not an API schema or endpoint proposal**. Final field names and transport must follow the discovered Core/API conventions.

Every capability record should include the required stable ID, adapter, description, risk classification, availability, permission state, required platform, last checked time, last successful test, failure reason, and user-consent state. The requested availability values are preserved:

`AVAILABLE`, `PERMISSION_REQUIRED`, `UNAVAILABLE`, `DISABLED`, `ERROR`, `UNVERIFIED`.

Keep installation, server availability, authorization, OS permission, user consent, and operational verification separate. An installed package, granted Shizuku permission, configured setting, or advertised API is not sufficient to mark a capability `AVAILABLE`; the adapter must perform an appropriate safe test and record the evidence/time. After revocation, server death, test failure, or stale data, remove the healthy presentation promptly. Never use demo/mock capability data in production.

## 7. PWA, offline, and update behavior (design only; MOBILE-03 is not implemented)

- Manifest design: product name `XGPT`, short name `XGPT`, standalone display, a mobile viewport that respects safe areas, dark theme/background, stable start/scope, and correctly sized standard plus maskable launcher icons. Use the manifest icon/theme colors for Android's generated splash/launch surface; show no fabricated connection or permission state during startup. Final values must match the actual deployment origin and be validated in Android Chrome.
- Touch behavior: prevent accidental browser zoom on app controls without disabling user zoom globally; use a visible focus state and minimum 48 dp targets. Inputs must remain usable with Android's on-screen keyboard and system navigation gestures.
- Service worker design: cache only versioned static application-shell assets. Do not cache API responses, conversations, files, credentials, approvals, or other private/sensitive data. Do not use broad cache-first rules for dynamic routes.
- Offline shell: show a clear offline/unavailable state; do not render a cached “connected” device/runtime status or replay a sensitive action automatically.
- Updates: detect a waiting service worker and offer an explicit, understandable update/reload action. Avoid replacing an active approval or unsaved user draft without warning.
- Installation and browser-to-loopback behavior must be tested on the target Android browser; PWA installability and localhost trust cannot be claimed from this design document.

## 8. Security and trust boundaries

```text
PWA (untrusted UI; no provider keys; safe rendering)
  -> exact trusted browser origin + short-lived authenticated session
  -> one canonical loopback API (origin, schema, size, rate, CSRF controls)
  -> existing Core (policy, memory, routing, approvals, capability registry)
  -> existing Execution Gateway only
  -> typed/allowlisted Termux or Android adapter
```

- Bind the local API to loopback by default; never expose a public tunnel or unrestricted remote endpoint.
- Allow only the exact expected UI origin(s); no wildcard CORS or arbitrary browser-origin requests. Define session/CSRF mechanics only after inspecting the existing API and its browser model.
- Validate payload schemas, request sizes, and rates server-side. Administrative operations require authorization; health/capability responses must report truthful, appropriately scoped data.
- Use short-lived sessions and do not store API keys in JavaScript or `localStorage`. Do not cache sensitive API payloads.
- Render model/user/file content as escaped text or a deliberately sanitized allowlist; never inject raw model HTML or execute model-supplied URLs/scripts.
- The companion bridge must authenticate the local Core peer and expose typed operations only. IPC/transport is deliberately undecided until the existing runtime and Android integration constraints are inspected.
- Every device action follows user intent -> Core intent/policy -> approval when required -> Execution Gateway -> authorized adapter -> independent verification -> audit. Native code cannot bypass this chain.

## 9. Acceptance criteria for the design

MOBILE-02 is ready for review when:

- all seven root destinations and their responsibilities are documented;
- Persian-first RTL, mobile layout, interaction states, and dark visual tokens are specified;
- every requested status area is sourced from real API data, with truthful unknown/stale/error states;
- PWA/native/Termux responsibilities and security boundaries are explicit;
- offline behavior excludes private data and false device/runtime health;
- no framework, API, port, or IPC mechanism is falsely described as existing.

These criteria are met as a **documentation specification**. Visual implementation, accessibility instrumentation, installability, API integration, Android permission flows, and device behavior remain untested and are not claimed complete.

## 10. Review gate

Before MOBILE-03, review this product/navigation/security specification and make the actual XGPT runtime, API, supervisor, and Phase 09 source available in this branch. Then MOBILE-03 must choose the existing frontend stack and integrate with the existing canonical API rather than creating a parallel application authority. If that source cannot be supplied, explicit approval for a clean-slate architecture change is required; it is not inferred from this specification.
