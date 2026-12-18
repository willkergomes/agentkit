"""Offline unit tests for RingBufferJsonlTraceStore."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from agentkit.batch import FlightRecorder, RingBufferJsonlTraceStore, TraceStore


def test_ring_buffer_rotates_atomically_and_skips_corrupted_lines(tmp_path: Path) -> None:
    log_file = tmp_path / "traces.jsonl"
    store = RingBufferJsonlTraceStore(log_file, max_lines=3, enabled=True)
    assert isinstance(store, TraceStore)
    now = datetime(2026, 6, 15, 12, 0, tzinfo=UTC)

    # Record 5 items (including duplicate item_id to check latest lookup).
    for item_id, toks in (("i1", 10), ("i2", 20), ("i3", 30), ("i2", 40), ("i4", 50)):
        rec = FlightRecorder(item_id, "fp-1", clock=lambda: now)
        rec.record_llm_call(model="m1", input_tokens=toks)
        store.record_trace(rec.finalize("succeeded"))

    # Zero leftover temp files.
    assert list(tmp_path.glob("*.tmp")) == []

    traces = list(store.iter_traces())
    assert [t.item_id for t in traces] == ["i3", "i2", "i4"]
    latest_i2 = store.load_trace("i2")
    assert latest_i2 is not None
    assert latest_i2.events[0].input_tokens == 40
    assert store.load_trace("i1") is None

    # Append a blank and malformed line; iter_traces skips both gracefully.
    with log_file.open("a", encoding="utf-8") as handle:
        handle.write("\n{corrupted json\n")
    assert [t.item_id for t in store.iter_traces()] == ["i3", "i2", "i4"]


def test_ring_buffer_disabled_writes_nothing(tmp_path: Path) -> None:
    log_file = tmp_path / "disabled.jsonl"
    store = RingBufferJsonlTraceStore(log_file, max_lines=5, enabled=False)
    rec = FlightRecorder("i1", "fp-1")
    store.record_trace(rec.finalize("succeeded"))
    assert not log_file.exists()
    assert list(store.iter_traces()) == []
