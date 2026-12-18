"""PEP 544 Protocol interfaces for strict module isolation in agentkit.budget."""

from __future__ import annotations

from datetime import datetime
from typing import Protocol, runtime_checkable

from .models import (
    AccountProfile,
    ActualUsage,
    BreakerStatus,
    CalibrationStats,
    CallSpec,
    ProviderError,
    ProviderResponse,
    RateLimitSnapshot,
    ThinkingLevel,
    TokenEstimate,
    UsageSnapshot,
)


@runtime_checkable
class LLMProvider(Protocol):
    """Adapter contract for executing calls and classifying errors."""

    name: str

    def invoke(self, profile: AccountProfile, spec: CallSpec) -> ProviderResponse:
        """Execute a call using profile settings. Raise ProviderCallError on API failure."""
        ...

    def classify_error(self, exc: BaseException) -> ProviderError:
        """Map a transport or HTTP error to a canonical ProviderError."""
        ...


@runtime_checkable
class TokenEstimator(Protocol):
    """Pre-flight token and cost estimator contract."""

    def estimate(
        self,
        spec: CallSpec,
        profile: AccountProfile,
        calibration: CalibrationStats | None = None,
    ) -> TokenEstimate:
        ...


@runtime_checkable
class QuotaLedger(Protocol):
    """Durable quota, reservation, calibration, header, and breaker store contract."""

    def get_usage(
        self,
        profile: AccountProfile,
        *,
        now_utc: datetime | None = None,
    ) -> UsageSnapshot:
        ...

    def reserve(
        self,
        profile: AccountProfile,
        estimate: TokenEstimate,
        *,
        ttl_sec: float = 120.0,
        now_utc: datetime | None = None,
    ) -> str:
        """Atomically reserve worst-case capacity for an in-flight call."""
        ...

    def release_reservation(self, reservation_id: str) -> None:
        ...

    def record_call(
        self,
        profile: AccountProfile,
        spec: CallSpec,
        estimate: TokenEstimate,
        usage: ActualUsage,
        *,
        rate_limits: RateLimitSnapshot | None = None,
        reservation_id: str | None = None,
    ) -> None:
        ...

    def get_calibration(
        self,
        provider: str,
        model: str,
        task_type: str,
        thinking_level: ThinkingLevel,
    ) -> CalibrationStats | None:
        ...

    def reconcile_headers(
        self,
        profile: AccountProfile,
        rate_limits: RateLimitSnapshot,
        *,
        now_utc: datetime | None = None,
    ) -> None:
        ...

    def get_breaker(self, profile_id: str) -> BreakerStatus | None:
        ...

    def save_breaker(self, status: BreakerStatus) -> None:
        ...

    def prune(self, *, retain_days: int = 35, now_utc: datetime | None = None) -> int:
        ...
