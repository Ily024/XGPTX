# XGPT Model Gateway (v0.4)

The central gateway extends the existing `ModelRouter` — there is no second
router, supervisor, or dashboard. Missions, the API, and future agents call
`app.state.model_router.run(...)`.

## What it does

- **Live discovery**: `GET {base_url}/models` per provider. Only models whose
  live metadata marks them free (`isFree === true`, or absent `isFree` plus zero
  prompt *and* completion pricing) are auto-routed from a gateway catalog. A
  provider may expose a large catalog yet contribute zero free routes when the
  catalog has no authoritative price fields, when the catalog request fails, or
  when the configured key is rejected; the dashboard now shows separate
  `catalog_models`, `catalog_free_count`, `routes_added` and coarse error
  evidence so those causes are not confused.
- **Capability registry**: context window, output budget, modalities, tool and
  JSON support come from provider metadata. Quality claims (inference, Persian,
  JSON, code, tools) are stored only after a real probe succeeds.
- **Task routing**: deterministic scoring by task, language, verified evidence,
  health, latency, failures, and privacy. Models that failed a capability are
  demoted; audio-only and non-text routes are excluded from text tasks.
- **Resilience**: bounded exponential backoff with jitter, per-model circuit
  breaker, 429 cooldown with `Retry-After`, timeout handling, cancellation, and
  verified fallback across up to five candidate routes.
- **Safety**: normalized errors never include bodies, headers, or keys; secrets
  are redacted before text reaches a model or a log. `401/403` is surfaced as an
  auth failure (route marked `AUTH_FAILED`) and is never silently hidden. The
  route is excluded from automatic routing after recovery too; an explicit
  verification is required to trust it again.
- **Accounting**: per-route requests, successes, failures, tokens, latency, and
  last error in memory and SQLite (`model_usage`, `model_probes`).

## Kilo integration

```dotenv
XGPT_ENABLE_KILO_FREE=1
XGPT_KILO_MODEL=kilo-auto/free   # optional seed model
# KILO_API_KEY=...               # optional for free models
```

Base URL: `https://ai-gateway.kilo.ai/api/v1`.

Kilo is appended to any explicit `XGPT_PROVIDERS_JSON` registry; existing
providers are preserved. `kilo-auto/free` is a routing alias that may select a
reasoning-heavy upstream model; the gateway falls back when a model spends its
whole output budget on reasoning and returns empty content.

> **Privacy**: Kilo free catalog entries may set `mayTrainOnYourPrompts: true`.
> The UI marks these routes and the gateway redacts environment secrets before
> sending context. Do not send credentials or private keys to free models.

## Unorouter integration

```dotenv
# Enter this key in the Models tab; XGPT stores it in the private 0600 credential file.
UNOROUTER_API_KEY=...
XGPT_UNOROUTER_MODEL=nemotron-3.5-lightning-30b-a3b:free   # optional seed override
```

Base URL: `https://api.unorouter.com/v1` (the chat path is
`/v1/chat/completions`; only the base URL is stored). Authentication uses the
standard `Authorization: Bearer` header for inference only. Free discovery uses
the public `https://api.unorouter.com/api/pricing/catalog` endpoint **without**
sending the key, and accepts a model only when `is_free === true`,
`online === true`, `chat === true`, and `openai` appears in
`supported_endpoint_types`. A `:free` suffix alone is not trusted. Unorouter
free routes are rate-limited upstream (typically one request per minute per user
and model); `429` is treated as a retryable quota response and is never hidden.

### Provider-hardening fixes (2026-11-28)

- GitHub Models was retired by GitHub on 2026-07-30. It is no longer
  auto-discovered, offered as a setup template, or listed as a CLI preset. Stale
  ids in `user-providers.json` are ignored by `get_template()`, and retired ids
  or base URLs in `XGPT_PROVIDERS_JSON` are skipped by `_load_providers()`.
  Existing `.env`, credential files and stored keys are preserved; only runtime
  activation is skipped. Stored `GITHUB_TOKEN` values are left untouched.
- `check_provider()` fetches the catalog exactly once and applies the same
  payload to routes and evidence; a failed check now records bounded catalog
  evidence too. Re-adding or removing a provider clears cached catalog state so
  an old successful count can never survive a new key or deletion.
- The Models tab shows a catalog line only when a real catalog was read or a
  real catalog error was recorded. It no longer prints `0 models / 0 free` as if
  a check happened when none did.
- Coarse failure categories are rendered in the UI; raw upstream bodies, keys
  and headers are never returned by the check endpoint or shown in the dashboard.

## `/model` — live responsive-model command

Typing `/model` (or `/مدل`) in the assistant chat is handled locally by
`MissionManager._run_model_command()`; it never calls an LLM. The same live
report is available as `GET /api/v1/model` and is rendered by the dashboard's
Model Gateway panel.

For every **free, configured, enabled** route the gateway performs, in this
order: (1) a provider catalog ping (`GET /models`, HTTP 200 + model present,
cached once per provider), then (2) a tiny real completion
(`XGPT-READY`, ≤48 output tokens) whose HTTP status and latency are measured in
that run. A model is shown only when both stages succeed and the text is
non-empty and readable. Paid and unknown-priced routes are excluded *before*
any request, so the probe never creates a billable call. Rejected models are
counted but never listed.

Results are ranked by the deterministic `score_descriptor()` (verified evidence,
capabilities, privacy, provider priority, live latency), and the report shows
rank, HTTP statuses, latency/speed, capabilities, context/output budgets and
score. `/model deep` additionally runs the real capability probes (Persian,
JSON, code, tools) for the top five routes.

- `Core/xgpt_os/providers/router.py` — `ModelRouter.live_models()`
- `Core/xgpt_os/core/model_command.py` — command parsing and Persian report
- `Core/tests/test_model_command.py` — live-probe and end-to-end command tests

## Quota-safe probing (2026-12-02)

Free pools often share one daily/minute quota across every model of a provider,
so probing the whole free catalog was itself the cause of HTTP 429 loops. The
live report is now quota-safe and honest about what it did **not** probe:

1. **Ranked, capped probe budget.** Eligible free routes are sorted by
   `score_descriptor()` (verified evidence first, then family hint), and at most
   `6` routes per provider are probed in a normal report (`12` with `deep=true`).
   The remaining routes are returned in `deferred` with
   `failure_kind="probe_budget"`, `ping_kind="skipped"` and **zero network
   requests**. `excluded.deferred_probe_budget` counts them.
2. **Provider-wide 429 short-circuit.** The first real HTTP 429 from a provider
   (catalog ping or completion) stops the remaining completion probes of that
   provider for this run. Later probes are `skipped` with
   `failure_kind="rate_limited"`; they do not burn the same exhausted quota.
3. **Cooling-down routes stay visible.** A route inside a circuit cooldown is
   reported in `cooling_down` with its real `retry_after_seconds` and
   `ping_kind="skipped"`, never silently dropped and never re-probed.
4. **`/model` labels the reason.** The Persian report distinguishes HTTP 429,
   `Retry-After`, cooldown and deferred-budget rows; the dashboard renders
   cooling-down and deferred sections instead of a misleading empty list.

Evidence: `Core/tests/test_gateway.py` (probe cap, provider 429 short-circuit),
`Core/tests/test_model_command.py` (cooldown/429 labels),
`Core/frontend/src/LiveModelsList.tsx` (`CoolingDown`, `Deferred`). Full backend
suite `EXIT=0`; frontend 109 tests, lint/typecheck/build `EXIT=0` (2026-12-02).

## Provider state freshness (2026-12-02)

An `AVAILABLE` flag used to be permanent. Measured on this device: the dashboard
reported `aggregate: AVAILABLE`, "3 مسیر مدل در دسترس است" and a health score of
100 while every real chat answered 403/429, because `kilo-gateway`'s last
successful request was **38.2 hours** old and per-model probe rows kept catalog
routes green indefinitely.

`ModelRouter._reported_state()` now treats a success older than
`AVAILABLE_FRESHNESS_SECONDS` (6 hours) — or an `AVAILABLE` flag with no
recorded success at all — as `DEGRADED`, and `failure_reason` states how old the
evidence is (`آخرین پاسخ موفق این ارائهدهنده حدود 38.2 ساعت پیش بود…`). The
documented contract is unchanged: *any* usable route still keeps the provider
available; only the freshness requirement is new. A real failed request still
flips the route to `DEGRADED` immediately, so the dashboard is never more
optimistic than the last attempt.

The dashboard's `catalog.refresh` repair is the matching action: it re-reads
every provider catalog (measured: 462 Kilo, 433 OpenRouter, 281 Unorouter
models, 10 + 88 free routes added) without pretending that a catalog entry is
proof of inference.

## API

- `GET /api/v1/model` — live ranked responsive free models (`?deep=true`). A
  45-second cache protects the providers' per-minute free quota from repeated
  read-only loads; cached reports are labelled `cached=true` with their original
  `checked_at`. The Models-tab button uses `?force=true` for an explicit fresh
  probe, and key/provider/catalog changes invalidate the cache.
- `GET /api/v1/models` — providers, catalog, usage
- `GET /api/v1/gateway` — gateway snapshot
- `POST /api/v1/models/refresh` — re-read all provider catalogs
- `POST /api/v1/models/verify` — body `{route_key, deep, probe_suite}`; `deep`
  performs a real completion, `probe_suite` also probes Persian, JSON, code, tools.
  Free pools often allow one request per minute per model; the suite stops at the
  first `429` and preserves earlier verified capabilities instead of erasing them
  or claiming a capability that was never actually probed in that run. A `404`
  from a stale catalog id refreshes that provider once and then continues to the
  next verified free candidate instead of failing the whole request
- `POST /api/v1/models/{provider_id}/verify` — provider-level catalog check

All routes require an authenticated session and CSRF for mutations.

## User-supplied keys

- `POST /api/v1/models/credentials` — body
  `{"provider_id": "...", "api_key": "..."}`; stores the key in
  `XGPT_DATA_DIR/provider-credentials.json` with mode `0600` and injects it into
  the process environment. The response contains only provider state, never the
  key. Audit events record the provider id and env-variable name only.
- `DELETE /api/v1/models/credentials/{provider_id}` — removes the stored key and
  the process environment value.
- `GET /api/v1/models/templates` — curated presets (OpenRouter, Unorouter,
  Groq, OpenAI, Kilo) with only public endpoint/model/env-name metadata.
  GitHub Models is excluded because the service was retired upstream.
- `POST /api/v1/models/providers` — body `{"template_id": "...", "api_key": "..."}`;
  registers a preset at runtime, stores the key safely, and supports replacement.
- `DELETE /api/v1/models/providers/{template_id}` — removes the key and the
  runtime provider. Arbitrary base URLs are not accepted.
- `POST /api/v1/models/providers/{template_id}/check` — real bounded catalog
  request that validates the key and reports HTTP status, latency in ms, model
  count, discovered free-model count and a safe failure reason. A successful
  check refreshes that provider's catalog so free-model counts update. It never
  returns the key or a raw provider body.
- All of the above are available from the canonical Models tab; no `.env` or
  `XGPT_PROVIDERS_JSON` edit is needed for the curated presets.
- Both actions are available in the canonical dashboard's Models tab. An
  operator-provided environment variable takes precedence over a stored key on
  startup. Live model availability is never inferred from a stored key: use
  `GET /api/v1/model` to observe real HTTP 200 pings and usable responses.

## Rollback

1. `git checkout 08df407` (or `git switch checkpoint/pre-kilo-gateway` for the
   pre-upgrade working tree) and rebuild the frontend.
2. Or disable Kilo at runtime: set `XGPT_ENABLE_KILO_FREE=0`, remove
   `kilo-gateway` from `XGPT_PROVIDERS_JSON` if present, and restart the service.
3. Existing databases migrate forward only; `model_usage` / `model_probes` tables
   are additive and safe to leave in place.

A pre-upgrade diff is archived at
`/data/data/com.termux/files/usr/tmp/opencode/pre-upgrade-working-tree.diff`.
