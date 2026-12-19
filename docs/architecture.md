# Architecture

## Design Principles

1. **Zero-Framework, Stdlib-First Core**: All core subpackages depend strictly on Python 3.11+ stdlib (`sqlite3`, `dataclasses`, `enum`, `typing`, `urllib`, `zoneinfo`, `threading`, `json`). Third-party packages are opt-in extras only.
2. **Strict Module Isolation**: Each subpackage (`budget`, `structured`, `batch`, `media`, `evals`) uses intra-subpackage relative imports only, communicating externally via PEP 544 `Protocol`s. This enables selective vendoring (`tools/vendor.py`) without pulling unrelated modules.
3. **Durable Telemetry & Fail-Fast Resilience**: Quota windows, spend totals, calibration stats, in-flight reservations, and circuit breaker state persist in SQLite WAL. Fatal billing/spend-cap errors open the breaker immediately without retry storms.
4. **Offline-Testable by Design**: All routing, quota window, calibration, and breaker transitions accept an injectable `clock` and mocked `LLMProvider` with zero API token spend.

## `agentkit.budget` Boundaries

```text
                ┌─────────────────────┐
CallSpec ──────▶│    BudgetRouter     │◀─── clock() (injectable)
                │ (Admission Control) │
                └─┬────────┬────────┬─┘
                  │        │        │
      ┌───────────▼──┐ ┌───▼─────┐ ┌▼───────────────┐
      │TokenEstimator│ │ Quota   │ │ CircuitBreaker │
      │  (Protocol)  │ │ Ledger  │ │  (per-profile) │
      └──────────────┘ │(SQLite  │ └────────┬───────┘
                       │  WAL)   │          │ persists
                       └────▲────┘          │
                            └───────────────┘
```

### Key Protocols (`protocols.py`)

- `LLMProvider`: `invoke(profile, spec) -> ProviderResponse` and `classify_error(exc) -> ProviderError`.
- `TokenEstimator`: `estimate(spec, profile, calibration=None) -> TokenEstimate`.
- `QuotaLedger`: usage reads, atomic in-flight `reserve()`/`release_reservation()`, durable `record_call()`, calibration lookup, header reconciliation, circuit breaker persistence, and `prune()`.

### Error Taxonomy (`ErrorKind`)

| Kind | Trigger | Circuit Breaker Action | Retry? |
| --- | --- | --- | --- |
| `TRANSIENT_RATE_LIMIT` | RPM/TPM 429 | Keep closed (or open brief cooldown if `retry_after_sec` provided and threshold reached) | Honor `Retry-After` / backoff |
| `FATAL_QUOTA_DAILY` | Free-tier RPD/TPD exhausted | Open until profile's next daily reset (or `reset_at_utc`) | Route to fallback |
| `FATAL_SPEND_CAP` | Monthly/project spend cap 429 | Open immediately (long cooldown, default 24h) | No |
| `AUTH_ERROR` | 401 / 403 | Open immediately (manual intervention / long cooldown) | No |
| `MODEL_NOT_FOUND` | 404 retired/invalid model | Open immediately (long cooldown) | No |
| `INVALID_REQUEST` | 4xx client error (bad schema/payload, excl. 401/403/404/429) | Keep closed (do not increment `failure_count`) | No (fix request) |
| `PROVIDER_5XX` | 500 / 502 / 503 / 504 | Open after `failure_threshold` consecutive errors with exponential cooldown | Limited backoff |
| `NETWORK` | Timeout / DNS / connection reset | Open after `failure_threshold` consecutive errors with exponential cooldown | Limited backoff |

### SQLite WAL Schema (`ledger.py`)

All timestamps are stored as UTC epoch seconds (`REAL`). `PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, and `PRAGMA busy_timeout=5000` are configured on connection initialization. Writes execute under a `threading.RLock` + `BEGIN IMMEDIATE` transaction for thread- and process-safety.

Tables:
- `call_events`: append-only record of estimated vs actual tokens, cost, latency, and timestamp.
- `reservations`: TTL-expiring in-flight reservations to prevent concurrent TOCTOU over-admission.
- `calibration_stats`: materialized EWMA `input_ratio_ewma` and sorted-window `p50`/`p90` output and thinking token estimates per `(provider, model, task_type, thinking_level)`.
- `circuit_breakers`: persisted per-profile breaker state across restarts.
- `header_snapshots`: latest provider rate-limit headers (`remaining_*`, `reset_at_epoch`).

### Parameterizable Trade-Offs

| Option | Location | Values | Trade-Off |
| --- | --- | --- | --- |
| `rate_limit_policy` | `RouterConfig` | `"same_tier_fallback_then_wait"` (default), `"wait"`, `"fallback"` | Balances cost preservation (free tier) vs tail latency |
| `max_wait_seconds` | `RouterConfig` | `float` (default `30.0`) | Caps how long `WAIT` holds before escalating to fallback |
| `quota_reset_tz` | `AccountProfile` | `"UTC"` (default), `"America/Los_Angeles"`, any IANA TZ | Aligns daily counters with provider reset clocks (US-DST stdlib fallback on Windows when `tzdata` is absent) |
| `daily_window_mode` | `AccountProfile` | `"calendar_day"` (default), `"rolling_24h"` | Matches midnight-reset quotas vs rolling 24h limits |
| `header_mode` | `SQLiteQuotaLedger` | `"conservative"` (default), `"authoritative"`, `"ignore"` | Controls whether provider headers can only tighten limits, override local counts, or be ignored |
| `safety_margin` | `AccountProfile` | `0.0 < float <= 1.0` (default `0.85`) | Headroom against estimation error and clock skew |
| `reserve_on_allow` | `RouterConfig` | `bool` (default `True`) | Prevents TOCTOU over-admission across concurrent callers |
| `enable_thinking_downgrade` | `RouterConfig` | `bool` (default `True`) | Tries lower `thinking_level` before deferring/denying on cost cap |

## Security Note

API keys are never placed in URL query strings. `GeminiRESTProvider` sends credentials exclusively via the `x-goog-api-key` HTTP header.

## `agentkit.structured` Boundaries (Wave 2A)

`agentkit.structured` has zero imports from sibling subpackages (`budget`, `batch`, `media`, `evals`) and zero mandatory third-party dependencies.

### Pipeline Flow

```text
raw_text ──▶ extract_json() ──▶ Normalizer (0 tokens) ──▶ PayloadMerger (0 tokens) ──▶ Verifier (0 tokens)
                 │                                                                           │
                 └────────────────── fail ──────────────────┬────────────────────────────────┘
                                                            ▼
                                              Stateless RepairClient
                                       (current JSON/excerpt + bullet errors,
                                        thinking_level="LOW", no history)
                                                            │
                                                            └──▶ re-run Extract -> Normalize -> Merge -> Verify
```

### Key Protocols (`structured/protocols.py`)

- `Normalizer`: `normalize(payload: dict[str, Any]) -> dict[str, Any]` (immutable copy).
- `PayloadMerger`: `merge(base, delta, protected_keys=...) -> dict[str, Any]` (authoritative deterministic keys cannot be overwritten by LLM delta).
- `Verifier`: `verify(payload: Mapping[str, Any]) -> VerificationResult`.
- `RepairClient`: `repair(prompt: str, *, thinking_level: str = "LOW") -> RepairResponse` (optional adapter into `agentkit.budget` lives in caller code).

### Optional Extras

- `PydanticVerifier` lazily imports `pydantic` v2 inside `verify()` and raises a clear `ImportError` instructing users to install `agentkit[pydantic]` when absent.

## `agentkit.batch` Boundaries (Wave 2B)

`agentkit.batch` has zero imports from sibling subpackages (`budget`, `structured`, `media`, `evals`) and zero mandatory third-party dependencies.

### Execution & Durability Flow

```text
items ─▶ deduplicate ─▶ load_completed(run_fingerprint.digest)
                             │
                ┌────────────┴────────────┐
                ▼                         ▼
         resumed items             pending items
                               (grouped by cache_key,
                                1 isolated call/item)
                                          │
                                          ▼
                              ThreadPoolExecutor workers
                              each with FlightRecorder
                                    │             │
                              success             error
                                    ▼             ▼
                        FileTraceStore     FileTraceStore
                        (tmp+os.replace)   (error event)
                        SQLiteCheckpointStore
                        (WAL + BEGIN IMMEDIATE)
```

### SQLite Checkpoint Schema (`batch/checkpoint.py`)

```sql
CREATE TABLE IF NOT EXISTS checkpoints (
    run_fingerprint TEXT NOT NULL,
    item_id         TEXT NOT NULL,
    result_json     TEXT NOT NULL,
    updated_epoch   REAL NOT NULL,
    PRIMARY KEY (run_fingerprint, item_id)
);
```

### Key Protocols (`batch/protocols.py`)

- `TraceRecorder`: per-item event recording (`llm_call`, `tool_call`, `repair`, `error`, `custom`).
- `CheckpointStore`: fingerprint-scoped durable checkpointing (`load_completed`, `save_item`, `get_stored_fingerprints`, `clear`).
- `TraceStore`: durable item trace storage (`record_trace`, `load_trace`, `iter_traces`).
- `ItemProcessor[T]`: `process(item: BatchItem[T], recorder: TraceRecorder) -> Mapping[str, Any]`.

## `agentkit.media` Boundaries (Wave 2C)

`agentkit.media` has zero imports from sibling subpackages (`budget`, `structured`, `batch`, `evals`) and zero mandatory third-party dependencies.

### Key Protocols (`media/protocols.py`)

- `MediaAnalyzer`: `analyze(asset: MediaAsset) -> Mapping[str, Any]`.
- `MediaCacheStore`: `get(rel_path, sha256, *, analyzer_fingerprint)`, `put(entry)`, `list_entries()`, `prune_missing(valid_rel_paths)`.

### Cache Backends (`media/cache.py`)

- `SQLiteMediaCacheStore`: SQLite WAL with `PRIMARY KEY (rel_path, sha256, analyzer_fingerprint)`, `RLock` + `BEGIN IMMEDIATE`, and `O(1)` per-asset upsert.
- `AtomicJsonMediaCacheStore`: single JSON file persisted via `<stem>.<uuid>.tmp` + `flush()` + `os.fsync()` + `os.replace()`.
- Changing file bytes (`sha256`) or analyzer model/prompt (`analyzer_fingerprint`) automatically invalidates cache entries.

## `agentkit.evals` Boundaries (Wave 3)

`agentkit.evals` has zero imports from sibling subpackages (`budget`, `structured`, `batch`, `media`) and zero mandatory third-party dependencies.

### Evaluation & Reporting Flow

```text
EvalCase ──▶ Layer 1: DeterministicCheck[] (0 tokens)
                   │
                   ├── FAIL (short-circuit unless run_judge_on_layer1_fail=True)
                   │
                   └── PASS/WARN ──▶ Layer 2: optional RubricJudge
                                         (errors degrade to WARN)
                                                    │
                                                    ▼
                                       EvalSummary ─▶ render_evaluation_markdown()

trace JSON dir / SQLite call_events (read-only) ──▶ UsageReportBuilder
                                                           │
                                                           ▼
                                              UsageReport ─▶ render_usage_report_markdown()
```

### Key Protocols (`evals/protocols.py`)

- `DeterministicCheck`: `name: str` and `check(case: EvalCase) -> CheckResult`.
- `RubricJudge`: `judge(case: EvalCase, checks: tuple[CheckResult, ...]) -> JudgeResult`.

## `v0.2.0` Live-Agent Capabilities (Wave 4B)

- **`agentkit.budget`**: `AccountProfile.modality_priorities` (`"text"` vs `"multimodal"`), global `_QuotaPacer` via `RouterConfig.min_interval_seconds` (rolled back on `MODEL_NOT_FOUND`), and non-blocking `TimeoutExecutor` / `TimeoutResult`.
- **`agentkit.batch`**: `RingBufferJsonlTraceStore` (bounded JSONL rotating atomically to `max_lines` via `tmp + fsync + os.replace`).
- **`agentkit.evals`**: `UsageReportBuilder` sliding 60-second `peak_rpm_60s` / `peak_tpm_60s`, `projected_rpd_24h`, and `exclude_mock_models`.
- **`agentkit.media`**: pure-stdlib `prune_directory_lru()` with suffix filtering and filename/stem protection.

## `v0.3.0` Adapters, Safety & CI Parity (Wave 5)

- **`agentkit.budget.providers.OpenAICompatibleRESTProvider`**: stdlib `/chat/completions` adapter supporting OpenAI and local servers (`llama-server`, Ollama, LM Studio, vLLM) with `Authorization: Bearer` header-only auth (omitted when `api_key` is `None`/empty), `cached_tokens` / `reasoning_tokens` subtraction, and `classify_openai_error()`.
- **`agentkit.structured.strip_thinking_blocks()`**: strips closed `<think>...</think>` blocks and trailing unclosed `<think>` reasoning before JSON extraction (enabled by default in `extract_json(..., strip_thinking=True)`).

## `v0.4.0` Multi-Tenant Safety, Quotas & Dialogue (Wave 6)

- **`agentkit.budget` (`ActorQuotaGuard`, `quota_group_id`, inline multimodal)**: per-actor RPM/RPD/scope/token/budget enforcement via `SQLiteActorQuotaStore` + `PlanRegistry` + `GuardedBudgetRouter` (`DENY_ACTOR_QUOTA` never mutates provider circuit breakers); `quota_group_id` shared RPM/RPD/daily propagation; inline base64 `MediaItem` serialization (`inlineData` / `image_url` data URI) guarded by `max_inline_media_bytes`.
- **`agentkit.safety` (`InputGuard`, validated redactors)**: 0-token input size/spam/EN+PT-BR injection checks, XML closing-tag escape (`wrap_untrusted_text`), and checksum-validated PII/secret redactors (CPF, CNPJ, Luhn card, email, phone, API tokens).
- **`agentkit.structured` (`ConversationalDraftEngine`)**: bounded multi-turn structured draft collector with 0-token `IntentRouter` bypass, `history_window` compression, `max_turns` hard cap, and `protected_keys` enforcement.







