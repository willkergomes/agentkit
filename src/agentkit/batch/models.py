"""Domain-agnostic data models for agentkit.batch."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Generic, Literal, TypeVar

T = TypeVar("T")

TraceEventKind = Literal["llm_call", "tool_call", "repair", "error", "custom"]
ItemStatus = Literal["succeeded", "failed", "resumed"]
TraceStatus = Literal["succeeded", "failed"]
FingerprintMismatchPolicy = Literal["ignore_stale", "error"]


def hash_text(text: str) -> str:
    """Return the deterministic SHA-256 hex digest of UTF-8 encoded text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _parse_iso_utc(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


@dataclass(frozen=True)
class RunFingerprint:
    """Deterministic fingerprint tying checkpoints and traces to exact run configuration."""

    mode: str
    model: str
    prompt_hash: str
    schema_version: str
    extra: Mapping[str, str] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        canonical = {
            "mode": self.mode,
            "model": self.model,
            "prompt_hash": self.prompt_hash,
            "schema_version": self.schema_version,
            "extra": dict(sorted(self.extra.items())),
        }
        payload = json.dumps(canonical, sort_keys=True, separators=(",", ":"))
        return hash_text(payload)


@dataclass(frozen=True)
class BatchItem(Generic[T]):
    """Single work item submitted to BatchRunner."""

    item_id: str
    payload: T
    cache_key: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.item_id, str) or not self.item_id.strip():
            raise ValueError("item_id must be a non-empty string")


@dataclass(frozen=True)
class TraceEvent:
    """Structured event captured during execution of a single batch item."""

    kind: TraceEventKind
    timestamp_utc: datetime
    name: str = ""
    model: str = ""
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        ts = (
            self.timestamp_utc.replace(tzinfo=UTC)
            if self.timestamp_utc.tzinfo is None
            else self.timestamp_utc.astimezone(UTC)
        )
        return {
            "kind": self.kind,
            "timestamp_utc": ts.isoformat(),
            "name": self.name,
            "model": self.model,
            "input_tokens": self.input_tokens,
            "cached_input_tokens": self.cached_input_tokens,
            "output_tokens": self.output_tokens,
            "thinking_tokens": self.thinking_tokens,
            "cost_usd": self.cost_usd,
            "latency_ms": self.latency_ms,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TraceEvent:
        return cls(
            kind=data["kind"],
            timestamp_utc=_parse_iso_utc(str(data["timestamp_utc"])),
            name=str(data.get("name", "")),
            model=str(data.get("model", "")),
            input_tokens=int(data.get("input_tokens", 0)),
            cached_input_tokens=int(data.get("cached_input_tokens", 0)),
            output_tokens=int(data.get("output_tokens", 0)),
            thinking_tokens=int(data.get("thinking_tokens", 0)),
            cost_usd=float(data.get("cost_usd", 0.0)),
            latency_ms=int(data.get("latency_ms", 0)),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True)
class ItemTrace:
    """Complete event-sourced trace for a single batch item."""

    item_id: str
    run_fingerprint: str
    status: TraceStatus
    events: tuple[TraceEvent, ...] = ()
    elapsed_ms: int = 0
    started_at_utc: datetime | None = None
    finished_at_utc: datetime | None = None
    error: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        def _fmt(dt: datetime | None) -> str | None:
            if dt is None:
                return None
            aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
            return aware.isoformat()

        return {
            "item_id": self.item_id,
            "run_fingerprint": self.run_fingerprint,
            "status": self.status,
            "events": [e.to_dict() for e in self.events],
            "elapsed_ms": self.elapsed_ms,
            "started_at_utc": _fmt(self.started_at_utc),
            "finished_at_utc": _fmt(self.finished_at_utc),
            "error": self.error,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ItemTrace:
        started_raw = data.get("started_at_utc")
        finished_raw = data.get("finished_at_utc")
        events_raw = data.get("events") or ()
        return cls(
            item_id=str(data["item_id"]),
            run_fingerprint=str(data["run_fingerprint"]),
            status=data["status"],
            events=tuple(TraceEvent.from_dict(e) for e in events_raw),
            elapsed_ms=int(data.get("elapsed_ms", 0)),
            started_at_utc=_parse_iso_utc(str(started_raw)) if started_raw else None,
            finished_at_utc=_parse_iso_utc(str(finished_raw)) if finished_raw else None,
            error=str(data["error"]) if data.get("error") is not None else None,
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True)
class ItemOutcome:
    """Outcome for a single item returned in BatchResult."""

    item_id: str
    status: ItemStatus
    result: Mapping[str, Any] | None = None
    trace: ItemTrace | None = None
    error: str | None = None


@dataclass(frozen=True)
class BatchConfig:
    """Execution configuration for BatchRunner."""

    concurrency: int = 4
    resume: bool = True
    fingerprint_mismatch_policy: FingerprintMismatchPolicy = "ignore_stale"
    group_by_cache_key: bool = True
    fail_fast: bool = False

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            raise ValueError(f"concurrency must be >= 1, got {self.concurrency}")


@dataclass(frozen=True)
class BatchResult:
    """Aggregated outcome of BatchRunner.run(), preserving original input item order."""

    run_fingerprint: str
    total_items: int
    resumed_count: int
    executed_count: int
    succeeded_count: int
    failed_count: int
    outcomes: tuple[ItemOutcome, ...]
    failed_item_ids: tuple[str, ...]
    elapsed_ms: int
