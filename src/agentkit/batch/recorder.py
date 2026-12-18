"""Event-sourced FlightRecorder and atomic file-backed TraceStore (Lesson 3)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .models import ItemTrace, TraceEvent, TraceStatus

_SAFE_FULL_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_trace_filename(item_id: str) -> str:
    if _SAFE_FULL_RE.match(item_id) and item_id not in (".", ".."):
        return f"{item_id}.json"
    prefix = _UNSAFE_CHARS_RE.sub("_", item_id).strip("._") or "item"
    digest = hashlib.sha256(item_id.encode("utf-8")).hexdigest()[:12]
    return f"{prefix[:64]}_{digest}.json"


def _atomic_write_json(target: Path, payload: Mapping[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(payload, ensure_ascii=False, indent=2)
    tmp_path = target.parent / f"{target.stem}.{uuid.uuid4().hex}.tmp"
    try:
        with tmp_path.open("w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


class FlightRecorder:
    """Thread-safe per-item trace recorder capturing all LLM, tool, repair, and error events."""

    def __init__(
        self,
        item_id: str,
        run_fingerprint: str,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.item_id = item_id
        self.run_fingerprint = run_fingerprint
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._events: list[TraceEvent] = []
        self._started_at = self._now()

    def _now(self) -> datetime:
        dt = self._clock()
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    @property
    def events(self) -> tuple[TraceEvent, ...]:
        with self._lock:
            return tuple(self._events)

    def record_event(self, event: TraceEvent) -> None:
        with self._lock:
            self._events.append(event)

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
        self.record_event(
            TraceEvent(
                kind="llm_call",
                timestamp_utc=self._now(),
                name=name,
                model=model,
                input_tokens=input_tokens,
                cached_input_tokens=cached_input_tokens,
                output_tokens=output_tokens,
                thinking_tokens=thinking_tokens,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                metadata=dict(metadata or {}),
            )
        )

    def record_tool_call(
        self,
        *,
        name: str,
        latency_ms: int = 0,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        self.record_event(
            TraceEvent(
                kind="tool_call",
                timestamp_utc=self._now(),
                name=name,
                latency_ms=latency_ms,
                metadata=dict(metadata or {}),
            )
        )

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
        self.record_event(
            TraceEvent(
                kind="repair",
                timestamp_utc=self._now(),
                name=name,
                model=model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                thinking_tokens=thinking_tokens,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                metadata=dict(metadata or {}),
            )
        )

    def record_error(
        self,
        *,
        message: str,
        name: str = "",
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        meta = dict(metadata or {})
        meta.setdefault("message", message)
        self.record_event(
            TraceEvent(
                kind="error",
                timestamp_utc=self._now(),
                name=name,
                metadata=meta,
            )
        )

    def finalize(
        self,
        status: TraceStatus,
        *,
        error: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> ItemTrace:
        finished_at = self._now()
        elapsed_ms = max(0, int((finished_at - self._started_at).total_seconds() * 1000))
        with self._lock:
            events = tuple(self._events)
        return ItemTrace(
            item_id=self.item_id,
            run_fingerprint=self.run_fingerprint,
            status=status,
            events=events,
            elapsed_ms=elapsed_ms,
            started_at_utc=self._started_at,
            finished_at_utc=finished_at,
            error=error,
            metadata=dict(metadata or {}),
        )


class FileTraceStore:
    """Atomic per-item JSON trace store (writes via <stem>.<uuid>.tmp + os.replace)."""

    def __init__(self, traces_dir: str | Path) -> None:
        self.traces_dir = Path(traces_dir)
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def _path_for(self, item_id: str) -> Path:
        return self.traces_dir / _safe_trace_filename(item_id)

    def record_trace(self, trace: ItemTrace) -> None:
        target = self._path_for(trace.item_id)
        with self._lock:
            _atomic_write_json(target, trace.to_dict())

    def load_trace(self, item_id: str) -> ItemTrace | None:
        target = self._path_for(item_id)
        with self._lock:
            if not target.exists():
                return None
            raw = json.loads(target.read_text(encoding="utf-8"))
        return ItemTrace.from_dict(raw)

    def iter_traces(self) -> Iterator[ItemTrace]:
        with self._lock:
            files = sorted(p for p in self.traces_dir.glob("*.json") if p.is_file())
        for file_path in files:
            raw = json.loads(file_path.read_text(encoding="utf-8"))
            yield ItemTrace.from_dict(raw)


class RingBufferJsonlTraceStore:
    """Bounded JSONL trace store retaining the newest max_lines entries atomically."""

    def __init__(
        self,
        file_path: str | Path,
        *,
        max_lines: int = 1_000,
        enabled: bool = True,
    ) -> None:
        if max_lines < 1:
            raise ValueError(f"max_lines must be >= 1, got {max_lines}")
        self.file_path = Path(file_path)
        self.max_lines = max_lines
        self.enabled = enabled
        self._lock = threading.RLock()

    def _rewrite_atomic(self, lines: list[str]) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = "\n".join(lines) + ("\n" if lines else "")
        tmp_path = self.file_path.parent / f"{self.file_path.stem}.{uuid.uuid4().hex}.tmp"
        try:
            with tmp_path.open("w", encoding="utf-8") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.file_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise

    def record_trace(self, trace: ItemTrace) -> None:
        if not self.enabled:
            return
        compact = json.dumps(trace.to_dict(), ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            with self.file_path.open("a", encoding="utf-8") as handle:
                handle.write(compact + "\n")
                handle.flush()
            existing = [
                ln for ln in self.file_path.read_text(encoding="utf-8").splitlines() if ln.strip()
            ]
            if len(existing) > self.max_lines:
                self._rewrite_atomic(existing[-self.max_lines :])

    def iter_traces(self) -> Iterator[ItemTrace]:
        with self._lock:
            if not self.file_path.exists():
                return
            lines = self.file_path.read_text(encoding="utf-8").splitlines()
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw = json.loads(stripped)
                if isinstance(raw, Mapping):
                    yield ItemTrace.from_dict(raw)
            except (json.JSONDecodeError, KeyError, TypeError, ValueError):
                continue

    def load_trace(self, item_id: str) -> ItemTrace | None:
        latest: ItemTrace | None = None
        for trace in self.iter_traces():
            if trace.item_id == item_id:
                latest = trace
        return latest
