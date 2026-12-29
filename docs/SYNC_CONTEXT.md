# Sync Context (Live Single Source of Truth)

## Current State

- **Version**: `v0.6.0` (Python 3.11+, stdlib-first core with zero mandatory third-party runtime dependencies).
- **Subpackages (7, strictly isolated)**: `budget`, `structured`, `safety`, `batch`, `media`, `evals`, `prompts`.
- **Verification Baseline**: offline `pytest` (`--cov=agentkit --cov-fail-under=90`, including AST governance in `tests/test_architecture_health.py`), `mypy --strict`, `ruff check`, and CI wheel `--no-deps` smoke check.

## Locked Architectural Decisions

- **Stdlib-First Core + Lazy Extras (`ADR-001`)**: `src/agentkit/` uses Python 3.11+ stdlib + `sqlite3` WAL only; optional extras (`tiktoken`, `pydantic`, `tzdata`) are lazily imported inside functions.
- **PEP 544 Horizontal Isolation**: zero cross-subpackage imports across all 7 subpackages; host apps compose modules via thin glue and `Protocol` interfaces.
- **SQLite WAL + Pluggable Store Protocols**: durable in-process persistence (`QuotaLedger`, `ActorQuotaStore`, `CheckpointStore`, `MediaCacheStore`) with swap-ready protocols for external stores.
- **Dual Consumption**: installable via `pip`/`uv` or selectively copied via `tools/vendor.py` (`VENDOR_MANIFEST.json` with SHA-256 checksums).
- **Public Distribution Brand (`ADR-005`)**: future PyPI publication uses `wenna-agentkit` while keeping the `agentkit` Python package intact.
- **Spec-Oriented Documentation (`ADR-006`)**: executable `specs/*.md`, crisp `docs/SYNC_CONTEXT.md`, and archived `.agents/prompts/` prevent agent context drift.

## Wave Checklist

- [x] **Wave 1 — `agentkit.budget`** (`v0.1.0`): pre-flight estimation, SQLite WAL ledger, EWMA calibration, `CircuitBreaker`, `BudgetRouter`, `GeminiRESTProvider`
- [x] **Wave 2A — `agentkit.structured`** (`v0.1.0`): `extract_json`, `PipeTableSerializer`, immutable normalizers, `DefaultPayloadMerger`, `StructuredPipeline`, `PydanticVerifier`
- [x] **Wave 2B — `agentkit.batch`** (`v0.1.0`): `RunFingerprint`, `BatchRunner`, `SQLiteCheckpointStore`, `FlightRecorder`, `FileTraceStore`
- [x] **Wave 2C — `agentkit.media`** (`v0.1.0`): streaming SHA-256 discovery, `MediaPreIndexer`, `SQLiteMediaCacheStore`, `AtomicJsonMediaCacheStore`
- [x] **Wave 3 — `agentkit.evals`** (`v0.1.0`): `DualLayerEvaluator`, event-sourced `UsageReportBuilder`, Markdown renderers
- [x] **Phase 4 — Closeout `v0.1.0`**: `tools/vendor.py` (`VENDOR_MANIFEST.json`), `examples/simulate_routing.py`, initial `README.md`
- [x] **Wave 4A — AST Architecture Health & Governance**: `tests/test_architecture_health.py`, `.agents/` profiles, DRY docs
- [x] **Wave 4B — `v0.2.0` Live-Agent Capabilities**: `modality_priorities`, `_QuotaPacer`, `TimeoutExecutor`, `RingBufferJsonlTraceStore`, 60s peak metrics + mock filter, `prune_directory_lru`
- [x] **Wave 5 — `v0.3.0` Adapters, Safety & CI Parity**: `strip_thinking_blocks`, `OpenAICompatibleRESTProvider`, GitHub Actions CI, `.gitattributes`, `.editorconfig`
- [x] **Wave 6A–6C — `v0.4.0` Multi-Tenant Quotas, Safety & Dialogue**: `ActorQuotaGuard`/`GuardedBudgetRouter`, `quota_group_id`, inline base64 media, `agentkit.safety` (`InputGuard` + checksum redactors), `ConversationalDraftEngine` + `IntentRouter`, `--cov-fail-under=90`
- [x] **Wave 07 — Spec-Oriented Docs, `specs/`, `SYNC_CONTEXT`, & OSS Governance**: `specs/000`–`004`, `docs/SYNC_CONTEXT.md`, `docs/ARCHITECTURE_DECISIONS.md`, `.agents/` & `AGENTS.md` alignment, `LICENSE`, `CITATION.cff`
- [x] **Wave 08A — `v0.5.0` Specs, `agentkit.safety.code`, & Fence Strippers**: updated `specs/001`–`003`, added `CodeAndEnvRedactor` / `sanitize_for_cloud` (`safety/code.py`), and `strip_thinking_and_fences` / `strip_thinking_and_outer_fences` (`structured/extractor.py`)
- [x] **Wave 08B — `LlamaServerClient`, `RetrySamplingPolicy`, & OpenAI-Compat Enhancements**: added `retry.py`, stdlib-first `providers/llama_server.py` (`HttpResponse`/`HttpTransport` with duck-typed `httpx.Client` & default `urllib` support), and `cache_prompt`/`seed`/`stop`, `timings.cache_n` fallback, and single 400/422 `response_format` retry in `OpenAICompatibleRESTProvider`
- [x] **Wave 08C — `TieredBudgetRouter` + `v0.5.0` Bump & Docs Sync**: added `budget/tiered.py` (`TieredBudgetRouter`, `TierLaneConfig`, `PromptSanitizer`, `SanitizationDecision`, `TieredCallResult`) with strict per-tier isolation over shared `QuotaLedger` and fail-closed sanitization, and bumped `agentkit` to `v0.5.0`
- [x] **Wave 08D — Pre-Release Hardening `v0.5.0`**: verified `v0.4.0` backwards compatibility and `fallback_on_response_format_error=False` default, hardened `LlamaServerClient` against `api_key` echoing in error messages, added `v0.5.0` edge-case/composition/vendoring smoke tests, updated `.agents/EXECUTOR.md` wheel-build note, and passed full verification gate
- [x] **Wave 09 — `v0.5.1` Patch Release**: fixed `httpx.Client` vs. `HttpTransport` detection via `inspect.signature` (`_is_native_transport`), added exception class prefix in `_safe_request` errors, shipped PEP 561 `src/agentkit/py.typed` and PEP 639 `license = "MIT"` (`setuptools>=77.0`)
- [x] **Wave 10A — `agentkit.prompts` (7th Subpackage), Spec 005 & ADR-007**: added isolated stdlib-only `agentkit.prompts` (`models`, `protocols`, `registry`, `router`, `compiler`), `specs/005-prompts-spec.md`, `ADR-007`, vendoring/AST/CI updates, and offline unit tests
- [x] **Wave 10B — Pre-Release Hardening, E2E Composition Tests & `v0.6.0` Bump**: hardened `PromptCompiler` cache lookup key against unversioned `overwrite=True` updates (`persona.role`, active `skill.instructions`, unselected `skill.summary`), added E2E `prompts -> safety -> budget -> batch` composition tests, updated docs/metadata, and bumped `agentkit` to `v0.6.0`
- [x] **Wave 10C — Cloudflare AI Gateway Helper & `SKILL.md` Bundles / `ScopedPromptRegistry`**: added stdlib anti-SSRF `agentkit.budget.providers.cloudflare` (`CloudflareGatewayConfig`, `resolve_cf_gateway_url`, `is_cf_gateway_url`, `cf_gateway_headers_for_url`, `make_cf_gateway_opener`) and `SKILL.md` `name`/`description` aliases, `load_skill_bundles`, and `ScopedPromptRegistry` in `agentkit.prompts.registry`
