"""Offline unit tests for Markdown report renderers."""

from __future__ import annotations

from datetime import UTC, datetime

from agentkit.evals import (
    CaseEvaluation,
    CheckResult,
    EvalSummary,
    ModelUsageStats,
    UsageReport,
    render_evaluation_markdown,
    render_usage_report_markdown,
)


def test_render_evaluation_markdown() -> None:
    summary = EvalSummary(
        total_cases=2,
        pass_count=1,
        warn_count=0,
        fail_count=1,
        pass_rate=0.5,
        by_check={"schema": {"PASS": 1, "WARN": 0, "FAIL": 1}},
        evaluations=(
            CaseEvaluation(
                case_id="c1",
                overall_verdict="PASS",
                checks=(CheckResult(name="schema", verdict="PASS"),),
                summary="L1=PASS",
            ),
            CaseEvaluation(
                case_id="c2",
                overall_verdict="FAIL",
                checks=(CheckResult(name="schema", verdict="FAIL"),),
                summary="L1=FAIL | bad",
            ),
        ),
    )
    md = render_evaluation_markdown(
        summary,
        title="Nightly Eval",
        metadata={"model": "gemini-fast"},
    )
    assert "# Nightly Eval" in md
    assert "**model**: gemini-fast" in md
    assert "| 2 | 1 | 0 | 1 | 50.0% |" in md
    assert "| schema | 1 | 0 | 1 |" in md
    assert "| c1 | PASS | L1=PASS |" in md
    assert "| c2 | FAIL | L1=FAIL \\| bad |" in md


def test_render_usage_report_markdown_with_and_without_models() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    report = UsageReport(
        source="trace_dir:/tmp",
        total_items=2,
        succeeded_items=2,
        failed_items=0,
        total_calls=3,
        total_repair_calls=1,
        total_input_tokens=200,
        total_cached_input_tokens=50,
        total_output_tokens=80,
        total_thinking_tokens=20,
        total_cost_usd=0.012345,
        by_model=(
            ModelUsageStats(
                model="gemini-fast",
                calls=3,
                repair_calls=1,
                input_tokens=200,
                cached_input_tokens=50,
                output_tokens=80,
                thinking_tokens=20,
                total_cost_usd=0.012345,
                avg_latency_ms=125.5,
            ),
        ),
        generated_at_utc=now,
    )
    md = render_usage_report_markdown(report, title="Run Usage")
    assert "# Run Usage" in md
    assert "$0.012345" in md
    assert "| gemini-fast | 3 | 1 | 200 | 50 | 80 | 20 | 125.5 | $0.012345 |" in md

    empty = UsageReport(
        source="empty",
        total_items=0,
        succeeded_items=0,
        failed_items=0,
        total_calls=0,
        total_repair_calls=0,
        total_input_tokens=0,
        total_cached_input_tokens=0,
        total_output_tokens=0,
        total_thinking_tokens=0,
        total_cost_usd=0.0,
        by_model=(),
        generated_at_utc=now,
    )
    md_empty = render_usage_report_markdown(empty)
    assert "| (none) | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | $0.000000 |" in md_empty
