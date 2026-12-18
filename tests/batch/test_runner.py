"""Offline unit tests for BatchRunner resume, fingerprint policy, caching order, and concurrency."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from agentkit.batch import (
    BatchConfig,
    BatchItem,
    BatchRunner,
    FileTraceStore,
    FingerprintMismatchError,
    RunFingerprint,
    SQLiteCheckpointStore,
    TraceRecorder,
    hash_text,
)


class _RecordingProcessor:
    def __init__(self, fail_ids: set[str] | None = None) -> None:
        self.fail_ids = fail_ids or set()
        self.seen_order: list[str] = []

    def process(self, item: BatchItem[int], recorder: TraceRecorder) -> Mapping[str, Any]:
        self.seen_order.append(item.item_id)
        recorder.record_llm_call(model="mock", input_tokens=10, output_tokens=5)
        if item.item_id in self.fail_ids:
            raise RuntimeError(f"boom on {item.item_id}")
        return {"doubled": item.payload * 2}


def _fp(mode: str = "mock", model: str = "mock-model") -> RunFingerprint:
    return RunFingerprint(
        mode=mode,
        model=model,
        prompt_hash=hash_text("prompt"),
        schema_version="v1",
    )


def test_cache_key_grouping_first_seen_order_and_original_output_order() -> None:
    proc = _RecordingProcessor()
    items = [
        BatchItem(item_id="a1", payload=1, cache_key="A"),
        BatchItem(item_id="b1", payload=2, cache_key="B"),
        BatchItem(item_id="a2", payload=3, cache_key="A"),
        BatchItem(item_id="c1", payload=4, cache_key="C"),
        BatchItem(item_id="b2", payload=5, cache_key="B"),
        BatchItem(item_id="n1", payload=6, cache_key=None),
    ]
    runner = BatchRunner(
        processor=proc,
        config=BatchConfig(concurrency=1, group_by_cache_key=True),
    )
    res = runner.run(items, fingerprint=_fp())
    assert proc.seen_order == ["a1", "a2", "b1", "b2", "c1", "n1"]
    assert tuple(o.item_id for o in res.outcomes) == ("a1", "b1", "a2", "c1", "b2", "n1")

    # Verify first-seen order (B before A) rather than alphabetical.
    proc2 = _RecordingProcessor()
    items2 = [
        BatchItem(item_id="b1", payload=1, cache_key="B"),
        BatchItem(item_id="a1", payload=2, cache_key="A"),
        BatchItem(item_id="b2", payload=3, cache_key="B"),
        BatchItem(item_id="n1", payload=4, cache_key=None),
    ]
    BatchRunner(
        processor=proc2,
        config=BatchConfig(concurrency=1, group_by_cache_key=True),
    ).run(items2, fingerprint=_fp())
    assert proc2.seen_order == ["b1", "b2", "a1", "n1"]


def test_resume_and_fingerprint_mismatch_guard(tmp_path: Path) -> None:
    ckpt = SQLiteCheckpointStore(tmp_path / "ckpt.sqlite")
    traces = FileTraceStore(tmp_path / "traces")
    items = [
        BatchItem(item_id="i1", payload=1),
        BatchItem(item_id="i2", payload=2),
        BatchItem(item_id="i3", payload=3),
    ]
    fp_v1 = _fp(mode="live", model="model-v1")
    fp_v2 = _fp(mode="live", model="model-v2")

    try:
        # Run 1 completes 3/3.
        proc1 = _RecordingProcessor()
        r1 = BatchRunner(
            processor=proc1,
            checkpoint_store=ckpt,
            trace_store=traces,
            config=BatchConfig(concurrency=1, resume=True),
        ).run(items, fingerprint=fp_v1)
        assert r1.succeeded_count == 3
        assert r1.resumed_count == 0
        assert r1.executed_count == 3

        # Run 2 with same fingerprint resumes 3/3 (0 processor calls) & attaches traces.
        proc2 = _RecordingProcessor()
        r2 = BatchRunner(
            processor=proc2,
            checkpoint_store=ckpt,
            trace_store=traces,
            config=BatchConfig(concurrency=1, resume=True),
        ).run(items, fingerprint=fp_v1)
        assert proc2.seen_order == []
        assert r2.resumed_count == 3
        assert r2.executed_count == 0
        assert all(o.trace is not None for o in r2.outcomes)

        # Run 3 with changed model under ignore_stale executes 3/3 fresh.
        proc3 = _RecordingProcessor()
        r3 = BatchRunner(
            processor=proc3,
            checkpoint_store=ckpt,
            trace_store=traces,
            config=BatchConfig(concurrency=1, resume=True, fingerprint_mismatch_policy="ignore_stale"),
        ).run(items, fingerprint=fp_v2)
        assert len(proc3.seen_order) == 3
        assert r3.resumed_count == 0
        assert r3.succeeded_count == 3

        # Run 4 with changed fingerprint under error policy raises FingerprintMismatchError.
        with pytest.raises(FingerprintMismatchError):
            BatchRunner(
                processor=_RecordingProcessor(),
                checkpoint_store=ckpt,
                config=BatchConfig(resume=True, fingerprint_mismatch_policy="error"),
            ).run(items, fingerprint=_fp(mode="other", model="model-v3"))

        # resume=False clears existing checkpoint for the target fingerprint.
        proc5 = _RecordingProcessor()
        r5 = BatchRunner(
            processor=proc5,
            checkpoint_store=ckpt,
            config=BatchConfig(concurrency=1, resume=False),
        ).run(items, fingerprint=fp_v1)
        assert len(proc5.seen_order) == 3
        assert r5.resumed_count == 0
    finally:
        ckpt.close()


def test_failure_isolation_and_partial_resume(tmp_path: Path) -> None:
    ckpt = SQLiteCheckpointStore(tmp_path / "ckpt.sqlite")
    traces = FileTraceStore(tmp_path / "traces")
    items = [
        BatchItem(item_id="i1", payload=1),
        BatchItem(item_id="i2", payload=2),
        BatchItem(item_id="i3", payload=3),
    ]
    try:
        proc1 = _RecordingProcessor(fail_ids={"i2"})
        r1 = BatchRunner(
            processor=proc1,
            checkpoint_store=ckpt,
            trace_store=traces,
            config=BatchConfig(concurrency=1, resume=True),
        ).run(items, fingerprint=_fp())
        assert r1.succeeded_count == 2
        assert r1.failed_count == 1
        assert r1.failed_item_ids == ("i2",)
        assert "i2" not in ckpt.load_completed(_fp().digest)
        failed_trace = traces.load_trace("i2")
        assert failed_trace is not None and failed_trace.status == "failed"
        assert failed_trace.events[-1].kind == "error"

        # Next resume run only re-executes failed i2.
        proc2 = _RecordingProcessor()
        r2 = BatchRunner(
            processor=proc2,
            checkpoint_store=ckpt,
            trace_store=traces,
            config=BatchConfig(concurrency=1, resume=True),
        ).run(items, fingerprint=_fp())
        assert proc2.seen_order == ["i2"]
        assert r2.resumed_count == 2
        assert r2.succeeded_count == 1
        assert r2.failed_count == 0
        assert tuple(o.status for o in r2.outcomes) == ("resumed", "succeeded", "resumed")
    finally:
        ckpt.close()


def test_fail_fast_duplicate_ids_and_callable_processor() -> None:
    proc = _RecordingProcessor(fail_ids={"i1"})
    items = [
        BatchItem(item_id="i1", payload=1),
        BatchItem(item_id="i2", payload=2),
        BatchItem(item_id="i3", payload=3),
    ]
    res = BatchRunner(
        processor=proc,
        config=BatchConfig(concurrency=1, fail_fast=True, group_by_cache_key=False),
    ).run(items, fingerprint=_fp())
    assert proc.seen_order == ["i1"]
    assert res.failed_count == 3
    assert res.outcomes[1].error == "Aborted due to fail_fast"

    # Callable processor support
    callable_res = BatchRunner(
        processor=lambda item, rec: {"val": item.payload + 10},
        config=BatchConfig(concurrency=1),
    ).run([BatchItem("x", 5)], fingerprint=_fp())
    assert callable_res.outcomes[0].result == {"val": 15}

    with pytest.raises(ValueError, match="Duplicate item_id"):
        BatchRunner(processor=proc).run(
            [BatchItem("dup", 1), BatchItem("dup", 2)],
            fingerprint=_fp(),
        )


def test_multithreaded_execution_no_lost_checkpoints_or_traces(tmp_path: Path) -> None:
    ckpt = SQLiteCheckpointStore(tmp_path / "ckpt.sqlite")
    traces = FileTraceStore(tmp_path / "traces")
    items = [BatchItem(item_id=f"item-{i}", payload=i, cache_key=f"g{i % 3}") for i in range(20)]
    fp = _fp()
    try:
        res = BatchRunner(
            processor=_RecordingProcessor(),
            checkpoint_store=ckpt,
            trace_store=traces,
            config=BatchConfig(concurrency=4, resume=True, group_by_cache_key=True),
        ).run(items, fingerprint=fp)
        assert res.total_items == 20
        assert res.succeeded_count == 20
        assert res.failed_count == 0
        assert tuple(o.item_id for o in res.outcomes) == tuple(f"item-{i}" for i in range(20))
        assert len(ckpt.load_completed(fp.digest)) == 20
        assert len(list(traces.iter_traces())) == 20
    finally:
        ckpt.close()
