"""Offline unit tests for FlightRecorder and atomic FileTraceStore."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from agentkit.batch import (
    FileTraceStore,
    FlightRecorder,
    ItemTrace,
    TraceRecorder,
    TraceStore,
)


class _StepClock:
    def __init__(self, start: datetime, step_ms: int = 250) -> None:
        self._now = start
        self._step = timedelta(milliseconds=step_ms)

    def __call__(self) -> datetime:
        val = self._now
        self._now = self._now + self._step
        return val


def test_flight_recorder_and_trace_round_trip(tmp_path: Path) -> None:
    start = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)
    clock = _StepClock(start, step_ms=250)
    recorder = FlightRecorder("camp/1:case 2", "fp-123", clock=clock)
    assert isinstance(recorder, TraceRecorder)

    recorder.record_tool_call(name="lookup", latency_ms=15, metadata={"rows": 3})
    recorder.record_llm_call(
        name="generate",
        model="gemini-fast",
        input_tokens=100,
        cached_input_tokens=40,
        output_tokens=50,
        thinking_tokens=20,
        cost_usd=0.002,
        latency_ms=200,
    )
    recorder.record_repair(
        model="gemini-fast",
        input_tokens=30,
        output_tokens=10,
        latency_ms=80,
    )
    recorder.record_error(message="soft warning", name="check")

    trace = recorder.finalize("succeeded", metadata={"env": "test"})
    # 5 clock ticks after start: 4 events + finalize -> 1250ms exact
    assert trace.elapsed_ms == 1250
    assert len(trace.events) == 4
    assert trace.events[0].kind == "tool_call"
    assert trace.events[1].kind == "llm_call"
    assert trace.events[2].kind == "repair"
    assert trace.events[3].kind == "error"

    traces_dir = tmp_path / "traces"
    store = FileTraceStore(traces_dir)
    assert isinstance(store, TraceStore)
    store.record_trace(trace)

    # Create a stray .tmp file to verify iter_traces ignores it.
    (traces_dir / "ignored.tmp").write_text("partial", encoding="utf-8")

    loaded = store.load_trace("camp/1:case 2")
    assert loaded is not None
    assert loaded.item_id == "camp/1:case 2"
    assert loaded.run_fingerprint == "fp-123"
    assert loaded.status == "succeeded"
    assert loaded.metadata == {"env": "test"}
    assert loaded.elapsed_ms == 1250
    assert len(loaded.events) == 4
    assert loaded.events[1].input_tokens == 100
    assert loaded.events[1].cached_input_tokens == 40

    # No leftover temp files created by record_trace (only our stray ignored.tmp).
    assert [p.name for p in traces_dir.glob("*.tmp")] == ["ignored.tmp"]
    assert store.load_trace("does-not-exist") is None
    assert [t.item_id for t in store.iter_traces()] == ["camp/1:case 2"]


def test_safe_item_id_uses_clean_filename(tmp_path: Path) -> None:
    now = datetime(2026, 6, 15, 14, 0, tzinfo=UTC)
    recorder = FlightRecorder("case_001.ok-a", "fp-1", clock=lambda: now)
    trace = recorder.finalize("succeeded")

    traces_dir = tmp_path / "traces"
    store = FileTraceStore(traces_dir)
    store.record_trace(trace)

    assert (traces_dir / "case_001.ok-a.json").exists()


def test_item_trace_dict_round_trip() -> None:
    now = datetime(2026, 6, 15, 14, 30, tzinfo=UTC)
    recorder = FlightRecorder("item-1", "fp-1", clock=lambda: now)
    recorder.record_llm_call(model="m1", input_tokens=10, output_tokens=5)
    original = recorder.finalize("failed", error="boom")

    rehydrated = ItemTrace.from_dict(original.to_dict())
    assert rehydrated == original
