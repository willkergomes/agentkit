"""Markdown report renderers for evaluation summaries and usage reports."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .models import EvalSummary, UsageReport


def _esc(text: str) -> str:
    return text.replace("\r\n", " ").replace("\n", " ").replace("|", r"\|")


def render_evaluation_markdown(
    summary: EvalSummary,
    *,
    title: str = "Evaluation Report",
    metadata: Mapping[str, Any] | None = None,
) -> str:
    """Render an EvalSummary as a clean GitHub-flavored Markdown report."""
    lines: list[str] = [f"# {title}", ""]

    if metadata:
        for key, value in metadata.items():
            lines.append(f"- **{key}**: {value}")
        lines.append("")

    lines.extend(
        [
            "## Summary",
            "",
            "| Total | PASS | WARN | FAIL | Pass Rate |",
            "| ---: | ---: | ---: | ---: | ---: |",
            (
                f"| {summary.total_cases} | {summary.pass_count} | "
                f"{summary.warn_count} | {summary.fail_count} | "
                f"{summary.pass_rate * 100:.1f}% |"
            ),
            "",
        ]
    )

    if summary.by_check:
        lines.extend(
            [
                "## By Check",
                "",
                "| Check | PASS | WARN | FAIL |",
                "| --- | ---: | ---: | ---: |",
            ]
        )
        for check_name in sorted(summary.by_check):
            counts = summary.by_check[check_name]
            lines.append(
                f"| {_esc(check_name)} | {counts.get('PASS', 0)} | "
                f"{counts.get('WARN', 0)} | {counts.get('FAIL', 0)} |"
            )
        lines.append("")

    lines.extend(
        [
            "## Cases",
            "",
            "| Case ID | Verdict | Summary |",
            "| --- | --- | --- |",
        ]
    )
    if summary.evaluations:
        for ev in summary.evaluations:
            lines.append(
                f"| {_esc(ev.case_id)} | {ev.overall_verdict} | {_esc(ev.summary)} |"
            )
    else:
        lines.append("| (none) | - | - |")

    return "\n".join(lines) + "\n"


def render_usage_report_markdown(
    report: UsageReport,
    *,
    title: str = "Usage Report",
) -> str:
    """Render an event-sourced UsageReport as a clean GitHub-flavored Markdown report."""
    lines: list[str] = [
        f"# {title}",
        "",
        f"- **Source**: `{report.source}`",
        f"- **Generated (UTC)**: `{report.generated_at_utc.isoformat()}`",
        f"- **Peak RPM (60s)**: {report.peak_rpm_60s} | **Peak TPM (60s)**: {report.peak_tpm_60s} | **Projected RPD (24h)**: {report.projected_rpd_24h}",
        "",
        "## Totals",
        "",
        "| Items | Succeeded | Failed | Calls | Repair Calls | Input | Cached | Output | Thinking | Cost (USD) |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| {report.total_items} | {report.succeeded_items} | {report.failed_items} | "
            f"{report.total_calls} | {report.total_repair_calls} | "
            f"{report.total_input_tokens} | {report.total_cached_input_tokens} | "
            f"{report.total_output_tokens} | {report.total_thinking_tokens} | "
            f"${report.total_cost_usd:.6f} |"
        ),
        "",
        "## By Model",
        "",
        "| Model | Calls | Repair Calls | Input | Cached | Output | Thinking | Avg Latency (ms) | Cost (USD) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    if report.by_model:
        for stats in report.by_model:
            lines.append(
                f"| {_esc(stats.model)} | {stats.calls} | {stats.repair_calls} | "
                f"{stats.input_tokens} | {stats.cached_input_tokens} | "
                f"{stats.output_tokens} | {stats.thinking_tokens} | "
                f"{stats.avg_latency_ms:.1f} | ${stats.total_cost_usd:.6f} |"
            )
    else:
        lines.append("| (none) | 0 | 0 | 0 | 0 | 0 | 0 | 0.0 | $0.000000 |")

    return "\n".join(lines) + "\n"
