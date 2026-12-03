# Dashboard Experience: Premium, Mobile-First, Truthful

The dashboard is the visible surface of the same Core. This document describes
the interaction layer added on top of the existing API; it does not introduce a
second backend, router, or state store.

## Design principles

1. **One visual language.** A 4/8/12/16/24/32 spacing rhythm, three elevation
   levels, hairline borders, and gradients only for emphasis.
2. **Colour means state.** Green = healthy/executed, amber = approval/attention,
   red = failure, cyan = informational. No decorative colour without meaning.
3. **Motion is quiet.** 160–220 ms transitions, no decorative looping, and full
   respect for `prefers-reduced-motion`.
4. **Mobile is the baseline.** 360 px layout, ≥44 px touch targets, no horizontal
   overflow, bottom sheets instead of centred dialogs, and `safe-area-inset`
   support.
5. **Every empty state offers a next step.** A Persian reason plus a real action.
6. **No fabricated UI.** Every number, state, and badge comes from the API.

## Shell and navigation

* Desktop sidebar groups destinations into **کار روزمره** (assistant, missions),
  **سیستم** (gateway, capabilities, terminal, tools, system),
  **دانش و پروژه** (brain, project), and **تنظیمات**.
* The missions item shows the number of live/awaiting missions.
* A **Command Palette** opens with `Ctrl/⌘ + K` or the topbar search control. It
  filters navigation destinations and safe actions with the keyboard.
* The mobile bottom bar keeps four daily destinations plus **بیشتر**, which opens
  the full, searchable drawer. No destination is unreachable on a phone.
* The topbar shows the current page title on mobile and the runtime state in the
  existing connection pill.

## Tabs

A single `Tabs` component (`.segmented-tabs`) is used across the dashboard:

* `role="tablist"`, `aria-selected`, roving `tabIndex`
* arrow keys, Home, and End navigate between tabs
* each tab can show an icon and a count
* the terminal, tools, system, brain, missions, and capabilities views all use
  the same component

Contextual tab state is local to the page; the component also exposes
`usePersistedTab` for pages that want to remember a tab across reloads.

## Page upgrades

| View | What changed |
| --- | --- |
| Assistant | Copy message, jump-to-latest pill, richer understanding card, grouped composer actions, Core-owned single-flight approval card that disappears on stale/consumed/expired state |
| Missions | All / active / done tabs, free-text search, inline one-use approval, mobile detail bottom sheet |
| Gateway | Existing verified route filters kept; dense cards restyled for legibility |
| Capabilities | All / available / attention tabs, search, adapter grouping, honest evidence block |
| Brain | Overview / memory / decisions / knowledge-graph tabs; bounded graph search with real summaries and related-node ids |
| Terminal | Premium terminal window, audit metrics, profile comparison, 5-step apply contract, mobile sheets |
| Tools | Schema/example-driven JSON runner, validation, styled approval sheet, result viewer |
| System | Self-audit / checks / repair history / logs tabs, root-cause cards with evidence, health score, ordered upgrade plan with risk labels, safe auto-heal |

## Terminal Intelligence (the premium view)

* Hero with real shell, version, path, startup time, active profile, installed
  tools, and syntax errors.
* A rendered terminal window labelled **AUDIT**, showing the actual shell and
  startup measurement; the prompt is explicitly marked as a sample.
* Profile cards with accent colour, prompt sample, preview, and one-use apply.
* A quick comparison of all profiles.
* Apply confirmation lists the real contract: timestamped backup, `zsh -n`,
  marked block replacement, interactive startup test, automatic rollback.
* After execution the result is re-audited; a failed verification is reported as
  failure, never as success.

## Interaction and safety

* Destructive actions (mission deletion, tool approval, terminal apply) use the
  shared `Sheet` component, not `window.confirm`.
* Approval sheets show the action id and exact parameters before execution.
* Toast/notice messages remain the single feedback channel; errors always carry
  a Persian explanation.

## Accessibility

* Visible focus rings on every control.
* `aria-label`, `aria-current`, `aria-selected`, and `aria-modal` on navigation,
  tabs, drawers, and sheets.
* Live regions on the conversation feed.
* Reduced-motion support and dark-theme contrast tuned for AA.
* Code and paths use `dir="ltr"`; Persian copy stays RTL.

## Verification

The frontend has two test layers:

* `src/toolSchema.test.ts` — runner contract: example precedence, typed
  defaults, and rejection of arrays, primitives, and malformed JSON.
* `src/components/components.test.tsx` — jsdom interaction tests for `Tabs`
  (click, arrow/Home/End, counts), `Sheet` (Escape, backdrop, scroll lock),
  and `CommandPalette` (filtering, keyboard activation, focus, empty state).
* `src/components/a11y.test.tsx` — axe-core checks that the shared tablist,
  modal, and palette expose names, roles, and reachable actions without
  automated violations.
* `npm run lint` — ESLint with TypeScript, React Hooks, and jsx-a11y rules.

One command runs the whole gate:

```bash
cd Core
./scripts/verify.sh
```

It stops the supervised service for exclusive database access, runs the Python
suite, then typecheck, unit tests, and a production build, restarts the
service, and finishes with a live contract smoke test. `scripts/live_smoke.py`
is read-only by default; `--with-write` additionally proves the one-use
approval write flow (SHA-256 match, replay rejection, scratch-file cleanup).

The backend contract is unchanged; the full Python suite remains the authority
for capability, policy, and approval behaviour.
