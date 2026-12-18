"""Non-blocking TimeoutExecutor with optional fallback for live agent calls."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from typing import Generic, Self, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class TimeoutResult(Generic[T]):
    """Result returned by TimeoutExecutor.run()."""

    value: T | None
    timed_out: bool
    used_fallback: bool
    elapsed_ms: int


class TimeoutExecutor:
    """Executes callables with a hard wall-clock timeout without leaking blocked threads."""

    def __init__(self, *, timeout_sec: float = 45.0) -> None:
        if timeout_sec < 0.0:
            raise ValueError(f"timeout_sec must be >= 0.0, got {timeout_sec}")
        self.timeout_sec = timeout_sec
        self._lock = threading.Lock()
        self._pool: ThreadPoolExecutor | None = None

    def _get_pool(self) -> ThreadPoolExecutor:
        with self._lock:
            if self._pool is None:
                self._pool = ThreadPoolExecutor(max_workers=1)
            return self._pool

    def _reset_pool(self) -> None:
        with self._lock:
            pool = self._pool
            self._pool = None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)

    def run(
        self,
        fn: Callable[[], T],
        *,
        timeout_sec: float | None = None,
        fallback: Callable[[], T] | None = None,
    ) -> TimeoutResult[T]:
        eff = self.timeout_sec if timeout_sec is None else timeout_sec
        if eff < 0.0:
            raise ValueError(f"timeout_sec must be >= 0.0, got {eff}")

        t0 = time.monotonic()
        if eff <= 0.0:
            val = fn()
            elapsed = max(0, int((time.monotonic() - t0) * 1000))
            return TimeoutResult(value=val, timed_out=False, used_fallback=False, elapsed_ms=elapsed)

        pool = self._get_pool()
        future = pool.submit(fn)
        try:
            val = future.result(timeout=eff)
            elapsed = max(0, int((time.monotonic() - t0) * 1000))
            return TimeoutResult(value=val, timed_out=False, used_fallback=False, elapsed_ms=elapsed)
        except FuturesTimeoutError:
            future.cancel()
            self._reset_pool()
            if fallback is not None:
                fb_val = fallback()
                elapsed = max(0, int((time.monotonic() - t0) * 1000))
                return TimeoutResult(
                    value=fb_val, timed_out=True, used_fallback=True, elapsed_ms=elapsed
                )
            elapsed = max(0, int((time.monotonic() - t0) * 1000))
            return TimeoutResult(
                value=None, timed_out=True, used_fallback=False, elapsed_ms=elapsed
            )

    def close(self) -> None:
        with self._lock:
            pool = self._pool
            self._pool = None
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
