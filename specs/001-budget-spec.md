# Spec 001 — `agentkit.budget`

Pre-flight token estimation, SQLite WAL quota ledger, EWMA calibration, circuit breakers, multi-profile routing, per-actor quota enforcement, and stdlib REST adapters.

## 1. Error Taxonomy & Routing Enums (`models.py`)

- `ErrorKind(StrEnum)`:
  - `TRANSIENT_RATE_LIMIT` (RPM/TPM 429; breaker stays closed until `transient_failure_threshold` or `HALF_OPEN` failure)
  - `FATAL_QUOTA_DAILY` (daily RPD/TPD exhausted; opens breaker until `reset_at_utc` or `next_daily_reset_utc`)
  - `FATAL_SPEND_CAP` (monthly/billing spend cap 429; opens breaker immediately for `spend_cap_cooldown_sec` = 24h)
  - `AUTH_ERROR` (401/403; opens breaker for `auth_error_cooldown_sec` = 6h)
  - `MODEL_NOT_FOUND` (404; opens breaker for `model_not_found_cooldown_sec` = 24h and rolls back `_QuotaPacer`)
  - `INVALID_REQUEST` (other 4xx; keeps breaker closed and does NOT increment `failure_count`)
  - `PROVIDER_5XX` (500/502/503/504; opens after `failure_threshold` with exponential backoff)
  - `NETWORK` (timeout/DNS/connection reset; opens after `failure_threshold` with exponential backoff)
- `RoutingAction(StrEnum)`: `ALLOW`, `WAIT`, `FALLBACK`, `DOWNGRADE`, `DEFER_BATCH`, `DENY`, `DENY_ACTOR_QUOTA`.
- `CircuitState(StrEnum)`: `CLOSED`, `OPEN`, `HALF_OPEN`.
- Literals: `Tier` (`"free" | "paid"`), `ThinkingLevel` (`"NONE" | "LOW" | "MEDIUM" | "HIGH"`), `DailyWindowMode` (`"rolling_24h" | "calendar_day"`), `RateLimitPolicy` (`"same_tier_fallback_then_wait" | "wait" | "fallback"`), `HeaderMode` (`"conservative" | "authoritative" | "ignore"`), `MediaKind` (`"image" | "video" | "audio" | "document"`), `Modality` (`"text" | "multimodal"`).

## 2. Core Profiles, Calls & Media (`models.py`)

- `AccountProfile`: frozen configuration for `(provider, account_id, model, tier)` with `priority`, `context_window`, `max_output_tokens`, `rpm`/`tpm`/`rpd`/`tpd`, `daily_budget_usd`/`monthly_budget_usd`, `safety_margin` (`0.0 < safety_margin <= 1.0`, default `0.85`), per-1M pricing (`input_cost_per_1m`, `output_cost_per_1m`, `cached_input_cost_per_1m`, `thinking_cost_per_1m`), capabilities (`supports_vision`, `supports_video`, `supports_thinking`, `supports_batch_api`), `quota_reset_tz`, `daily_window_mode`, `modality_priorities: Mapping[Modality, int]`, `quota_group_id: str | None`, `enabled: bool`. Helper: `priority_for(modality)`.
- `MediaItem`: multimodal descriptor (`kind`, `mime_type`, `width`, `height`, `duration_sec`, `fps`, `size_bytes`, `data_bytes`, `inline_b64`) with `to_base64()` and `encoded_size_bytes()`.
- `CallSpec`: `task_type`, `system_text`, `prompt_text`, `media_items`, `cache_prefix_chars`, `expected_output_tokens`, `thinking_level`, `requires_vision`, `requires_video`, `max_cost_usd`, `allow_batch_defer`, `allow_downgrade`, `metadata`.
- Pricing & telemetry: `compute_cost_usd(...)`, `TokenEstimate`, `RateLimitSnapshot`, `ActualUsage`, `ProviderError`, `ProviderCallError`, `ProviderResponse`, `CalibrationStats`, `UsageSnapshot`, `BreakerStatus`, `RoutingDecision`, `ActorUsageSnapshot`.

## 3. Protocols (`protocols.py`)

- `LLMProvider`: `name: str`, `invoke(profile, spec) -> ProviderResponse`, `classify_error(exc) -> ProviderError`.
- `TokenEstimator`: `estimate(spec, profile, calibration=None) -> TokenEstimate`.
- `QuotaLedger`: `get_usage()`, `reserve()`, `release_reservation()`, `record_call()`, `get_calibration()`, `reconcile_headers()`, `get_breaker()`, `save_breaker()`, `prune()`.
- `ActorQuotaStore`: `get_usage()`, `reserve()`, `release_reservation()`, `record_usage()`, `prune()`.

## 4. Token Estimation & Calibration (`estimator.py`)

- `DefaultTokenEstimator`: counts text via lazy `tiktoken` (`use_tiktoken=True`, fallback `heuristic_char4` when absent), sizes images/video/audio/documents, applies `DEFAULT_THINKING_BUDGET` (`NONE: 0, LOW: 256, MEDIUM: 1024, HIGH: 4096`) when `profile.supports_thinking`, and applies EWMA calibration (`input_ratio_ewma` clamped to `ratio_clamp=(0.5, 4.0)` plus `p50`/`p90` outputs) once `calibration.sample_count >= min_calibration_samples` (default `5`).

## 5. Durable SQLite WAL Ledger (`ledger.py`)

- `SQLiteQuotaLedger`: `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `PRAGMA busy_timeout=5000`, `RLock` + `BEGIN IMMEDIATE`.
- Tables: `call_events`, `reservations`, `calibration_stats`, `circuit_breakers`, `header_snapshots`.
- **Idempotent migration**: `_ensure_schema_migrations()` adds `quota_group_id` columns and group indexes to pre-`v0.4.0` DBs if missing.
- **Group quotas**: when `profile.quota_group_id` is set, `get_usage()` aggregates minute/day/month usage and active reservations by `quota_group_id` instead of `profile_id`.
- **Timezone resilience**: `resolve_timezone()` uses `zoneinfo.ZoneInfo` and falls back to stdlib `_USPacificTZ` (US-DST + PEP 495 `fold`) for `"America/Los_Angeles"` / `"US/Pacific"` when `tzdata` is missing on Windows. Helpers: `daily_window_start_utc()`, `next_daily_reset_utc()`, `month_window_start_utc()`.

## 6. Circuit Breaker, Router & Timeout Execution

- `CircuitBreaker` (`circuit_breaker.py`): auto-advances expired `OPEN -> HALF_OPEN` in `get_status()`; persists every state transition via `QuotaLedger.save_breaker()`.
- `BudgetRouter` (`router.py`) + `RouterConfig`:
  - Orders enabled profiles by `(profile.priority_for(modality), profile.profile_id)`.
  - Enforces global `_QuotaPacer` (`min_interval_seconds`, rolled back on `ErrorKind.MODEL_NOT_FOUND`).
  - Attempts thinking-level downgrade (`enable_thinking_downgrade`, `thinking_fallback_order`) before rejecting on `max_cost_usd` or daily/monthly USD budget.
  - Supports `reserve_on_allow=True` to prevent TOCTOU over-admission.
  - Propagates `FATAL_SPEND_CAP` across same-account or same-`quota_group_id` siblings, and `FATAL_QUOTA_DAILY` across same-`quota_group_id` siblings when `propagate_group_daily_quota=True`.
- `TimeoutExecutor` (`timeout_executor.py`): runs callables in `ThreadPoolExecutor(max_workers=1)` with wall-clock `timeout_sec`, resetting the pool (`shutdown(wait=False, cancel_futures=True)`) on timeout and invoking optional `fallback` -> `TimeoutResult[T]`.

## 7. Multi-Tenant Per-Actor Quotas (`actor_quota.py`, `actor_store.py`)

- `PlanRegistry`: maps `plan_id` to `ActorQuotaPolicy` (`unlimited`, `requests_per_minute`, `text_requests_per_day`, `multimodal_requests_per_day`, `multimodal_requests_per_scope`, `estimated_tokens_per_day`, `daily_budget_usd`, `quota_reset_tz`), with `from_mapping()` and fallback to `default_plan_id`.
- `SQLiteActorQuotaStore`: WAL tables `actor_events` and `actor_reservations` tracking per-actor RPM, modality-split RPD, `scope_id` multimodal limits, tokens, and USD spend.
- `ActorQuotaGuard` + `GuardedBudgetRouter`: enforces actor quotas **before** calling `BudgetRouter.plan_call()`.
- **Critical invariant**: when actor quota denies, `GuardedBudgetRouter` returns `RoutingAction.DENY_ACTOR_QUOTA` (`GuardedRoutingDecision`) and **never** calls or mutates provider `CircuitBreaker` state; if `BudgetRouter` subsequently returns `WAIT`/`DEFER_BATCH`/`DENY`, the actor reservation is released immediately.

## 8. Stdlib REST Providers (`providers/`)

- `GeminiRESTProvider` (`providers/gemini_rest.py`): sends credentials strictly via `x-goog-api-key` header (never in URL query strings); encodes `spec.media_items` as `inlineData` base64 parts guarded by `max_inline_media_bytes` (default 4 MiB); `classify_gemini_error()`, `parse_rate_limit_headers()`.
- `OpenAICompatibleRESTProvider` (`providers/openai_compat_rest.py`): posts to `/chat/completions`; sends `Authorization: Bearer` header only when `api_key` is non-empty (cleanly omitted for local `llama-server` / Ollama / LM Studio / vLLM); encodes `spec.media_items` as `image_url` `data:<mime>;base64,...` URIs guarded by `max_inline_media_bytes`; subtracts `cached_tokens` from `prompt_tokens` and `reasoning_tokens` from `completion_tokens`; `classify_openai_error()`.
  - **`v0.5.0` enhancements**: supports `cache_prompt`, `seed`, and `stop` via `spec.metadata`; falls back to `timings.cache_n` for cached input token accounting when `prompt_tokens_details.cached_tokens` is absent; supports an optional single retry without `response_format` on HTTP `400`/`422`.
- `LlamaServerClient` (`providers/llama_server.py`, `v0.5.0`):
  - `HttpResponse` & `HttpTransport` protocol: duck-typed transport backed by stdlib `urllib` by default and compatible with `httpx.Client` / `httpx.MockTransport` without requiring `httpx` in core.
  - Telemetry & response models: `ServerProps`, `SlotTelemetry`, `ServerLiveTelemetry`, `LlmInvocationResult`.
  - Endpoints & methods: `/health`, `/models`, `/props`, `/tokenize`, `/slots`, `/infill`, and `chat()`.
- Cloudflare AI Gateway helpers (`providers/cloudflare.py`, `v0.6.0` Wave 10C):
  - `CF_GATEWAY_HOST = "gateway.ai.cloudflare.com"`, `CF_GATEWAY_COMPAT_SCHEME = "cf-gateway://compat"`, `DEFAULT_CF_PROVIDER_SLUGS`.
  - `CloudflareGatewayConfig`: frozen config validating `account_id` and `gateway_name` against `^[A-Za-z0-9_-]{1,64}$` (anti-SSRF / anti-path-traversal), exposing `base_prefix` and `compat_url`.
  - `is_cf_gateway_url(url)`: strict case-insensitive hostname match against `CF_GATEWAY_HOST`.
  - `resolve_cf_gateway_url(config, provider_slug)`: resolves known provider aliases or validated clean relative paths (rejecting `..`, `.`, `://`, leading `/`, whitespace) onto `config.base_prefix`.
  - `cf_gateway_headers_for_url(url, config)`: returns `{"cf-aig-authorization": "Bearer <token>"}` strictly when `config` has a non-empty token AND `is_cf_gateway_url(url)` is `True`.
  - `make_cf_gateway_opener(token, *, transport=None)`: `urllib`-compatible opener using `req.add_unredirected_header("cf-aig-authorization", ...)` strictly for `CF_GATEWAY_HOST` URLs (prevents credential leakage on redirects or non-Cloudflare hosts).

## 9. Retry Sampling Policy (`retry.py`, `v0.5.0`)

- `SamplingParams`: immutable sampling parameter bundle (temperature, top-p, seed, etc.) applied across attempts.
- `RetrySamplingPolicy`: deterministic policy governing sampling parameter progression across bounded retry attempts.

## 10. Strict Tiered Budget Routing (`tiered.py`, `v0.5.0`)

- `TierLaneConfig`: per-tier configuration lane defining allowed profiles and tier-level constraints.
- `PromptSanitizer` protocol: isolated sanitization hook invoked before dispatching prompts to cloud/external tier lanes (no cross-subpackage import from `agentkit.safety`).
- `TieredBudgetRouter`: enforces strict per-tier routing over a shared `QuotaLedger`, isolating tier lanes while tracking unified quota usage.
