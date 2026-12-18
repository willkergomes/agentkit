"""Event-sourced UsageReportBuilder reconstructing totals from traces or ledger DB (Lesson 3)."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import ModelUsageStats, UsageReport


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
    clock: Callable[[], datetime] | None,
) -> UsageReport:
    by_model = tuple(buckets[m].to_stats(m) for m in sorted(buckets))
    return UsageReport(
        source=source,
        total_items=total_items,
        succeeded_items=succeeded_items,
        failed_items=failed_items,
        total_calls=sum(s.calls for s in by_model),
        total_repair_calls=sum(s.repair_calls for s in by_model),
        total_input_tokens=sum(s.input_tokens for s in by_model),
        total_cached_input_tokens=sum(s.cached_input_tokens for s in by_model),
        total_output_tokens=sum(s.output_tokens for s in by_model),
        total_thinking_tokens=sum(s.thinking_tokens for s in by_model),
        total_cost_usd=sum(s.total_cost_usd for s in by_model),
        by_model=by_model,
        generated_at_utc=_utc_now(clock),
    )


class UsageReportBuilder:
    """Reconstructs event-sourced usage reports without relying on in-memory counters."""

    @staticmethod
    def from_traces(
        traces: Iterable[Mapping[str, Any]],
        *,
        source: str = "traces",
        clock: Callable[[], datetime] | None = None,
    ) -> UsageReport:
        total_items = 0
        succeeded_items = 0
        failed_items = 0
        buckets: dict[str, _ModelAccumulator] = {}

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
                acc = buckets.setdefault(model, _ModelAccumulator())
                acc.calls += 1
                if kind == "repair":
                    acc.repair_calls += 1
                acc.input_tokens += int(event.get("input_tokens") or 0)
                acc.cached_input_tokens += int(event.get("cached_input_tokens") or 0)
                acc.output_tokens += int(event.get("output_tokens") or 0)
                acc.thinking_tokens += int(event.get("thinking_tokens") or 0)
                acc.total_cost_usd += float(event.get("cost_usd") or 0.0)
                acc.total_latency_ms += int(event.get("latency_ms") or 0)

        return _build_report(
            source=source,
            total_items=total_items,
            succeeded_items=succeeded_items,
            failed_items=failed_items,
            buckets=buckets,
            clock=clock,
        )

    @staticmethod
    def from_trace_dir(
        traces_dir: str | Path,
        *,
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
                clock=clock,
            )

        traces: list[Mapping[str, Any]] = []
        for path in sorted(p for p in root.glob("*.json") if p.is_file()):
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, Mapping):
                traces.append(raw)

        return UsageReportBuilder.from_traces(traces, source=source, clock=clock)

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
        total_rows = 0
        try:
            rows = conn.execute(
                """
                SELECT
                    model,
                    task_type,
                    actual_input_tokens,
                    actual_cached_tokens,
                    actual_output_tokens,
                    actual_thinking_tokens,
                    actual_cost_usd,
                    latency_ms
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
                acc.input_tokens += int(row["actual_input_tokens"] or 0)
                acc.cached_input_tokens += int(row["actual_cached_tokens"] or 0)
                acc.output_tokens += int(row["actual_output_tokens"] or 0)
                acc.thinking_tokens += int(row["actual_thinking_tokens"] or 0)
                acc.total_cost_usd += float(row["actual_cost_usd"] or 0.0)
                acc.total_latency_ms += int(row["latency_ms"] or 0)
        finally:
            conn.close()

        return _build_report(
            source=f"ledger_db:{target}",
            total_items=total_rows,
            succeeded_items=total_rows,
            failed_items=0,
            buckets=buckets,
            clock=clock,
        )
