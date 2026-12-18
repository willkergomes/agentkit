"""PEP 544 Protocol interfaces for strict module isolation in agentkit.batch."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Protocol, TypeVar, runtime_checkable

from .models import BatchItem, ItemTrace, TraceEvent

T = TypeVar("T")


@runtime_checkable
class TraceRecorder(Protocol):
    """Per-item event recorder contract."""

    def record_event(self, event: TraceEvent) -> None:
        ...

    def record_llm_call(
        self,
        *,
        name: str = "",
        model: str = "",
        input_tokens: int = 0,
        cached_input_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: int = 0,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        ...

    def record_tool_call(
        self,
        *,
        name: str,
        latency_ms: int = 0,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        ...

    def record_repair(
        self,
        *,
        name: str = "repair",
        model: str = "",
        input_tokens: int = 0,
        output_tokens: int = 0,
        thinking_tokens: int = 0,
        cost_usd: float = 0.0,
        latency_ms: int = 0,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        ...

    def record_error(
        self,
        *,
        message: str,
        name: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        ...


@runtime_checkable
class CheckpointStore(Protocol):
    """Durable fingerprint-scoped checkpoint persistence contract."""

    def load_completed(self, fingerprint: str) -> dict[str, dict[str, Any]]:
        ...

    def save_item(self, fingerprint: str, item_id: str, result: Mapping[str, Any]) -> None:
        ...

    def get_stored_fingerprints(self) -> frozenset[str]:
        ...

    def clear(self, fingerprint: str | None = None) -> int:
        ...


@runtime_checkable
class TraceStore(Protocol):
    """Durable item trace persistence contract."""

    def record_trace(self, trace: ItemTrace) -> None:
        ...

    def load_trace(self, item_id: str) -> ItemTrace | None:
        ...

    def iter_traces(self) -> Iterator[ItemTrace]:
        ...


@runtime_checkable
class ItemProcessor(Protocol[T]):
    """Unit-of-work processor invoked once per isolated BatchItem."""

    def process(self, item: BatchItem[T], recorder: TraceRecorder) -> Mapping[str, Any]:
        ...
