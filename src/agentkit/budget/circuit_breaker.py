"""Per-profile CircuitBreaker separating transient vs fatal LLM errors."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .ledger import next_daily_reset_utc
from .models import (
    AccountProfile,
    BreakerStatus,
    CircuitState,
    ErrorKind,
    ProviderError,
)
from .protocols import QuotaLedger


@dataclass(frozen=True)
class CircuitBreakerConfig:
    """Tunable thresholds and cooldowns for per-profile circuit breakers."""

    failure_threshold: int = 3
    transient_failure_threshold: int = 3
    base_cooldown_sec: float = 30.0
    max_cooldown_sec: float = 1_800.0
    spend_cap_cooldown_sec: float = 86_400.0        # 24h
    auth_error_cooldown_sec: float = 21_600.0       # 6h
    model_not_found_cooldown_sec: float = 86_400.0  # 24h


class CircuitBreaker:
    """Persisted per-profile circuit breaker backed by QuotaLedger."""

    def __init__(
        self,
        ledger: QuotaLedger,
        *,
        config: CircuitBreakerConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.ledger = ledger
        self.config = config or CircuitBreakerConfig()
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def _now(self) -> datetime:
        dt = self._clock()
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)

    def get_status(self, profile_id: str) -> BreakerStatus:
        """Return effective breaker status, auto-advancing expired OPEN -> HALF_OPEN."""
        status = self.ledger.get_breaker(profile_id)
        if status is None:
            return BreakerStatus(profile_id=profile_id, state=CircuitState.CLOSED)

        if status.state == CircuitState.OPEN and status.opened_until_utc is not None:
            now = self._now()
            if now >= status.opened_until_utc:
                half_open = BreakerStatus(
                    profile_id=profile_id,
                    state=CircuitState.HALF_OPEN,
                    failure_count=status.failure_count,
                    last_error_kind=status.last_error_kind,
                    opened_until_utc=None,
                    reason="Cooldown expired; probing half-open",
                )
                self.ledger.save_breaker(half_open)
                return half_open
        return status

    def is_available(self, profile_id: str) -> bool:
        return self.get_status(profile_id).state != CircuitState.OPEN

    def record_success(self, profile_id: str) -> BreakerStatus:
        closed = BreakerStatus(
            profile_id=profile_id,
            state=CircuitState.CLOSED,
            failure_count=0,
            last_error_kind=None,
            opened_until_utc=None,
            reason="",
        )
        self.ledger.save_breaker(closed)
        return closed

    def record_error(
        self,
        profile: AccountProfile,
        error: ProviderError,
    ) -> BreakerStatus:
        now = self._now()
        current = self.ledger.get_breaker(profile.profile_id)
        failures = (current.failure_count if current else 0) + 1
        kind = error.kind

        # Client 4xx errors (bad schema/payload) do not reflect provider health.
        if kind == ErrorKind.INVALID_REQUEST:
            if current is not None:
                return current
            return BreakerStatus(profile_id=profile.profile_id, state=CircuitState.CLOSED)

        # Immediate fatal / non-retryable openers.
        if kind == ErrorKind.FATAL_QUOTA_DAILY:
            reset_at = error.reset_at_utc or next_daily_reset_utc(profile, now)
            status = BreakerStatus(
                profile_id=profile.profile_id,
                state=CircuitState.OPEN,
                failure_count=failures,
                last_error_kind=kind,
                opened_until_utc=reset_at,
                reason=f"Daily quota exhausted: {error.message}",
            )
            self.ledger.save_breaker(status)
            return status

        if kind == ErrorKind.FATAL_SPEND_CAP:
            cooldown_until = now + timedelta(seconds=self.config.spend_cap_cooldown_sec)
            opened_until = (
                max(cooldown_until, error.reset_at_utc) if error.reset_at_utc else cooldown_until
            )
            status = BreakerStatus(
                profile_id=profile.profile_id,
                state=CircuitState.OPEN,
                failure_count=failures,
                last_error_kind=kind,
                opened_until_utc=opened_until,
                reason=f"Spend cap reached (fail-fast): {error.message}",
            )
            self.ledger.save_breaker(status)
            return status

        if kind == ErrorKind.AUTH_ERROR:
            status = BreakerStatus(
                profile_id=profile.profile_id,
                state=CircuitState.OPEN,
                failure_count=failures,
                last_error_kind=kind,
                opened_until_utc=now + timedelta(seconds=self.config.auth_error_cooldown_sec),
                reason=f"Auth error: {error.message}",
            )
            self.ledger.save_breaker(status)
            return status

        if kind == ErrorKind.MODEL_NOT_FOUND:
            status = BreakerStatus(
                profile_id=profile.profile_id,
                state=CircuitState.OPEN,
                failure_count=failures,
                last_error_kind=kind,
                opened_until_utc=now + timedelta(seconds=self.config.model_not_found_cooldown_sec),
                reason=f"Model not found: {error.message}",
            )
            self.ledger.save_breaker(status)
            return status

        # Transient rate limit: respect Retry-After if persistent or repeated.
        if kind == ErrorKind.TRANSIENT_RATE_LIMIT:
            should_open = (
                current is not None and current.state == CircuitState.HALF_OPEN
            ) or failures >= self.config.transient_failure_threshold
            if should_open:
                wait_sec = error.retry_after_sec or self.config.base_cooldown_sec
                wait_sec = min(wait_sec, self.config.max_cooldown_sec)
                status = BreakerStatus(
                    profile_id=profile.profile_id,
                    state=CircuitState.OPEN,
                    failure_count=failures,
                    last_error_kind=kind,
                    opened_until_utc=now + timedelta(seconds=max(1.0, wait_sec)),
                    reason=f"Transient rate limit cooldown ({wait_sec:.1f}s): {error.message}",
                )
            else:
                status = BreakerStatus(
                    profile_id=profile.profile_id,
                    state=CircuitState.CLOSED,
                    failure_count=failures,
                    last_error_kind=kind,
                    opened_until_utc=None,
                    reason=f"Transient rate limit ({failures}/{self.config.transient_failure_threshold})",
                )
            self.ledger.save_breaker(status)
            return status

        # PROVIDER_5XX / NETWORK: open after failure_threshold with exponential backoff.
        was_half_open = current is not None and current.state == CircuitState.HALF_OPEN
        if was_half_open or failures >= self.config.failure_threshold:
            exponent = max(0, failures - self.config.failure_threshold)
            cooldown = min(
                self.config.base_cooldown_sec * (2.0**exponent),
                self.config.max_cooldown_sec,
            )
            if error.retry_after_sec:
                cooldown = min(max(cooldown, error.retry_after_sec), self.config.max_cooldown_sec)
            status = BreakerStatus(
                profile_id=profile.profile_id,
                state=CircuitState.OPEN,
                failure_count=failures,
                last_error_kind=kind,
                opened_until_utc=now + timedelta(seconds=cooldown),
                reason=f"{kind.value} breaker open ({cooldown:.1f}s): {error.message}",
            )
        else:
            status = BreakerStatus(
                profile_id=profile.profile_id,
                state=CircuitState.CLOSED,
                failure_count=failures,
                last_error_kind=kind,
                opened_until_utc=None,
                reason=f"{kind.value} ({failures}/{self.config.failure_threshold})",
            )
        self.ledger.save_breaker(status)
        return status
