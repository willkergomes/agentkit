# Roadmap & Evolution Log

This document tracks planned evolutions, candidate tweaks, and their trade-offs as `agentkit` matures across waves.

## Wave Plan

### Wave 1 — `agentkit.budget` (Current)
- Core models, PEP 544 protocols, pre-flight estimator (text + multimodal + cache discount), SQLite WAL ledger with reservations and EWMA/quantile calibration, per-profile circuit breaker, `BudgetRouter`, and stdlib `GeminiRESTProvider`.
- Phase 3: Offline `pytest` suite (zero token spend).
- Phase 4: Zero-token routing simulation (`examples/simulate_routing.py`) and selective vendoring CLI (`tools/vendor.py`).

### Wave 2 — Reliability & Throughput Modules
- `agentkit.structured`: `PipeTableSerializer`, `Normalize -> Verify -> Repair` pipeline with optional `pydantic` integration.
- `agentkit.batch`: `BatchRunner`, deterministic fingerprint checkpointing (SQLite), `FlightRecorder` trace capture.
- `agentkit.media`: SHA-256 `MediaPreIndexer` with content-addressed metadata cache.

### Wave 3 — Evaluation & Observability
- `agentkit.evals`: `DualLayerEvaluator` (deterministic assertions + rubric/judge layer), trace-based `UsageReport`.

## Candidate Tweaks & Trade-Offs (`agentkit.budget` Backlog)

| # | Tweak | Benefit | Trade-Off / Cost | Target |
| --- | --- | --- | --- | --- |
| 1 | **Shared quota groups** (`quota_group_id` on `AccountProfile`) | Accurately models multiple models sharing one API project RPM/TPD/monthly spend cap | Slightly more complex SQL aggregation and reservation accounting | Wave 1.1 |
| 2 | **Dynamic `safety_margin`** | Tightens margin automatically as `calibration_samples` grows (e.g., `0.75` cold-start → `0.92` calibrated) | Must guard against sudden prompt distribution shifts | Wave 1.1 |
| 3 | **Reservation heartbeat / renew** | Prevents long streaming or multi-turn tool calls from expiring reservations mid-flight | Adds a tiny write call on long executions | Wave 1.1 |
| 4 | **Additional provider adapters** (`openai_rest`, `anthropic_rest`) | Uniform header parsing (`x-ratelimit-*`, `anthropic-ratelimit-*`) and error taxonomy across providers | More test fixtures to maintain per provider API version | Wave 1.2 |
| 5 | **Equal-priority load balancing** (round-robin / weighted / EWMA latency) | Smooths load across multiple free-tier keys instead of hammering account #1 until saturation | Less deterministic decision traces unless seeded/persisted | Wave 1.2 |
| 6 | **Cost-aware model downgrade ladder** | Explicit fallback mapping (e.g. `reasoning-model -> fast-model`) alongside `thinking_level` downgrade | Callers must declare task quality tolerance (`allow_model_downgrade`) | Wave 1.2 |
| 7 | **Distributed `QuotaLedger` backend** (Postgres / Redis) | Multi-pod / multi-host admission control sharing global quotas | External runtime dependency (strictly an optional extra) | Wave 2+ |
| 8 | **Async provider/router wrapper** (`httpx` extra) | High-concurrency non-blocking I/O | Dual sync/async surface area to keep in parity | Wave 2+ |
| 9 | **Token calibration drift alerts** | Flags when `input_ratio_ewma` shifts beyond threshold (e.g. after tokenizer/model update) | Minor callback/hook API surface on `BudgetRouter` | Wave 2+ |
| 10 | **Persistent wait queue / pacer** | Smooths bursts without callers writing sleep loops | Slightly higher orchestration complexity | Wave 3 |

## Decision Log

- **2026-12-18 — ADR-001 (Stdlib-first core + SQLite WAL)**: Chosen so `agentkit.budget` can be dropped into hackathons, scripts, and services with zero dependency conflicts while surviving Ctrl+C/restarts.
- **2026-12-18 — ADR-002 (Parameterizable trade-offs)**: `rate_limit_policy`, `header_mode`, `quota_reset_tz`, `daily_window_mode`, `reserve_on_allow`, and `enable_thinking_downgrade` are exposed with safe conservative defaults so callers tune latency vs cost vs strictness explicitly.
- **2026-12-18 — ADR-003 (Windows timezone resilience)**: `America/Los_Angeles` uses `zoneinfo` when available and falls back to exact stdlib US-DST math when `tzdata` is not installed.
