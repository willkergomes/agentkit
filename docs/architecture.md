# Architecture Overview

> **Authoritative Module Contracts**: Exact symbols, PEP 544 `Protocol`s, SQLite schemas, and invariants live in [../specs/000-architecture-and-modules.md](../specs/000-architecture-and-modules.md) through [../specs/004-batch-media-evals-spec.md](../specs/004-batch-media-evals-spec.md). Live wave status lives in [SYNC_CONTEXT.md](SYNC_CONTEXT.md).

## Design Principles

1. **Zero-Framework, Stdlib-First Core**: Core subpackages depend strictly on Python 3.11+ stdlib (`sqlite3` WAL, `dataclasses`, `enum`, `typing`, `urllib`, `zoneinfo`, `threading`, `json`). Optional integrations (`tiktoken`, `pydantic`, `tzdata`) are opt-in extras imported lazily inside functions (`ADR-001`).
2. **Strict Horizontal Isolation (6 Subpackages)**: `budget`, `structured`, `safety`, `batch`, `media`, and `evals` never import across sibling boundaries. Host applications compose them via PEP 544 `Protocol`s, enabling selective vendoring via `tools/vendor.py`.
3. **Durable Telemetry & Fail-Fast Resilience**: Quota windows, per-actor usage, calibration stats, checkpoints, media indexes, and circuit breakers persist in SQLite WAL or atomic temp-replace files. Fatal spend-cap and daily-quota errors open breakers immediately without retry storms, while `DENY_ACTOR_QUOTA` never mutates provider breakers.
4. **Offline-Testable by Design**: All routing, quota windows, safety inspection, structured repair, batching, and evaluation accept injectable `clock`s and mocked providers with zero API token spend.

## Cross-Module Composition Flow

```text
untrusted user text
  │
  ▼
agentkit.safety (InputGuard: 0-token size/spam/injection + PII redaction + XML fence)
  │
  ▼
agentkit.media (MediaPreIndexer: streaming SHA-256 + content-addressed cache)
  │
  ▼
agentkit.batch (BatchRunner: RunFingerprint checkpoint + cache_key grouping + FlightRecorder)
  │
  ▼
agentkit.budget (GuardedBudgetRouter: ActorQuotaGuard -> BudgetRouter -> REST / Provider)
  │
  ▼
agentkit.structured (Extract -> Normalize -> Merge -> Verify -> Stateless LOW Repair)
  │
  ▼
agentkit.evals (DualLayerEvaluator L1/L2 + event-sourced UsageReportBuilder)
```

## Specification Map

| Contract | Scope |
| --- | --- |
| [specs/000-architecture-and-modules.md](../specs/000-architecture-and-modules.md) | 6-subpackage topology, AST governance rules, line ceilings, dual consumption, verification gates |
| [specs/001-budget-spec.md](../specs/001-budget-spec.md) | `ErrorKind` taxonomy, `AccountProfile`/`quota_group_id`, EWMA calibration, SQLite WAL ledger, `CircuitBreaker`, `BudgetRouter`, `ActorQuotaGuard`/`GuardedBudgetRouter`, Gemini & OpenAI-compat REST adapters |
| [specs/002-structured-spec.md](../specs/002-structured-spec.md) | `extract_json` (`<think>` strip), `PipeTableSerializer`, zero-token normalizers, `DefaultPayloadMerger` (`protected_keys`), `StructuredPipeline`, `PydanticVerifier`, `ConversationalDraftEngine` |
| [specs/003-safety-spec.md](../specs/003-safety-spec.md) | `InputGuard`, `GuardConfig`, `RegexInjectionDetector` (EN + PT-BR), `wrap_untrusted_text`, checksum-validated PII/secret redactors, zero-raw-secret invariant |
| [specs/004-batch-media-evals-spec.md](../specs/004-batch-media-evals-spec.md) | `BatchRunner` + `SQLiteCheckpointStore` + `FlightRecorder`, `MediaPreIndexer` + `prune_directory_lru`, `DualLayerEvaluator` + `UsageReportBuilder` |
