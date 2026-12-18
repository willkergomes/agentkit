"""Offline unit tests for event-sourced UsageReportBuilder."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agentkit.evals import UsageReportBuilder


def test_from_traces_aggregates_llm_and_repair_only() -> None:
    fixed_now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    traces = [
        {
            "item_id": "i1",
            "status": "succeeded",
            "events": [
                {"kind": "tool_call", "model": "", "latency_ms": 10},
                {
                    "kind": "llm_call",
                    "model": "model-b",
                    "input_tokens": 100,
                    "cached_input_tokens": 20,
                    "output_tokens": 40,
                    "thinking_tokens": 10,
                    "cost_usd": 0.01,
                    "latency_ms": 200,
                },
                {
                    "kind": "repair",
                    "model": "model-a",
                    "input_tokens": 50,
                    "cached_input_tokens": 0,
                    "output_tokens": 15,
                    "thinking_tokens": 5,
                    "cost_usd": 0.002,
                    "latency_ms": 100,
                },
            ],
        },
        {
            "item_id": "i2",
            "status": "failed",
            "events": [
                {
                    "kind": "llm_call",
                    "model": "model-a",
                    "input_tokens": 80,
                    "cached_input_tokens": 10,
                    "output_tokens": 30,
                    "thinking_tokens": 0,
                    "cost_usd": 0.004,
                    "latency_ms": 300,
                },
                {"kind": "error", "model": "model-a", "metadata": {"message": "boom"}},
            ],
        },
    ]

    report = UsageReportBuilder.from_traces(traces, source="unit", clock=lambda: fixed_now)
    assert report.source == "unit"
    assert report.generated_at_utc == fixed_now
    assert report.total_items == 2
    assert report.succeeded_items == 1
    assert report.failed_items == 1
    assert report.total_calls == 3
    assert report.total_repair_calls == 1
    assert report.total_input_tokens == 230
    assert report.total_cached_input_tokens == 30
    assert report.total_output_tokens == 85
    assert report.total_thinking_tokens == 15
    assert report.total_cost_usd == pytest.approx(0.016)
    assert [m.model for m in report.by_model] == ["model-a", "model-b"]
    ma, mb = report.by_model
    assert ma.calls == 2 and ma.repair_calls == 1 and ma.avg_latency_ms == 200.0
    assert mb.calls == 1 and mb.repair_calls == 0 and mb.avg_latency_ms == 200.0


def test_from_trace_dir_ignores_tmp_and_handles_missing(tmp_path: Path) -> None:
    missing = UsageReportBuilder.from_trace_dir(tmp_path / "nope")
    assert missing.total_items == 0
    assert missing.total_calls == 0
    assert missing.by_model == ()

    traces_dir = tmp_path / "traces"
    traces_dir.mkdir()
    (traces_dir / "a.json").write_text(
        json.dumps(
            {
                "item_id": "a",
                "status": "succeeded",
                "events": [
                    {
                        "kind": "llm_call",
                        "model": "m1",
                        "input_tokens": 25,
                        "output_tokens": 10,
                        "cost_usd": 0.001,
                        "latency_ms": 50,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (traces_dir / "partial.tmp").write_text("{broken", encoding="utf-8")

    report = UsageReportBuilder.from_trace_dir(traces_dir)
    assert report.total_items == 1
    assert report.total_calls == 1
    assert report.total_input_tokens == 25


def test_from_ledger_db_read_only_and_missing_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        UsageReportBuilder.from_ledger_db(tmp_path / "missing.sqlite")

    db_path = tmp_path / "ledger.sqlite"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE call_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                model TEXT NOT NULL,
                task_type TEXT NOT NULL,
                actual_input_tokens INTEGER NOT NULL,
                actual_cached_tokens INTEGER NOT NULL,
                actual_output_tokens INTEGER NOT NULL,
                actual_thinking_tokens INTEGER NOT NULL,
                actual_cost_usd REAL NOT NULL,
                latency_ms INTEGER NOT NULL
            );
            """
        )
        conn.executemany(
            """
            INSERT INTO call_events (
                model, task_type, actual_input_tokens, actual_cached_tokens,
                actual_output_tokens, actual_thinking_tokens, actual_cost_usd, latency_ms
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            [
                ("gemini-flash", "extract", 100, 30, 50, 10, 0.01, 150),
                ("gemini-flash", "json_repair", 40, 0, 20, 5, 0.002, 90),
            ],
        )
        conn.commit()
    finally:
        conn.close()

    report = UsageReportBuilder.from_ledger_db(db_path)
    assert report.total_calls == 2
    assert report.total_repair_calls == 1
    assert report.total_input_tokens == 140
    assert report.total_cached_input_tokens == 30
    assert report.total_output_tokens == 70
    assert report.total_thinking_tokens == 15
    assert report.total_cost_usd == pytest.approx(0.012)
    assert report.by_model[0].model == "gemini-flash"
    assert report.by_model[0].avg_latency_ms == 120.0
