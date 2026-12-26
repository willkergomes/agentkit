# Repository Context Digest

Generated deterministically by `agentdev` (`context`, Tier 0).

## Recent Commits
```text
4c97cb7 docs: adopt spec-oriented documentation, specs/, SYNC_CONTEXT, and updated governance
e22768c docs: adopt spec-oriented documentation, specs/, SYNC_CONTEXT, and updated governance
b5e88ac docs: add market positioning, hybrid API strategy, and wenna-agentkit branding ADRs
bd2e1e5 feat(structured): add ConversationalDraftEngine and finalize agentkit v0.4.0
2d18865 feat(safety): add isolated agentkit.safety subpackage with InputGuard and validated PII redactors
74b60ab feat(budget): add ActorQuotaGuard, quota_group_id, and inline base64 multimodal REST support
1dba656 feat: add OpenAICompatibleRESTProvider, <think> extraction guard, CI workflow, and v0.3.0 parity
98a35aa feat: add v0.2.0 live-agent capabilities (modality routing, pacer, timeout executor, ring-buffer, peak metrics, LRU retention)
75a65b8 chore: add AST architecture health tests, .agents profiles, and DRY docs
2fd8788 chore: add selective vendoring CLI, zero-token simulation, and README sync (v0.1.0)
```

## Test Suite
- `tests/batch/test_checkpoint.py`
- `tests/batch/test_recorder.py`
- `tests/batch/test_ring_buffer.py`
- `tests/batch/test_runner.py`
- `tests/budget/test_actor_quota.py`
- `tests/budget/test_circuit_breaker.py`
- `tests/budget/test_estimator.py`
- `tests/budget/test_gemini_rest.py`
- `tests/budget/test_ledger.py`
- `tests/budget/test_live_capabilities.py`
- `tests/budget/test_openai_compat_rest.py`
- `tests/budget/test_quota_group.py`
- `tests/budget/test_router.py`
- `tests/evals/test_evaluator.py`
- `tests/evals/test_peak_metrics.py`
- `tests/evals/test_reports.py`
- `tests/evals/test_usage_report.py`
- `tests/media/test_cache.py`
- `tests/media/test_indexer.py`
- `tests/media/test_retention.py`
- `tests/safety/test_guard.py`
- `tests/safety/test_redactors.py`
- `tests/structured/test_dialogue.py`
- `tests/structured/test_extractor.py`
- `tests/structured/test_normalizers.py`
- `tests/structured/test_pipe_table.py`
- `tests/structured/test_pipeline.py`
- `tests/structured/test_pydantic_adapter.py`
- `tests/test_architecture_health.py`
- `tests/test_vendor.py`

# Repo Map (`src`)

### `src/agentkit/__init__.py`
> agentkit: zero-framework, stdlib-first AI-agent infrastructure toolkit.

### `src/agentkit/batch/__init__.py`
> agentkit.batch: BatchRunner, fingerprint checkpointing (SQLite WAL), and FlightRecorder.

### `src/agentkit/batch/checkpoint.py`
> ACID SQLite WAL fingerprint-scoped CheckpointStore (Lesson 6).
- `class FingerprintMismatchError` — Raised when stored checkpoints do not match the expected run fingerprint.
  - `def __init__(self, expected: str, found: frozenset[str]) -> None`
- `class SQLiteCheckpointStore` — Thread-safe and process-safe SQLite WAL checkpoint store keyed by run_fingerprint.
  - `def __init__(self, db_path: str | Path, *, busy_timeout_ms: int=5000) -> None`
  - `def close(self) -> None`
  - `def __enter__(self) -> Self`
  - `def __exit__(self, exc_type: object, exc: object, tb: object) -> None`
  - `def _begin_immediate(self) -> None`
  - `def load_completed(self, fingerprint: str) -> dict[str, dict[str, Any]]`
  - `def save_item(self, fingerprint: str, item_id: str, result: Mapping[str, Any]) -> None`
  - `def get_stored_fingerprints(self) -> frozenset[str]`
  - `def clear(self, fingerprint: str | None=None) -> int`

### `src/agentkit/batch/models.py`
> Domain-agnostic data models for agentkit.batch.
- `def hash_text(text: str) -> str` — Return the deterministic SHA-256 hex digest of UTF-8 encoded text.
- `def _parse_iso_utc(value: str) -> datetime`
- `class RunFingerprint` — Deterministic fingerprint tying checkpoints and traces to exact run configuration.
  - `def digest(self) -> str`
- `class BatchItem` — Single work item submitted to BatchRunner.
  - `def __post_init__(self) -> None`
- `class TraceEvent` — Structured event captured during execution of a single batch item.
  - `def to_dict(self) -> dict[str, Any]`
  - `def from_dict(cls, data: Mapping[str, Any]) -> TraceEvent`
- `class ItemTrace` — Complete event-sourced trace for a single batch item.
  - `def to_dict(self) -> dict[str, Any]`
  - `def from_dict(cls, data: Mapping[str, Any]) -> ItemTrace`
- `class ItemOutcome` — Outcome for a single item returned in BatchResult.
- `class BatchConfig` — Execution configuration for BatchRunner.
  - `def __post_init__(self) -> None`
- `class BatchResult` — Aggregated outcome of BatchRunner.run(), preserving original input item order.

### `src/agentkit/batch/protocols.py`
> PEP 544 Protocol interfaces for strict module isolation in agentkit.batch.
- `class TraceRecorder` — Per-item event recorder contract.
  - `def record_event(self, event: TraceEvent) -> None`
  - `def record_llm_call(self, *, name: str='', model: str='', input_tokens: int=0, cached_input_tokens: int=0, output_tokens: int=0, thinking_tokens: int=0, cost_usd: float=0.0, latency_ms: int=0, metadata: Mapping[str, Any] | None=None) -> None`
  - `def record_tool_call(self, *, name: str, latency_ms: int=0, metadata: Mapping[str, Any] | None=None) -> None`
  - `def record_repair(self, *, name: str='repair', model: str='', input_tokens: int=0, output_tokens: int=0, thinking_tokens: int=0, cost_usd: float=0.0, latency_ms: int=0, metadata: Mapping[str, Any] | None=None) -> None`
  - `def record_error(self, *, message: str, name: str='', metadata: Mapping[str, Any] | None=None) -> None`
- `class CheckpointStore` — Durable fingerprint-scoped checkpoint persistence contract.
  - `def load_completed(self, fingerprint: str) -> dict[str, dict[str, Any]]`
  - `def save_item(self, fingerprint: str, item_id: str, result: Mapping[str, Any]) -> None`
  - `def get_stored_fingerprints(self) -> frozenset[str]`
  - `def clear(self, fingerprint: str | None=None) -> int`
- `class TraceStore` — Durable item trace persistence contract.
  - `def record_trace(self, trace: ItemTrace) -> None`
  - `def load_trace(self, item_id: str) -> ItemTrace | None`
  - `def iter_traces(self) -> Iterator[ItemTrace]`
- `class ItemProcessor` — Unit-of-work processor invoked once per isolated BatchItem.
  - `def process(self, item: BatchItem[T], recorder: TraceRecorder) -> Mapping[str, Any]`

### `src/agentkit/batch/recorder.py`
> Event-sourced FlightRecorder and atomic file-backed TraceStore (Lesson 3).
- `def _safe_trace_filename(item_id: str) -> str`
- `def _atomic_write_json(target: Path, payload: Mapping[str, Any]) -> None`
- `class FlightRecorder` — Thread-safe per-item trace recorder capturing all LLM, tool, repair, and error events.
  - `def __init__(self, item_id: str, run_fingerprint: str, *, clock: Callable[[], datetime] | None=None) -> None`
  - `def _now(self) -> datetime`
  - `def events(self) -> tuple[TraceEvent, ...]`
  - `def record_event(self, event: TraceEvent) -> None`
  - `def record_llm_call(self, *, name: str='', model: str='', input_tokens: int=0, cached_input_tokens: int=0, output_tokens: int=0, thinking_tokens: int=0, cost_usd: float=0.0, latency_ms: int=0, metadata: Mapping[str, Any] | None=None) -> None`
  - `def record_tool_call(self, *, name: str, latency_ms: int=0, metadata: Mapping[str, Any] | None=None) -> None`
  - `def record_repair(self, *, name: str='repair', model: str='', input_tokens: int=0, output_tokens: int=0, thinking_tokens: int=0, cost_usd: float=0.0, latency_ms: int=0, metadata: Mapping[str, Any] | None=None) -> None`
  - `def record_error(self, *, message: str, name: str='', metadata: Mapping[str, Any] | None=None) -> None`
  - `def finalize(self, status: TraceStatus, *, error: str | None=None, metadata: Mapping[str, Any] | None=None) -> ItemTrace`
- `class FileTraceStore` — Atomic per-item JSON trace store (writes via <stem>.<uuid>.tmp + os.replace).
  - `def __init__(self, traces_dir: str | Path) -> None`
  - `def _path_for(self, item_id: str) -> Path`
  - `def record_trace(self, trace: ItemTrace) -> None`
  - `def load_trace(self, item_id: str) -> ItemTrace | None`
  - `def iter_traces(self) -> Iterator[ItemTrace]`
- `class RingBufferJsonlTraceStore` — Bounded JSONL trace store retaining the newest max_lines entries atomically.
  - `def __init__(self, file_path: str | Path, *, max_lines: int=1000, enabled: bool=True) -> None`
  - `def _rewrite_atomic(self, lines: list[str]) -> None`
  - `def record_trace(self, trace: ItemTrace) -> None`
  - `def iter_traces(self) -> Iterator[ItemTrace]`
  - `def load_trace(self, item_id: str) -> ItemTrace | None`

### `src/agentkit/batch/runner.py`
> Concurrent BatchRunner with fingerprint checkpoint resume and cache-key grouping.
- `class BatchRunner` — Executes isolated per-item processors concurrently with durable resume and tracing.
  - `def __init__(self, *, processor: ItemProcessor[Any] | ProcessorFn, checkpoint_store: CheckpointStore | None=None, trace_store: TraceStore | None=None, config: BatchConfig | None=None, clock: Callable[[], datetime] | None=None) -> None`
  - `def _invoke_processor(self, item: BatchItem[Any], recorder: TraceRecorder) -> Mapping[str, Any]`
  - `def _order_pending(self, pending: list[BatchItem[Any]]) -> list[BatchItem[Any]]`
  - `def _execute_one(self, item: BatchItem[Any], fp_digest: str, stop_event: threading.Event) -> ItemOutcome`
  - `def run(self, items: Sequence[BatchItem[Any]], *, fingerprint: RunFingerprint) -> BatchResult`

### `src/agentkit/budget/__init__.py`
> agentkit.budget: pre-flight token estimation, quota ledger, circuit breaker, and routing.

### `src/agentkit/budget/_pacer.py`
> Internal global quota pacer helper for BudgetRouter.
- `class _QuotaPacer` — Enforces a minimum interval between consecutive dispatches with 1-step rollback.
  - `def __init__(self, min_interval_seconds: float) -> None`
  - `def wait_seconds(self, now: datetime) -> float`
  - `def mark_dispatched(self, now: datetime) -> None`
  - `def rollback(self) -> None`

### `src/agentkit/budget/actor_quota.py`
> Per-actor quota enforcement (ActorQuotaGuard, PlanRegistry, and GuardedBudgetRouter).
- `def _actor_day_start_utc(tz_name: str, now_utc: datetime) -> datetime`
- `def _spec_modality(spec: CallSpec) -> Modality`
- `class ActorQuotaPolicy` — Per-plan limits enforced before touching provider-level BudgetRouter.
- `class ActorQuotaDecision` — Outcome of ActorQuotaGuard.check_and_reserve().
- `class GuardedRoutingDecision` — Combined decision from GuardedBudgetRouter.plan_call().
  - `def action(self) -> RoutingAction`
- `class PlanRegistry` — Config-driven registry mapping plan IDs to ActorQuotaPolicy objects.
  - `def __init__(self, plans: Mapping[str, ActorQuotaPolicy], *, default_plan_id: str='free') -> None`
  - `def plans(self) -> Mapping[str, ActorQuotaPolicy]`
  - `def resolve(self, plan_id: str | None=None, *, strict: bool=False) -> ActorQuotaPolicy`
  - `def from_mapping(cls, raw: Mapping[str, Mapping[str, Any]], *, default_plan_id: str='free') -> PlanRegistry`
- `class ActorQuotaGuard` — Thread-safe per-actor quota checker and reservation guard.
  - `def __init__(self, store: ActorQuotaStore, registry: PlanRegistry, *, clock: Callable[[], datetime] | None=None) -> None`
  - `def _now(self) -> datetime`
  - `def check_and_reserve(self, actor_id: str, *, plan_id: str | None=None, scope_id: str | None=None, modality: Modality='text', estimated_tokens: int=0, estimated_cost_usd: float=0.0, reserve: bool=True, ttl_sec: float=120.0) -> ActorQuotaDecision`
  - `def release_reservation(self, reservation_id: str | None) -> None`
  - `def record_usage(self, actor_id: str, *, scope_id: str | None=None, modality: Modality='text', actual_tokens: int, actual_cost_usd: float, reservation_id: str | None=None, timestamp_utc: datetime | None=None) -> None`
- `class GuardedBudgetRouter` — Composes ActorQuotaGuard in front of BudgetRouter without coupling their stores.
  - `def __init__(self, router: BudgetRouter, actor_guard: ActorQuotaGuard) -> None`
  - `def _estimate_for_actor(self, spec: CallSpec, modality: Modality) -> tuple[int, float]`
  - `def plan_call(self, spec: CallSpec, *, actor_id: str, plan_id: str | None=None, scope_id: str | None=None) -> GuardedRoutingDecision`
  - `def record_outcome(self, decision: GuardedRoutingDecision, spec: CallSpec, usage: ActualUsage, *, rate_limits: RateLimitSnapshot | None=None) -> None`
  - `def record_error(self, decision: GuardedRoutingDecision, error: ProviderError) -> BreakerStatus`

### `src/agentkit/budget/actor_store.py`
> SQLite WAL durable per-actor quota store for ActorQuotaGuard.
- `class SQLiteActorQuotaStore` — Thread-safe and process-safe SQLite WAL ActorQuotaStore.
  - `def __init__(self, db_path: str | Path, *, busy_timeout_ms: int=5000) -> None`
  - `def close(self) -> None`
  - `def __enter__(self) -> Self`
  - `def __exit__(self, exc_type: object, exc: object, tb: object) -> None`
  - `def _to_epoch(dt: datetime | None) -> float`
  - `def _begin_immediate(self) -> None`
  - `def _cleanup_expired(self, now_epoch: float) -> None`
  - `def get_usage(self, actor_id: str, *, scope_id: str | None, day_start_utc: datetime, now_utc: datetime) -> ActorUsageSnapshot`
  - `def reserve(self, actor_id: str, *, scope_id: str | None, modality: Modality, estimated_tokens: int, estimated_cost_usd: float, ttl_sec: float=120.0, now_utc: datetime) -> str`
  - `def release_reservation(self, reservation_id: str) -> None`
  - `def record_usage(self, actor_id: str, *, scope_id: str | None, modality: Modality, actual_tokens: int, actual_cost_usd: float, reservation_id: str | None=None, timestamp_utc: datetime) -> None`
  - `def prune(self, *, retain_days: int=35, now_utc: datetime | None=None) -> int`

### `src/agentkit/budget/circuit_breaker.py`
> Per-profile CircuitBreaker separating transient vs fatal LLM errors.
- `class CircuitBreakerConfig` — Tunable thresholds and cooldowns for per-profile circuit breakers.
- `class CircuitBreaker` — Persisted per-profile circuit breaker backed by QuotaLedger.
  - `def __init__(self, ledger: QuotaLedger, *, config: CircuitBreakerConfig | None=None, clock: Callable[[], datetime] | None=None) -> None`
  - `def _now(self) -> datetime`
  - `def get_status(self, profile_id: str) -> BreakerStatus` — Return effective breaker status, auto-advancing expired OPEN -> HALF_OPEN.
  - `def is_available(self, profile_id: str) -> bool`
  - `def record_success(self, profile_id: str) -> BreakerStatus`
  - `def record_error(self, profile: AccountProfile, error: ProviderError) -> BreakerStatus`

### `src/agentkit/budget/estimator.py`
> Pre-flight text, multimodal, cache-discount, and calibrated token estimator.
- `def _try_load_tiktoken(encoding_name: str) -> Any | None`
- `class DefaultTokenEstimator` — Stdlib-first token estimator with optional tiktoken and EWMA calibration support.
  - `def __init__(self, *, chars_per_token: float=4.0, use_tiktoken: bool=True, tiktoken_encoding: str='cl100k_base', default_output_p50: int=512, output_p90_multiplier: float=1.6, min_calibration_samples: int=5, ratio_clamp: tuple[float, float]=(0.5, 4.0), image_base_tokens: int=258, video_tokens_per_sec: float=290.0, audio_tokens_per_sec: float=32.0, document_default_tokens: int=512, thinking_budgets: dict[ThinkingLevel, int] | None=None) -> None`
  - `def _count_text_tokens(self, text: str) -> int`
  - `def _estimate_media_tokens(self, item: MediaItem) -> int`
  - `def estimate(self, spec: CallSpec, profile: AccountProfile, calibration: CalibrationStats | None=None) -> TokenEstimate`

### `src/agentkit/budget/ledger.py`
> SQLite WAL durable QuotaLedger, CalibrationStore, reservations, and breaker persistence.
- `def _nth_sunday(year: int, month: int, n: int) -> int` — Return day-of-month of the nth Sunday (1-indexed) in the given month.
- `class _USPacificTZ` — Stdlib US Pacific DST fallback used on Windows when tzdata is not installed.
  - `def _is_dst(self, dt: datetime | None) -> bool`
  - `def utcoffset(self, dt: datetime | None) -> timedelta`
  - `def dst(self, dt: datetime | None) -> timedelta`
  - `def tzname(self, dt: datetime | None) -> str`
  - `def fromutc(self, dt: datetime) -> datetime`
- `def resolve_timezone(tz_name: str) -> tzinfo` — Resolve an IANA timezone name with a Windows-safe US/Pacific stdlib fallback.
- `def daily_window_start_utc(profile: AccountProfile, now_utc: datetime) -> datetime` — Return the UTC start of the profile's active daily quota window.
- `def next_daily_reset_utc(profile: AccountProfile, now_utc: datetime) -> datetime` — Return the next UTC timestamp when the profile's daily quota resets.
- `def month_window_start_utc(profile: AccountProfile, now_utc: datetime) -> datetime` — Return the UTC start of the profile's current calendar month.
- `def _percentile(values: list[int], q: float) -> int` — Compute linear-interpolated percentile (0.0 <= q <= 1.0) in pure stdlib.
- `class SQLiteQuotaLedger` — Thread-safe and multi-process-safe SQLite WAL QuotaLedger & CalibrationStore.
  - `def __init__(self, db_path: str | Path, *, ewma_alpha: float=0.25, calibration_window: int=200, busy_timeout_ms: int=5000, header_mode: HeaderMode='conservative', header_ttl_sec: float=90.0) -> None`
  - `def _ensure_schema_migrations(self) -> None` — Idempotently migrate pre-v0.4.0 DBs lacking quota_group_id columns.
  - `def close(self) -> None`
  - `def __enter__(self) -> Self`
  - `def __exit__(self, exc_type: object, exc: object, tb: object) -> None`
  - `def _to_epoch(dt: datetime | None) -> float`
  - `def _begin_immediate(self) -> None`
  - `def _cleanup_expired_reservations(self, now_epoch: float) -> None`
  - `def get_usage(self, profile: AccountProfile, *, now_utc: datetime | None=None) -> UsageSnapshot`
  - `def reserve(self, profile: AccountProfile, estimate: TokenEstimate, *, ttl_sec: float=120.0, now_utc: datetime | None=None) -> str`
  - `def release_reservation(self, reservation_id: str) -> None`
  - `def record_call(self, profile: AccountProfile, spec: CallSpec, estimate: TokenEstimate, usage: ActualUsage, *, rate_limits: RateLimitSnapshot | None=None, reservation_id: str | None=None) -> None`
  - `def _update_calibration_locked(self, *, provider: str, model: str, task_type: str, thinking_level: ThinkingLevel, est_total_input: int, actual_total_input: int, updated_epoch: float) -> None`
  - `def get_calibration(self, provider: str, model: str, task_type: str, thinking_level: ThinkingLevel) -> CalibrationStats | None`
  - `def _upsert_headers_locked(self, profile_id: str, rate_limits: RateLimitSnapshot, observed_epoch: float) -> None`
  - `def reconcile_headers(self, profile: AccountProfile, rate_limits: RateLimitSnapshot, *, now_utc: datetime | None=None) -> None`
  - `def get_breaker(self, profile_id: str) -> BreakerStatus | None`
  - `def save_breaker(self, status: BreakerStatus) -> None`
  - `def prune(self, *, retain_days: int=35, now_utc: datetime | None=None) -> int`

### `src/agentkit/budget/models.py`
> Domain-agnostic data models, enums, and error taxonomy for agentkit.budget.
- `class ErrorKind` — Canonical classification of LLM provider failures.
- `class RoutingAction` — Pre-flight admission control decision emitted by BudgetRouter.
- `class CircuitState` — Per-profile circuit breaker state.
- `class AccountProfile` — Configuration for a single (provider, account, model, tier) execution target.
  - `def priority_for(self, modality: Modality) -> int`
  - `def __post_init__(self) -> None`
  - `def effective_thinking_cost_per_1m(self) -> float`
- `class MediaItem` — Descriptor for multimodal inputs used during pre-flight token estimation and REST calls.
  - `def to_base64(self) -> str | None`
  - `def encoded_size_bytes(self) -> int`
- `class CallSpec` — Domain-agnostic description of a planned LLM call.
- `class TokenEstimate` — Pre-flight token and worst-case cost estimate.
  - `def total_input_tokens(self) -> int`
  - `def raw_total_input_tokens(self) -> int`
  - `def worst_case_total_tokens(self) -> int`
- `class RateLimitSnapshot` — Normalized rate-limit metadata extracted from provider HTTP headers.
- `class ActualUsage` — Actual token/cost/latency telemetry returned after a completed call.
  - `def total_tokens(self) -> int`
- `class ProviderError` — Canonical representation of an HTTP/transport/provider error.
- `class ProviderCallError` — Exception raised by LLMProvider implementations carrying a classified ProviderError.
  - `def __init__(self, error: ProviderError) -> None`
- `class ProviderResponse` — Normalized response returned by LLMProvider.invoke().
- `class CalibrationStats` — Rolling estimated-vs-actual statistics used to self-calibrate future estimates.
- `class UsageSnapshot` — Current sliding-window and budget consumption for an AccountProfile.
- `class BreakerStatus` — Persisted circuit breaker state for a profile.
- `class RoutingDecision` — Result of BudgetRouter.plan_call().
- `class ActorUsageSnapshot` — Per-actor sliding-window and scoped quota consumption.
- `def compute_cost_usd(profile: AccountProfile, *, input_tokens: int, cached_input_tokens: int=0, output_tokens: int=0, thinking_tokens: int=0) -> float` — Compute USD cost using the profile's per-1M-token pricing rates.

### `src/agentkit/budget/protocols.py`
> PEP 544 Protocol interfaces for strict module isolation in agentkit.budget.
- `class LLMProvider` — Adapter contract for executing calls and classifying errors.
  - `def invoke(self, profile: AccountProfile, spec: CallSpec) -> ProviderResponse` — Execute a call using profile settings. Raise ProviderCallError on API failure.
  - `def classify_error(self, exc: BaseException) -> ProviderError` — Map a transport or HTTP error to a canonical ProviderError.
- `class TokenEstimator` — Pre-flight token and cost estimator contract.
  - `def estimate(self, spec: CallSpec, profile: AccountProfile, calibration: CalibrationStats | None=None) -> TokenEstimate`
- `class QuotaLedger` — Durable quota, reservation, calibration, header, and breaker store contract.
  - `def get_usage(self, profile: AccountProfile, *, now_utc: datetime | None=None) -> UsageSnapshot`
  - `def reserve(self, profile: AccountProfile, estimate: TokenEstimate, *, ttl_sec: float=120.0, now_utc: datetime | None=None) -> str` — Atomically reserve worst-case capacity for an in-flight call.
  - `def release_reservation(self, reservation_id: str) -> None`
  - `def record_call(self, profile: AccountProfile, spec: CallSpec, estimate: TokenEstimate, usage: ActualUsage, *, rate_limits: RateLimitSnapshot | None=None, reservation_id: str | None=None) -> None`
  - `def get_calibration(self, provider: str, model: str, task_type: str, thinking_level: ThinkingLevel) -> CalibrationStats | None`
  - `def reconcile_headers(self, profile: AccountProfile, rate_limits: RateLimitSnapshot, *, now_utc: datetime | None=None) -> None`
  - `def get_breaker(self, profile_id: str) -> BreakerStatus | None`
  - `def save_breaker(self, status: BreakerStatus) -> None`
  - `def prune(self, *, retain_days: int=35, now_utc: datetime | None=None) -> int`
- `class ActorQuotaStore` — Durable per-actor (user/tenant/session) quota store contract.
  - `def get_usage(self, actor_id: str, *, scope_id: str | None, day_start_utc: datetime, now_utc: datetime) -> ActorUsageSnapshot`
  - `def reserve(self, actor_id: str, *, scope_id: str | None, modality: Modality, estimated_tokens: int, estimated_cost_usd: float, ttl_sec: float=120.0, now_utc: datetime) -> str`
  - `def release_reservation(self, reservation_id: str) -> None`
  - `def record_usage(self, actor_id: str, *, scope_id: str | None, modality: Modality, actual_tokens: int, actual_cost_usd: float, reservation_id: str | None=None, timestamp_utc: datetime) -> None`
  - `def prune(self, *, retain_days: int=35, now_utc: datetime | None=None) -> int`

### `src/agentkit/budget/providers/__init__.py`
> Stdlib-only provider adapters for agentkit.budget.

### `src/agentkit/budget/providers/gemini_rest.py`
> Reference stdlib Gemini REST adapter using x-goog-api-key header auth.
- `def _parse_int(value: str | None) -> int | None`
- `def _parse_retry_after(value: str | None, now: datetime | None=None) -> float | None`
- `def _parse_reset_datetime(value: str | None) -> datetime | None`
- `def parse_rate_limit_headers(headers: Mapping[str, str] | None, *, now: datetime | None=None) -> RateLimitSnapshot` — Extract normalized rate-limit telemetry from case-insensitive HTTP headers.
- `def classify_gemini_error(status_code: int | None, body: str='', headers: Mapping[str, str] | None=None) -> ProviderError` — Classify Gemini HTTP status, body, and headers into canonical ErrorKind.
- `class GeminiRESTProvider` — Zero-dependency stdlib REST adapter for Google Gemini generateContent.
  - `def __init__(self, api_key: str, *, base_url: str=DEFAULT_GEMINI_BASE_URL, timeout_sec: float=120.0, user_agent: str='agentkit-budget/0.1', max_inline_media_bytes: int=4 * 1024 * 1024, opener: Callable[..., Any] | None=None) -> None`
  - `def build_url(self, model: str) -> str` — Build endpoint URL with zero credentials in query parameters.
  - `def build_headers(self) -> dict[str, str]`
  - `def build_payload(self, profile: AccountProfile, spec: CallSpec) -> dict[str, Any]`
  - `def invoke(self, profile: AccountProfile, spec: CallSpec) -> ProviderResponse`
  - `def _parse_response(self, profile: AccountProfile, raw: dict[str, Any], resp_headers: Mapping[str, str], latency_ms: int) -> ProviderResponse`
  - `def classify_error(self, exc: BaseException) -> ProviderError`

### `src/agentkit/budget/providers/openai_compat_rest.py`
> Stdlib REST adapter for OpenAI-compatible /chat/completions endpoints (cloud or local).
- `def classify_openai_error(status_code: int | None, body: str='', headers: Mapping[str, str] | None=None) -> ProviderError` — Classify OpenAI-compatible HTTP status, body, and headers into canonical ErrorKind.
- `class OpenAICompatibleRESTProvider` — Zero-dependency stdlib adapter for OpenAI-compatible Chat Completions APIs.
  - `def __init__(self, *, base_url: str=DEFAULT_OPENAI_BASE_URL, api_key: str | None=None, provider_name: str='openai', timeout_sec: float=120.0, user_agent: str='agentkit-budget/0.3', max_inline_media_bytes: int=4 * 1024 * 1024, opener: Callable[..., Any] | None=None) -> None`
  - `def build_url(self) -> str` — Build chat completions endpoint URL with zero credentials in query parameters.
  - `def build_headers(self) -> dict[str, str]`
  - `def build_payload(self, profile: AccountProfile, spec: CallSpec) -> dict[str, Any]`
  - `def invoke(self, profile: AccountProfile, spec: CallSpec) -> ProviderResponse`
  - `def _parse_response(self, profile: AccountProfile, raw: dict[str, Any], resp_headers: Mapping[str, str], latency_ms: int) -> ProviderResponse`
  - `def classify_error(self, exc: BaseException) -> ProviderError`

### `src/agentkit/budget/router.py`
> BudgetRouter: pre-flight admission control and multi-account/model routing.
- `class RouterConfig` — Parameterizable routing and admission-control trade-offs.
  - `def __post_init__(self) -> None`
- `class _WaitCandidate`
- `class BudgetRouter` — Evaluates candidate AccountProfiles before any LLM network call.
  - `def __init__(self, profiles: Sequence[AccountProfile], ledger: QuotaLedger, estimator: TokenEstimator | None=None, circuit_breaker: CircuitBreaker | None=None, *, config: RouterConfig | None=None, clock: Callable[[], datetime] | None=None) -> None`
  - `def profiles(self) -> tuple[AccountProfile, ...]`
  - `def _now(self) -> datetime`
  - `def _header_mode(self) -> HeaderMode`
  - `def _effective_remaining(self, *, limit: int | None, safety_margin: float, used: int, reserved: int, header_remaining: int | None) -> int | None`
  - `def _estimate_for(self, profile: AccountProfile, spec: CallSpec) -> TokenEstimate`
  - `def _check_capabilities(self, profile: AccountProfile, spec: CallSpec) -> str | None`
  - `def _check_daily_and_budget(self, profile: AccountProfile, estimate: TokenEstimate, usage: UsageSnapshot) -> str | None`
  - `def _check_minute_limits(self, profile: AccountProfile, estimate: TokenEstimate, usage: UsageSnapshot, now_epoch: float) -> tuple[bool, float, str]`
  - `def _lower_thinking_levels(self, current: ThinkingLevel) -> list[ThinkingLevel]`
  - `def _try_downgrade_for_cost(self, profile: AccountProfile, spec: CallSpec, usage: UsageSnapshot) -> tuple[ThinkingLevel, TokenEstimate] | None`
  - `def _finalize_allow(self, *, action: RoutingAction, profile: AccountProfile, estimate: TokenEstimate, thinking_level: ThinkingLevel, now: datetime, reason: str, rejected: list[tuple[str, str]]) -> RoutingDecision`
  - `def _build_wait_decision(self, candidate: _WaitCandidate, rejected: list[tuple[str, str]]) -> RoutingDecision`
  - `def plan_call(self, spec: CallSpec) -> RoutingDecision` — Select an eligible profile before any network call (zero I/O to providers).
  - `def record_outcome(self, profile_id: str, spec: CallSpec, estimate: TokenEstimate, usage: ActualUsage, *, rate_limits: RateLimitSnapshot | None=None, reservation_id: str | None=None, effective_thinking_level: ThinkingLevel | None=None) -> None` — Persist actual usage, update calibration, reconcile headers, and close breaker.
  - `def record_error(self, profile_id: str, error: ProviderError, *, reservation_id: str | None=None) -> BreakerStatus` — Release any in-flight reservation, reconcile headers, and update CircuitBreaker.

### `src/agentkit/budget/timeout_executor.py`
> Non-blocking TimeoutExecutor with optional fallback for live agent calls.
- `class TimeoutResult` — Result returned by TimeoutExecutor.run().
- `class TimeoutExecutor` — Executes callables with a hard wall-clock timeout without leaking blocked threads.
  - `def __init__(self, *, timeout_sec: float=45.0) -> None`
  - `def _get_pool(self) -> ThreadPoolExecutor`
  - `def _reset_pool(self) -> None`
  - `def run(self, fn: Callable[[], T], *, timeout_sec: float | None=None, fallback: Callable[[], T] | None=None) -> TimeoutResult[T]`
  - `def close(self) -> None`
  - `def __enter__(self) -> Self`
  - `def __exit__(self, exc_type: object, exc: object, tb: object) -> None`

### `src/agentkit/evals/__init__.py`
> agentkit.evals: DualLayerEvaluator, event-sourced UsageReport, and Markdown renderers.

### `src/agentkit/evals/evaluator.py`
> DualLayerEvaluator: Layer 1 deterministic checks + optional Layer 2 rubric judge.
- `class DualLayerEvaluator` — Evaluates cases using zero-token deterministic checks plus an optional judge.
  - `def __init__(self, *, checks: Sequence[DeterministicCheck | CheckFn], judge: RubricJudge | JudgeFn | None=None, judge_fail_policy: JudgeFailPolicy='downgrade_to_warn', run_judge_on_layer1_fail: bool=False) -> None`
  - `def _run_check(check_obj: DeterministicCheck | CheckFn, case: EvalCase) -> CheckResult`
  - `def _run_judge(judge_obj: RubricJudge | JudgeFn, case: EvalCase, checks: tuple[CheckResult, ...]) -> JudgeResult`
  - `def evaluate_case(self, case: EvalCase) -> CaseEvaluation`
  - `def evaluate_all(self, cases: Sequence[EvalCase]) -> EvalSummary`

### `src/agentkit/evals/models.py`
> Domain-agnostic data models for agentkit.evals.
- `class EvalCase` — Single item submitted to DualLayerEvaluator.
- `class CheckResult` — Outcome of a single Layer 1 deterministic check.
- `class JudgeResult` — Outcome of an optional Layer 2 rubric/judge evaluation.
- `class CaseEvaluation` — Combined Layer 1 + Layer 2 evaluation result for a single case.
- `class EvalSummary` — Aggregated evaluation summary across a batch of EvalCases.
- `class ModelUsageStats` — Event-sourced token, cost, and latency rollup for a single model.
- `class UsageReport` — Event-sourced usage report reconstructed from traces or a SQLite ledger DB.

### `src/agentkit/evals/protocols.py`
> PEP 544 Protocol interfaces for strict module isolation in agentkit.evals.
- `class DeterministicCheck` — Layer 1 zero-token deterministic check contract.
  - `def check(self, case: EvalCase) -> CheckResult`
- `class RubricJudge` — Layer 2 optional rubric or LLM-as-judge contract.
  - `def judge(self, case: EvalCase, checks: tuple[CheckResult, ...]) -> JudgeResult`

### `src/agentkit/evals/reports.py`
> Markdown report renderers for evaluation summaries and usage reports.
- `def _esc(text: str) -> str`
- `def render_evaluation_markdown(summary: EvalSummary, *, title: str='Evaluation Report', metadata: Mapping[str, Any] | None=None) -> str` — Render an EvalSummary as a clean GitHub-flavored Markdown report.
- `def render_usage_report_markdown(report: UsageReport, *, title: str='Usage Report') -> str` — Render an event-sourced UsageReport as a clean GitHub-flavored Markdown report.

### `src/agentkit/evals/usage_report.py`
> Event-sourced UsageReportBuilder reconstructing totals from traces or ledger DB (Lesson 3).
- `def _is_mock_model(model: str) -> bool`
- `def _parse_epoch_utc(value: Any) -> float | None`
- `def _compute_peak_metrics(timed_events: list[tuple[float, int]], total_calls: int) -> tuple[int, int, int]` — Return (peak_rpm_60s, peak_tpm_60s, projected_rpd_24h).
- `class _ModelAccumulator`
  - `def to_stats(self, model: str) -> ModelUsageStats`
- `def _utc_now(clock: Callable[[], datetime] | None) -> datetime`
- `def _build_report(*, source: str, total_items: int, succeeded_items: int, failed_items: int, buckets: dict[str, _ModelAccumulator], timed_events: list[tuple[float, int]], clock: Callable[[], datetime] | None) -> UsageReport`
- `class UsageReportBuilder` — Reconstructs event-sourced usage reports without relying on in-memory counters.
  - `def from_traces(traces: Iterable[Mapping[str, Any]], *, source: str='traces', exclude_mock_models: bool=False, clock: Callable[[], datetime] | None=None) -> UsageReport`
  - `def from_trace_dir(traces_dir: str | Path, *, exclude_mock_models: bool=False, clock: Callable[[], datetime] | None=None) -> UsageReport`
  - `def from_ledger_db(db_path: str | Path, *, clock: Callable[[], datetime] | None=None) -> UsageReport`

### `src/agentkit/media/__init__.py`
> agentkit.media: SHA-256 MediaPreIndexer and content-addressed cache stores.

### `src/agentkit/media/cache.py`
> Content-addressed MediaCacheStore backends: SQLite WAL and atomic JSON (Lesson 7).
- `def _entry_key(rel_path: str, sha256: str, analyzer_fingerprint: str) -> str`
- `def _format_utc(dt: datetime) -> str`
- `class SQLiteMediaCacheStore` — Thread-safe, process-safe SQLite WAL media cache with O(1) per-asset upsert.
  - `def __init__(self, db_path: str | Path, *, busy_timeout_ms: int=5000) -> None`
  - `def close(self) -> None`
  - `def __enter__(self) -> Self`
  - `def __exit__(self, exc_type: object, exc: object, tb: object) -> None`
  - `def _begin_immediate(self) -> None`
  - `def _row_to_entry(row: sqlite3.Row) -> MediaCacheEntry`
  - `def get(self, rel_path: str, sha256: str, *, analyzer_fingerprint: str) -> MediaCacheEntry | None`
  - `def put(self, entry: MediaCacheEntry) -> None`
  - `def list_entries(self) -> tuple[MediaCacheEntry, ...]`
  - `def prune_missing(self, valid_rel_paths: Collection[str]) -> int`
- `class AtomicJsonMediaCacheStore` — Single-file JSON media cache persisted via atomic tmp + fsync + os.replace writes.
  - `def __init__(self, json_path: str | Path) -> None`
  - `def _load(self) -> None`
  - `def _flush_atomic(self) -> None`
  - `def get(self, rel_path: str, sha256: str, *, analyzer_fingerprint: str) -> MediaCacheEntry | None`
  - `def put(self, entry: MediaCacheEntry) -> None`
  - `def list_entries(self) -> tuple[MediaCacheEntry, ...]`
  - `def prune_missing(self, valid_rel_paths: Collection[str]) -> int`

### `src/agentkit/media/indexer.py`
> Streaming SHA-256 discovery and content-addressed MediaPreIndexer (Lesson 7).
- `def compute_file_sha256(path: Path, *, chunk_bytes: int=65536) -> str` — Compute SHA-256 hex digest of a file using bounded streaming reads.
- `def discover_media_assets(media_dir: str | Path, *, extensions: Mapping[str, tuple[str, MediaKind]]=DEFAULT_MEDIA_EXTENSIONS, hash_chunk_bytes: int=65536) -> list[MediaAsset]` — Recursively discover media files with POSIX rel_path and streaming SHA-256.
- `class MediaPreIndexer` — Indexes media assets once per (rel_path, sha256, analyzer_fingerprint).
  - `def __init__(self, *, analyzer: MediaAnalyzer | AnalyzerFn, cache_store: MediaCacheStore, config: MediaIndexConfig | None=None, clock: Callable[[], datetime] | None=None) -> None`
  - `def _now(self) -> datetime`
  - `def _invoke_analyzer(self, asset: MediaAsset) -> Mapping[str, Any]`
  - `def _process_miss(self, asset: MediaAsset) -> tuple[MediaCacheEntry | None, str | None]`
  - `def index_directory(self, media_dir: str | Path, *, limit: int | None=None) -> MediaIndexResult`

### `src/agentkit/media/models.py`
> Domain-agnostic data models for agentkit.media.
- `def _parse_iso_utc(value: str) -> datetime`
- `class MediaAsset` — Discovered media file descriptor with content hash.
- `class MediaCacheEntry` — Cached analysis record keyed by (rel_path, sha256, analyzer_fingerprint).
  - `def to_dict(self) -> dict[str, Any]`
  - `def from_dict(cls, data: Mapping[str, Any]) -> MediaCacheEntry`
- `class MediaIndexConfig` — Configuration for MediaPreIndexer.
  - `def __post_init__(self) -> None`
- `class MediaIndexResult` — Summary returned by MediaPreIndexer.index_directory().

### `src/agentkit/media/protocols.py`
> PEP 544 Protocol interfaces for strict module isolation in agentkit.media.
- `class MediaAnalyzer` — Contract for analyzing a single media asset into structured metadata.
  - `def analyze(self, asset: MediaAsset) -> Mapping[str, Any]`
- `class MediaCacheStore` — Content-addressed cache store keyed by (rel_path, sha256, analyzer_fingerprint).
  - `def get(self, rel_path: str, sha256: str, *, analyzer_fingerprint: str) -> MediaCacheEntry | None`
  - `def put(self, entry: MediaCacheEntry) -> None`
  - `def list_entries(self) -> tuple[MediaCacheEntry, ...]`
  - `def prune_missing(self, valid_rel_paths: Collection[str]) -> int`

### `src/agentkit/media/retention.py`
> Pure stdlib LRU garbage-collection helper for local media/snapshot directories.
- `def prune_directory_lru(directory: str | Path, *, max_files: int, suffixes: Collection[str]=(), protected_names: Collection[str]=()) -> int` — Delete oldest files exceeding max_files, skipping protected filenames or stems.

### `src/agentkit/safety/__init__.py`
> agentkit.safety: 0-token InputGuard, validated PII redactors, and defensive XML envelopes.

### `src/agentkit/safety/guard.py`
> Zero-token InputGuard, regex injection detector, and XML envelope escaping.
- `class RegexInjectionDetector` — Fast 0-token regex detector for common EN/PT-BR prompt-injection signals.
  - `def detect(self, text: str) -> tuple[str, ...]`
- `def wrap_untrusted_text(text: str, *, tag: str='untrusted_input') -> str` — Escape literal closing tags so user input cannot break out of the XML envelope.
- `def _has_repeated_char_run(text: str, threshold: int) -> bool`
- `class InputGuard` — Deterministic 0-token input validator, PII redactor, and envelope wrapper.
  - `def __init__(self, *, config: GuardConfig | None=None, redactors: Sequence[TextRedactor] | None=None, injection_detector: InjectionDetector | None=None) -> None`
  - `def inspect(self, raw_text: str) -> GuardResult`

### `src/agentkit/safety/models.py`
> Domain-agnostic data models for agentkit.safety.
- `class RedactionResult` — Sanitized text and aggregate redaction counts (never stores raw secrets).
  - `def total_redactions(self) -> int`
- `class GuardConfig` — Configuration for deterministic 0-token InputGuard.
  - `def __post_init__(self) -> None`
- `class GuardResult` — Outcome of InputGuard.inspect().

### `src/agentkit/safety/protocols.py`
> PEP 544 Protocol interfaces for strict module isolation in agentkit.safety.
- `class TextRedactor` — Redacts sensitive tokens or PII from text and returns (sanitized, count).
  - `def redact(self, text: str) -> tuple[str, int]`
- `class InjectionDetector` — Detects prompt-injection or exfiltration signals and returns matched flag names.
  - `def detect(self, text: str) -> tuple[str, ...]`

### `src/agentkit/safety/redactors.py`
> Deterministic stdlib PII and secret redactors with checksum validators.
- `def _only_digits(text: str) -> str`
- `def _is_valid_cpf(digits: str) -> bool`
- `def _is_valid_cnpj(digits: str) -> bool`
- `def _passes_luhn(digits: str) -> bool`
- `class SecretTokenRedactor` — Redacts common API keys and Bearer tokens.
  - `def redact(self, text: str) -> tuple[str, int]`
- `class EmailRedactor` — Redacts email addresses.
  - `def redact(self, text: str) -> tuple[str, int]`
- `class CreditCardRedactor` — Redacts 13-19 digit card numbers passing Luhn checksum.
  - `def redact(self, text: str) -> tuple[str, int]`
- `class CnpjRedactor` — Redacts Brazilian CNPJ numbers passing check-digit validation.
  - `def redact(self, text: str) -> tuple[str, int]`
- `class CpfRedactor` — Redacts Brazilian CPF numbers passing check-digit validation.
  - `def redact(self, text: str) -> tuple[str, int]`
- `class PhoneRedactor` — Redacts Brazilian and international phone numbers without matching prices/dates.
  - `def redact(self, text: str) -> tuple[str, int]`
- `def default_redactors() -> tuple[TextRedactor, ...]` — Return ordered default redactors (longer structured patterns before phone).
- `def redact_text(text: str, redactors: Sequence[TextRedactor] | None=None) -> RedactionResult` — Apply redactors sequentially and return sanitized text with aggregate counts.

### `src/agentkit/structured/__init__.py`
> agentkit.structured: PipeTableSerializer, Extract -> Normalize -> Merge -> Verify -> Repair, and Dialogue.

### `src/agentkit/structured/dialogue.py`
> Bounded multi-turn ConversationalDraftEngine with 0-token local intent routing.
- `class ChatMessage` — Single message in bounded conversation history.
- `class LocalIntentResult` — Result returned by a 0-token IntentRouter.
- `class DialogueConfig` — Configuration for ConversationalDraftEngine.
  - `def __post_init__(self) -> None`
- `class DialogueState` — Immutable state carried between ConversationalDraftEngine turns.
- `class DialogueTurnResult` — Outcome of a single ConversationalDraftEngine.step() call.
- `def _is_field_present(value: Any) -> bool`
- `def _missing_fields(draft: Mapping[str, Any], required_fields: Sequence[str]) -> tuple[str, ...]`
- `def _truncate(text: str, limit: int) -> str`
- `def _append_history(existing: tuple[ChatMessage, ...], new_messages: Sequence[ChatMessage], *, window: int, max_chars: int) -> tuple[ChatMessage, ...]`
- `class ConversationalDraftEngine` — Bounded multi-turn structured draft collector with 0-token local intent bypass.
  - `def __init__(self, *, pipeline: StructuredPipeline, model_client: DraftModelClient, intent_router: IntentRouter | None=None, config: DialogueConfig | None=None) -> None`
  - `def _build_prompt(self, *, draft: Mapping[str, Any], missing: tuple[str, ...], history: tuple[ChatMessage, ...], user_message: str) -> str`
  - `def step(self, state: DialogueState, user_message: str) -> DialogueTurnResult`

### `src/agentkit/structured/extractor.py`
> Robust JSON extractor handling BOM, <think> blocks, markdown fences, and surrounding prose.
- `def strip_thinking_blocks(text: str) -> str` — Remove closed <think>...</think> blocks and any trailing unclosed <think> block.
- `def _strip_bom_and_ws(raw_text: str) -> str`
- `def _unwrap_fence(text: str) -> str`
- `def _scan_raw_decode(text: str, *, expect_object: bool) -> Any`
- `def extract_json(raw_text: str, *, expect_object: bool=True, strip_thinking: bool=True) -> Any` — Extract and decode JSON from raw LLM text.

### `src/agentkit/structured/models.py`
> Domain-agnostic data models for agentkit.structured.
- `class ExtractionError` — Raised when structured JSON cannot be extracted from raw model text.
  - `def __init__(self, reason: str, raw_excerpt: str='') -> None`
- `class VerificationResult` — Result returned by a deterministic Verifier.
- `class RepairResponse` — Response and telemetry returned by a stateless RepairClient.
- `class RepairAttempt` — Telemetry record for a single stateless repair invocation.
- `class RepairConfig` — Configuration for stateless targeted repair loops.
  - `def __post_init__(self) -> None`
- `class PipelineResult` — Final outcome of StructuredPipeline.run().
  - `def succeeded(self) -> bool`

### `src/agentkit/structured/normalizers.py`
> Zero-token, immutable payload normalizers executed before schema verification.
- `def _strip_value(value: Any, *, recursive: bool) -> Any`
- `def strip_strings(payload: dict[str, Any], *, recursive: bool=True) -> dict[str, Any]` — Return a copy of payload with leading/trailing whitespace stripped from strings.
- `def _coerce_to_list(value: Any) -> list[Any]`
- `def _coerce_list_at_path(node: Any, parts: list[str]) -> Any`
- `def coerce_list_fields(payload: dict[str, Any], fields: Collection[str]) -> dict[str, Any]` — Coerce top-level or wildcard list-of-dicts paths (e.g. 'items.*.arms') into lists.
- `def _parse_numeric(value: Any, *, want_int: bool) -> Any`
- `def coerce_numeric_fields(payload: dict[str, Any], fields: Collection[str], *, as_int: Collection[str]=()) -> dict[str, Any]` — Convert clean numeric strings to float (or int when listed in as_int).
- `def apply_defaults(payload: dict[str, Any], defaults: Mapping[str, Any], *, replace_none: bool=True) -> dict[str, Any]` — Populate missing keys (and optionally None values) with deep-copied defaults.
- `def drop_unknown_keys(payload: dict[str, Any], allowed_keys: Collection[str]) -> dict[str, Any]` — Return a copy containing only keys present in allowed_keys.
- `class FunctionNormalizer` — Adapt a plain callable into a Normalizer protocol implementation.
  - `def __init__(self, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None`
  - `def normalize(self, payload: dict[str, Any]) -> dict[str, Any]`
- `class CompositeNormalizer` — Apply multiple Normalizer steps sequentially without mutating caller input.
  - `def __init__(self, steps: Collection[Normalizer]) -> None`
  - `def normalize(self, payload: dict[str, Any]) -> dict[str, Any]`
- `def chain_normalizers(*steps: Normalizer | Callable[[dict[str, Any]], dict[str, Any]]) -> CompositeNormalizer` — Compose Normalizers or callables into a single CompositeNormalizer.

### `src/agentkit/structured/pipe_table.py`
> Compact pipe-delimited table serializer for low-token LLM prompts (ADR-018).
- `def _format_float(value: float) -> str`
- `def _format_cell(value: Any, *, null_repr: str) -> str`
- `class PipeTableSerializer` — Serialize tabular row sequences into compact single-line pipe tables.
  - `def serialize(self, rows: Sequence[Mapping[str, Any]], *, columns: Sequence[str] | None=None, title: str | None=None, max_rows: int | None=None, omit_empty_columns: bool=False, null_repr: str='') -> str`

### `src/agentkit/structured/pipeline.py`
> Extract -> Normalize -> Merge -> Verify -> Stateless Targeted Repair pipeline.
- `def _deep_merge_dicts(base: dict[str, Any], delta: Mapping[str, Any]) -> dict[str, Any]`
- `class DefaultPayloadMerger` — Merge deterministic base payload with LLM qualitative delta, protecting key fields.
  - `def __init__(self, *, deep: bool=False) -> None`
  - `def merge(self, base: Mapping[str, Any], delta: Mapping[str, Any], *, protected_keys: frozenset[str]=frozenset()) -> dict[str, Any]`
- `class StructuredPipeline` — Orchestrates Extract -> Normalize -> Merge -> Verify -> Stateless Repair.
  - `def __init__(self, *, verifier: Verifier, normalizer: Normalizer | None=None, repair_client: RepairClient | None=None, merger: PayloadMerger | None=None, repair_config: RepairConfig | None=None) -> None`
  - `def _build_repair_prompt(self, *, payload_text: str, errors: tuple[str, ...]) -> str`
  - `def _process_candidate(self, raw_text: str, *, base_payload: Mapping[str, Any] | None, protected: frozenset[str]) -> tuple[dict[str, Any] | None, VerificationResult, bool, bool, str | None]`
  - `def run(self, raw_text: str, *, base_payload: Mapping[str, Any] | None=None, protected_keys: Collection[str]=()) -> PipelineResult` — Execute Extract -> Normalize -> Merge -> Verify, then optional stateless repair.

### `src/agentkit/structured/protocols.py`
> PEP 544 Protocol interfaces for strict module isolation in agentkit.structured.
- `class Normalizer` — Zero-token payload normalizer contract.
  - `def normalize(self, payload: dict[str, Any]) -> dict[str, Any]` — Return a normalized copy of payload without mutating the input.
- `class Verifier` — Zero-token deterministic payload verifier contract.
  - `def verify(self, payload: Mapping[str, Any]) -> VerificationResult`
- `class RepairClient` — Stateless LLM repair client contract.
  - `def repair(self, prompt: str, *, thinking_level: str='LOW') -> RepairResponse`
- `class PayloadMerger` — Deterministic base+delta merger protecting authoritative keys.
  - `def merge(self, base: Mapping[str, Any], delta: Mapping[str, Any], *, protected_keys: frozenset[str]=frozenset()) -> dict[str, Any]`
- `class IntentRouter` — Zero-token local intent router evaluated before calling any LLM.
  - `def route(self, user_message: str, current_draft: Mapping[str, Any]) -> LocalIntentResult | None`
- `class DraftModelClient` — Stateless LLM completion client used by ConversationalDraftEngine.
  - `def complete(self, prompt: str, *, thinking_level: str='LOW') -> RepairResponse`

### `src/agentkit/structured/pydantic_adapter.py`
> Optional Pydantic v2 Verifier adapter (lazy import, zero mandatory dependency).
- `def _load_validation_error() -> type[BaseException]`
- `class PydanticVerifier` — Adapt a Pydantic v2 BaseModel class into a deterministic Verifier.
  - `def __init__(self, model_cls: type[Any]) -> None`
  - `def verify(self, payload: Mapping[str, Any]) -> VerificationResult`
