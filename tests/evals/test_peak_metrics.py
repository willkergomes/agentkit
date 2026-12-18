"""Offline unit tests for UsageReportBuilder peak metrics and mock model filtering."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from agentkit.evals import UsageReportBuilder, render_usage_report_markdown


def test_peak_rpm_tpm_projected_rpd_and_mock_filter() -> None:
    t0 = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    traces = [
        {
            "item_id": "i1",
            "status": "succeeded",
            "events": [
                {
                    "kind": "llm_call",
                    "model": "gemini-4-hydrogen",
                    "timestamp_utc": t0.isoformat(),
                    "input_tokens": 100,
                    "output_tokens": 50,
                    "cost_usd": 0.001,
                    "latency_ms": 100,
                },
                {
                    "kind": "llm_call",
                    "model": "gemini-4-hydrogen",
                    "timestamp_utc": (t0 + timedelta(seconds=20)).isoformat(),
                    "input_tokens": 200,
                    "output_tokens": 100,
                    "cost_usd": 0.002,
                    "latency_ms": 120,
                },
                {
                    "kind": "repair",
                    "model": "mock_gemini",
                    "timestamp_utc": (t0 + timedelta(seconds=25)).isoformat(),
                    "input_tokens": 9_000,
                    "output_tokens": 1_000,
                    "cost_usd": 9.0,
                    "latency_ms": 10,
                },
                {
                    "kind": "llm_call",
                    "model": "gemini-4-hydrogen",
                    "timestamp_utc": (t0 + timedelta(seconds=40)).isoformat(),
                    "input_tokens": 150,
                    "output_tokens": 50,
                    "cost_usd": 0.001,
                    "latency_ms": 110,
                },
                {
                    "kind": "llm_call",
                    "model": "fake",
                    "timestamp_utc": (t0 + timedelta(seconds=50)).isoformat(),
                    "input_tokens": 500,
                    "output_tokens": 500,
                    "cost_usd": 1.0,
                    "latency_ms": 5,
                },
                # 120s later: outside the first 60s burst window.
                {
                    "kind": "llm_call",
                    "model": "gemini-4-hydrogen",
                    "timestamp_utc": (t0 + timedelta(seconds=120)).isoformat(),
                    "input_tokens": 50,
                    "output_tokens": 50,
                    "cost_usd": 0.0005,
                    "latency_ms": 90,
                },
            ],
        }
    ]

    report = UsageReportBuilder.from_traces(traces, exclude_mock_models=True)
    assert report.total_calls == 4
    assert [m.model for m in report.by_model] == ["gemini-4-hydrogen"]
    # Burst window at t0..t0+40s has 3 calls and (150 + 300 + 200) = 650 tokens.
    assert report.peak_rpm_60s == 3
    assert report.peak_tpm_60s == 650
    # 4 calls over 120s span -> round(4 * (86400 / 120)) = 2880 calls/day.
    assert report.projected_rpd_24h == 2880

    md = render_usage_report_markdown(report)
    assert "**Peak RPM (60s)**: 3" in md
    assert "**Peak TPM (60s)**: 650" in md
    assert "**Projected RPD (24h)**: 2880" in md
