"""Internal global quota pacer helper for BudgetRouter."""

from __future__ import annotations

from datetime import datetime


class _QuotaPacer:
    """Enforces a minimum interval between consecutive dispatches with 1-step rollback."""

    def __init__(self, min_interval_seconds: float) -> None:
        if min_interval_seconds < 0.0:
            raise ValueError(
                f"min_interval_seconds must be >= 0.0, got {min_interval_seconds}"
            )
        self.min_interval_seconds = min_interval_seconds
        self._last_dispatch_utc: datetime | None = None
        self._prev_dispatch_utc: datetime | None = None

    def wait_seconds(self, now: datetime) -> float:
        if self.min_interval_seconds <= 0.0 or self._last_dispatch_utc is None:
            return 0.0
        elapsed = (now - self._last_dispatch_utc).total_seconds()
        if 0.0 <= elapsed < self.min_interval_seconds:
            return round(self.min_interval_seconds - elapsed, 3)
        return 0.0

    def mark_dispatched(self, now: datetime) -> None:
        self._prev_dispatch_utc = self._last_dispatch_utc
        self._last_dispatch_utc = now

    def rollback(self) -> None:
        self._last_dispatch_utc = self._prev_dispatch_utc
