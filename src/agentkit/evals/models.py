"""Domain-agnostic data models for agentkit.evals."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

Verdict = Literal["PASS", "WARN", "FAIL"]
JudgeFailPolicy = Literal["downgrade_to_warn", "fail"]


@dataclass(frozen=True)
class EvalCase:
    """Single item submitted to DualLayerEvaluator."""

    case_id: str
    input_data: Mapping[str, Any]
    output_data: Mapping[str, Any] | None
    expected_data: Mapping[str, Any] | None = None
    trace: Mapping[str, Any] | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CheckResult:
    """Outcome of a single Layer 1 deterministic check."""

    name: str
    verdict: Verdict
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    score: float | None = None
    summary: str = ""


@dataclass(frozen=True)
class JudgeResult:
    """Outcome of an optional Layer 2 rubric/judge evaluation."""

    verdict: Verdict
    score: float | None = None
    summary: str = ""
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CaseEvaluation:
    """Combined Layer 1 + Layer 2 evaluation result for a single case."""

    case_id: str
    overall_verdict: Verdict
    checks: tuple[CheckResult, ...]
    judge: JudgeResult | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    summary: str = ""


@dataclass(frozen=True)
class EvalSummary:
    """Aggregated evaluation summary across a batch of EvalCases."""

    total_cases: int
    pass_count: int
    warn_count: int
    fail_count: int
    pass_rate: float
    by_check: Mapping[str, Mapping[str, int]]
    evaluations: tuple[CaseEvaluation, ...]


@dataclass(frozen=True)
class ModelUsageStats:
    """Event-sourced token, cost, and latency rollup for a single model."""

    model: str
    calls: int
    repair_calls: int
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    thinking_tokens: int
    total_cost_usd: float
    avg_latency_ms: float


@dataclass(frozen=True)
class UsageReport:
    """Event-sourced usage report reconstructed from traces or a SQLite ledger DB."""

    source: str
    total_items: int
    succeeded_items: int
    failed_items: int
    total_calls: int
    total_repair_calls: int
    total_input_tokens: int
    total_cached_input_tokens: int
    total_output_tokens: int
    total_thinking_tokens: int
    total_cost_usd: float
    by_model: tuple[ModelUsageStats, ...]
    generated_at_utc: datetime
    peak_rpm_60s: int = 0
    peak_tpm_60s: int = 0
    projected_rpd_24h: int = 0
