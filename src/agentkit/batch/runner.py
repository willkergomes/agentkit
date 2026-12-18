"""Concurrent BatchRunner with fingerprint checkpoint resume and cache-key grouping."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from typing import Any

from .checkpoint import FingerprintMismatchError
from .models import (
    BatchConfig,
    BatchItem,
    BatchResult,
    ItemOutcome,
    RunFingerprint,
)
from .protocols import CheckpointStore, ItemProcessor, TraceRecorder, TraceStore
from .recorder import FlightRecorder

ProcessorFn = Callable[[BatchItem[Any], TraceRecorder], Mapping[str, Any]]


class BatchRunner:
    """Executes isolated per-item processors concurrently with durable resume and tracing."""

    def __init__(
        self,
        *,
        processor: ItemProcessor[Any] | ProcessorFn,
        checkpoint_store: CheckpointStore | None = None,
        trace_store: TraceStore | None = None,
        config: BatchConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.processor = processor
        self.checkpoint_store = checkpoint_store
        self.trace_store = trace_store
        self.config = config or BatchConfig()
        self._clock = clock or (lambda: datetime.now(UTC))

    def _invoke_processor(
        self,
        item: BatchItem[Any],
        recorder: TraceRecorder,
    ) -> Mapping[str, Any]:
        if isinstance(self.processor, ItemProcessor):
            return self.processor.process(item, recorder)
        return self.processor(item, recorder)

    def _order_pending(self, pending: list[BatchItem[Any]]) -> list[BatchItem[Any]]:
        if not self.config.group_by_cache_key:
            return pending
        # Stable first-seen group ordering by cache_key; None items placed at the end.
        # Preserves 1 isolated processor call per item for Implicit Context Caching.
        group_order: dict[str, int] = {}
        for item in pending:
            if item.cache_key is not None and item.cache_key not in group_order:
                group_order[item.cache_key] = len(group_order)
        none_rank = len(group_order)
        return sorted(
            pending,
            key=lambda item: none_rank if item.cache_key is None else group_order[item.cache_key],
        )

    def _execute_one(
        self,
        item: BatchItem[Any],
        fp_digest: str,
        stop_event: threading.Event,
    ) -> ItemOutcome:
        if self.config.fail_fast and stop_event.is_set():
            return ItemOutcome(
                item_id=item.item_id,
                status="failed",
                result=None,
                trace=None,
                error="Aborted due to fail_fast",
            )

        recorder = FlightRecorder(item.item_id, fp_digest, clock=self._clock)
        try:
            result = self._invoke_processor(item, recorder)
            trace = recorder.finalize("succeeded")
            if self.trace_store is not None:
                self.trace_store.record_trace(trace)
            if self.checkpoint_store is not None:
                self.checkpoint_store.save_item(fp_digest, item.item_id, result)
            return ItemOutcome(
                item_id=item.item_id,
                status="succeeded",
                result=dict(result),
                trace=trace,
                error=None,
            )
        except Exception as exc:  # noqa: BLE001 — isolate per-item failure into trace/outcome
            err_msg = str(exc)
            recorder.record_error(message=err_msg, name="item_processor")
            trace = recorder.finalize("failed", error=err_msg)
            if self.trace_store is not None:
                self.trace_store.record_trace(trace)
            if self.config.fail_fast:
                stop_event.set()
            return ItemOutcome(
                item_id=item.item_id,
                status="failed",
                result=None,
                trace=trace,
                error=err_msg,
            )

    def run(
        self,
        items: Sequence[BatchItem[Any]],
        *,
        fingerprint: RunFingerprint,
    ) -> BatchResult:
        t0 = time.monotonic()
        fp_digest = fingerprint.digest

        seen_ids: set[str] = set()
        for item in items:
            if item.item_id in seen_ids:
                raise ValueError(f"Duplicate item_id in batch: {item.item_id!r}")
            seen_ids.add(item.item_id)

        completed: dict[str, dict[str, Any]] = {}
        if self.checkpoint_store is not None:
            if not self.config.resume:
                self.checkpoint_store.clear(fp_digest)
            else:
                stored_fps = self.checkpoint_store.get_stored_fingerprints()
                stale_fps = stored_fps - {fp_digest}
                if stale_fps and self.config.fingerprint_mismatch_policy == "error":
                    raise FingerprintMismatchError(expected=fp_digest, found=stored_fps)
                completed = self.checkpoint_store.load_completed(fp_digest)

        outcomes_by_id: dict[str, ItemOutcome] = {}
        pending: list[BatchItem[Any]] = []

        for item in items:
            if item.item_id in completed:
                existing_trace = (
                    self.trace_store.load_trace(item.item_id)
                    if self.trace_store is not None
                    else None
                )
                outcomes_by_id[item.item_id] = ItemOutcome(
                    item_id=item.item_id,
                    status="resumed",
                    result=completed[item.item_id],
                    trace=existing_trace,
                    error=None,
                )
            else:
                pending.append(item)

        ordered_pending = self._order_pending(pending)
        stop_event = threading.Event()

        if self.config.concurrency == 1 or len(ordered_pending) <= 1:
            for idx, item in enumerate(ordered_pending):
                outcome = self._execute_one(item, fp_digest, stop_event)
                outcomes_by_id[item.item_id] = outcome
                if self.config.fail_fast and outcome.status == "failed":
                    for remaining in ordered_pending[idx + 1 :]:
                        outcomes_by_id[remaining.item_id] = ItemOutcome(
                            item_id=remaining.item_id,
                            status="failed",
                            result=None,
                            trace=None,
                            error="Aborted due to fail_fast",
                        )
                    break
        else:
            with ThreadPoolExecutor(max_workers=self.config.concurrency) as pool:
                future_map: dict[Future[ItemOutcome], BatchItem[Any]] = {
                    pool.submit(self._execute_one, item, fp_digest, stop_event): item
                    for item in ordered_pending
                }
                for future in as_completed(future_map):
                    outcome = future.result()
                    outcomes_by_id[outcome.item_id] = outcome
                    if self.config.fail_fast and outcome.status == "failed":
                        for pending_future in future_map:
                            if not pending_future.done():
                                pending_future.cancel()
                        break
                for future, item in future_map.items():
                    if item.item_id not in outcomes_by_id:
                        outcomes_by_id[item.item_id] = ItemOutcome(
                            item_id=item.item_id,
                            status="failed",
                            result=None,
                            trace=None,
                            error="Aborted due to fail_fast",
                        )

        # Always preserve exact original input order.
        ordered_outcomes = tuple(outcomes_by_id[item.item_id] for item in items)
        resumed_count = sum(1 for o in ordered_outcomes if o.status == "resumed")
        executed_count = sum(1 for o in ordered_outcomes if o.status != "resumed")
        succeeded_count = sum(1 for o in ordered_outcomes if o.status == "succeeded")
        failed_ids = tuple(o.item_id for o in ordered_outcomes if o.status == "failed")
        elapsed_ms = max(0, int((time.monotonic() - t0) * 1000))

        return BatchResult(
            run_fingerprint=fp_digest,
            total_items=len(ordered_outcomes),
            resumed_count=resumed_count,
            executed_count=executed_count,
            succeeded_count=succeeded_count,
            failed_count=len(failed_ids),
            outcomes=ordered_outcomes,
            failed_item_ids=failed_ids,
            elapsed_ms=elapsed_ms,
        )
