"""Event-sourced UsageReportBuilder reconstructing totals from traces or ledger DB (Lesson 3)."""

from __future__ import annotations

import json
import sqlite3
from collections import deque
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import ModelUsageStats, UsageReport

_MOCK_EXACT = frozenset({"mock", "fake", "stub", "dummy"})
_MOCK_PREFIXES = ("mock_", "fake_", "stub_", "dummy_", "test_")


def _is_mock_model(model: str) -> bool:
    low = model.strip().lower()
    return low in _MOCK_EXACT or low.startswith(_MOCK_PREFIXES)


def _parse_epoch_utc(value: Any) -> float | None:
    if not value:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        dt = value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)
        return dt.timestamp()
    try:
        dt = datetime.fromisoformat(str(value))
        return (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)).timestamp()
    except ValueError:
        return None


def _compute_peak_metrics(
    timed_events: list[tuple[float, int]],
    total_calls: int,
) -> tuple[int, int, int]:
    """Return (peak_rpm_60s, peak_tpm_60s, projected_rpd_24h)."""
    if not timed_events:
        return 0, 0, total_calls

    ordered = sorted(timed_events, key=lambda pair: pair[0])
    window: deque[tuple[float, int]] = deque()
    running_tokens = 0
    peak_rpm = 0
    peak_tpm = 0

    for ts, tokens in ordered:
        window.append((ts, tokens))
        running_tokens += tokens
        while window and (ts - window[0][0]) >= 60.0:
            _, dropped_tokens = window.popleft()
            running_tokens -= dropped_tokens
        peak_rpm = max(peak_rpm, len(window))
        peak_tpm = max(peak_tpm, running_tokens)

    span_sec = ordered[-1][0] - ordered[0][0]
    if len(ordered) >= 2 and span_sec >= 60.0:
        projected_rpd = round(total_calls * (86_400.0 / span_sec))
    else:
        projected_rpd = total_calls

    return peak_rpm, peak_tpm, projected_rpd


@dataclass
class _ModelAccumulator:
    calls: int = 0
    repair_calls: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    total_cost_usd: float = 0.0
    total_latency_ms: int = 0

    def to_stats(self, model: str) -> ModelUsageStats:
        avg_lat = (self.total_latency_ms / self.calls) if self.calls > 0 else 0.0
        return ModelUsageStats(
            model=model,
            calls=self.calls,
            repair_calls=self.repair_calls,
            input_tokens=self.input_tokens,
            cached_input_tokens=self.cached_input_tokens,
            output_tokens=self.output_tokens,
            thinking_tokens=self.thinking_tokens,
            total_cost_usd=self.total_cost_usd,
            avg_latency_ms=avg_lat,
        )


def _utc_now(clock: Callable[[], datetime] | None) -> datetime:
    if clock is None:
        return datetime.now(UTC)
    dt = clock()
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _build_report(
    *,
    source: str,
    total_items: int,
    succeeded_items: int,
    failed_items: int,
    buckets: dict[str, _ModelAccumulator],
    timed_events: list[tuple[float, int]],
    clock: Callable[[], datetime] | None,
) -> UsageReport:
    by_model = tuple(buckets[m].to_stats(m) for m in sorted(buckets))
    total_calls = sum(s.calls for s in by_model)
    peak_rpm, peak_tpm, projected_rpd = _compute_peak_metrics(timed_events, total_calls)
    return UsageReport(
        source=source,
        total_items=total_items,
        succeeded_items=succeeded_items,
        failed_items=failed_items,
        total_calls=total_calls,
        total_repair_calls=sum(s.repair_calls for s in by_model),
        total_input_tokens=sum(s.input_tokens for s in by_model),
        total_cached_input_tokens=sum(s.cached_input_tokens for s in by_model),
        total_output_tokens=sum(s.output_tokens for s in by_model),
        total_thinking_tokens=sum(s.thinking_tokens for s in by_model),
        total_cost_usd=sum(s.total_cost_usd for s in by_model),
        by_model=by_model,
        generated_at_utc=_utc_now(clock),
        peak_rpm_60s=peak_rpm,
        peak_tpm_60s=peak_tpm,
        projected_rpd_24h=projected_rpd,
    )


class UsageReportBuilder:
    """Reconstructs event-sourced usage reports without relying on in-memory counters."""

    @staticmethod
    def from_traces(
        traces: Iterable[Mapping[str, Any]],
        *,
        source: str = "traces",
        exclude_mock_models: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> UsageReport:
        total_items = 0
        succeeded_items = 0
        failed_items = 0
        buckets: dict[str, _ModelAccumulator] = {}
        timed_events: list[tuple[float, int]] = []

        for trace in traces:
            total_items += 1
            status = str(trace.get("status") or "")
            if status == "succeeded":
                succeeded_items += 1
            elif status == "failed":
                failed_items += 1

            for event in trace.get("events") or ():
                kind = str(event.get("kind") or "")
                if kind not in ("llm_call", "repair"):
                    continue
                model = str(event.get("model") or "unknown")
                if exclude_mock_models and _is_mock_model(model):
                    continue
                acc = buckets.setdefault(model, _ModelAccumulator())
                acc.calls += 1
                if kind == "repair":
                    acc.repair_calls += 1
                in_tok = int(event.get("input_tokens") or 0)
                cached_tok = int(event.get("cached_input_tokens") or 0)
                out_tok = int(event.get("output_tokens") or 0)
                think_tok = int(event.get("thinking_tokens") or 0)
                acc.input_tokens += in_tok
                acc.cached_input_tokens += cached_tok
                acc.output_tokens += out_tok
                acc.thinking_tokens += think_tok
                acc.total_cost_usd += float(event.get("cost_usd") or 0.0)
                acc.total_latency_ms += int(event.get("latency_ms") or 0)

                ts_epoch = _parse_epoch_utc(event.get("timestamp_utc"))
                if ts_epoch is not None:
                    timed_events.append((ts_epoch, in_tok + cached_tok + out_tok + think_tok))

        return _build_report(
            source=source,
            total_items=total_items,
            succeeded_items=succeeded_items,
            failed_items=failed_items,
            buckets=buckets,
            timed_events=timed_events,
            clock=clock,
        )

    @staticmethod
    def from_trace_dir(
        traces_dir: str | Path,
        *,
        exclude_mock_models: bool = False,
        clock: Callable[[], datetime] | None = None,
    ) -> UsageReport:
        root = Path(traces_dir)
        source = f"trace_dir:{root}"
        if not root.exists():
            return _build_report(
                source=source,
                total_items=0,
                succeeded_items=0,
                failed_items=0,
                buckets={},
                timed_events=[],
                clock=clock,
            )

        traces: list[Mapping[str, Any]] = []
        for path in sorted(p for p in root.glob("*.json") if p.is_file()):
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                traces.append(raw)

        return UsageReportBuilder.from_traces(
            traces,
            source=source,
            exclude_mock_models=exclude_mock_models,
            clock=clock,
        )

    @staticmethod
    def from_ledger_db(
        db_path: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> UsageReport:
        target = Path(db_path)
        if not target.exists():
            raise FileNotFoundError(f"Ledger DB not found: {target}")

        uri = f"{target.resolve().as_uri()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        buckets: dict[str, _ModelAccumulator] = {}
        timed_events: list[tuple[float, int]] = []
        total_rows = 0
        try:
            cols = {
                str(r["name"])
                for r in conn.execute("PRAGMA table_info(call_events);").fetchall()
            }
            ts_select = ", ts_epoch" if "ts_epoch" in cols else ""
            rows = conn.execute(
                f"""
                SELECT
                    model,
                    task_type,
                    actual_input_tokens,
                    actual_cached_tokens,
                    actual_output_tokens,
                    actual_thinking_tokens,
                    actual_cost_usd,
                    latency_ms{ts_select}
                FROM call_events;
                """
            ).fetchall()
            for row in rows:
                total_rows += 1
                model = str(row["model"] or "unknown")
                task_type = str(row["task_type"] or "")
                acc = buckets.setdefault(model, _ModelAccumulator())
                acc.calls += 1
                if "repair" in task_type.lower():
                    acc.repair_calls += 1
                in_tok = int(row["actual_input_tokens"] or 0)
                cached_tok = int(row["actual_cached_tokens"] or 0)
                out_tok = int(row["actual_output_tokens"] or 0)
                think_tok = int(row["actual_thinking_tokens"] or 0)
                acc.input_tokens += in_tok
                acc.cached_input_tokens += cached_tok
                acc.output_tokens += out_tok
                acc.thinking_tokens += think_tok
                acc.total_cost_usd += float(row["actual_cost_usd"] or 0.0)
                acc.total_latency_ms += int(row["latency_ms"] or 0)
                if "ts_epoch" in cols and row["ts_epoch"] is not None:
                    timed_events.append(
                        (float(row["ts_epoch"]), in_tok + cached_tok + out_tok + think_tok)
                    )
        finally:
            conn.close()

        return _build_report(
            source=f"ledger_db:{target}",
            total_items=total_rows,
            succeeded_items=total_rows,
            failed_items=0,
            buckets=buckets,
            timed_events=timed_events,
            clock=clock,
        )
