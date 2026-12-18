"""Offline unit tests for CircuitBreaker error taxonomy and state transitions."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from agentkit.budget import (
    AccountProfile,
    CircuitBreaker,
    CircuitBreakerConfig,
    CircuitState,
    ErrorKind,
    ProviderError,
    SQLiteQuotaLedger,
    next_daily_reset_utc,
)


class _FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _profile(pid: str = "p1", tz: str = "UTC") -> AccountProfile:
    return AccountProfile(
        profile_id=pid,
        provider="gemini",
        account_id="acct-1",
        model="gemini-test",
        tier="free",
        quota_reset_tz=tz,
    )


def test_fatal_quota_daily_opens_until_reset() -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 18, 0, tzinfo=timezone.utc))
    profile = _profile(tz="UTC")
    with SQLiteQuotaLedger(":memory:") as ledger:
        cb = CircuitBreaker(ledger, clock=clock)
        status = cb.record_error(
            profile,
            ProviderError(kind=ErrorKind.FATAL_QUOTA_DAILY, message="RPD exceeded"),
        )
        assert status.state == CircuitState.OPEN
        assert status.opened_until_utc == next_daily_reset_utc(profile, clock.now)
        assert not cb.is_available(profile.profile_id)

        # Just before reset -> still OPEN
        clock.advance(6 * 3600 - 1)
        assert cb.get_status(profile.profile_id).state == CircuitState.OPEN

        # At reset -> HALF_OPEN
        clock.advance(1)
        assert cb.get_status(profile.profile_id).state == CircuitState.HALF_OPEN


def test_fatal_spend_cap_auth_and_model_not_found_open_immediately() -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    cfg = CircuitBreakerConfig(
        spend_cap_cooldown_sec=3600.0,
        auth_error_cooldown_sec=600.0,
        model_not_found_cooldown_sec=1200.0,
    )
    with SQLiteQuotaLedger(":memory:") as ledger:
        cb = CircuitBreaker(ledger, config=cfg, clock=clock)

        for kind, expected_sec in (
            (ErrorKind.FATAL_SPEND_CAP, 3600.0),
            (ErrorKind.AUTH_ERROR, 600.0),
            (ErrorKind.MODEL_NOT_FOUND, 1200.0),
        ):
            prof = _profile(pid=kind.value)
            status = cb.record_error(prof, ProviderError(kind=kind, message="boom"))
            assert status.state == CircuitState.OPEN
            assert status.failure_count == 1
            assert status.opened_until_utc == clock.now + timedelta(seconds=expected_sec)


def test_transient_rate_limit_threshold_and_retry_after() -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    cfg = CircuitBreakerConfig(transient_failure_threshold=2, base_cooldown_sec=30.0)
    profile = _profile()
    with SQLiteQuotaLedger(":memory:") as ledger:
        cb = CircuitBreaker(ledger, config=cfg, clock=clock)
        s1 = cb.record_error(
            profile,
            ProviderError(kind=ErrorKind.TRANSIENT_RATE_LIMIT, message="rpm", retry_after_sec=12.0),
        )
        assert s1.state == CircuitState.CLOSED
        assert s1.failure_count == 1

        s2 = cb.record_error(
            profile,
            ProviderError(kind=ErrorKind.TRANSIENT_RATE_LIMIT, message="rpm", retry_after_sec=12.0),
        )
        assert s2.state == CircuitState.OPEN
        assert s2.opened_until_utc == clock.now + timedelta(seconds=12.0)


def test_provider_5xx_exponential_backoff_half_open_and_recovery() -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    cfg = CircuitBreakerConfig(failure_threshold=2, base_cooldown_sec=10.0, max_cooldown_sec=60.0)
    profile = _profile()

    with SQLiteQuotaLedger(":memory:") as ledger:
        cb = CircuitBreaker(ledger, config=cfg, clock=clock)
        err_5xx = ProviderError(kind=ErrorKind.PROVIDER_5XX, message="503")

        assert cb.record_error(profile, err_5xx).state == CircuitState.CLOSED
        s2 = cb.record_error(profile, err_5xx)
        assert s2.state == CircuitState.OPEN
        assert s2.opened_until_utc == clock.now + timedelta(seconds=10.0)

        # Advance past cooldown -> HALF_OPEN
        clock.advance(10.0)
        assert cb.get_status(profile.profile_id).state == CircuitState.HALF_OPEN

        # Failure in HALF_OPEN immediately re-opens with exponential backoff (20s)
        s3 = cb.record_error(profile, ProviderError(kind=ErrorKind.NETWORK, message="timeout"))
        assert s3.state == CircuitState.OPEN
        assert s3.opened_until_utc == clock.now + timedelta(seconds=20.0)

        # Advance -> HALF_OPEN, then success closes and resets failure count.
        clock.advance(20.0)
        assert cb.get_status(profile.profile_id).state == CircuitState.HALF_OPEN
        closed = cb.record_success(profile.profile_id)
        assert closed.state == CircuitState.CLOSED
        assert closed.failure_count == 0


def test_invalid_request_does_not_increment_failures_or_open_breaker() -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc))
    profile = _profile()
    with SQLiteQuotaLedger(":memory:") as ledger:
        cb = CircuitBreaker(ledger, clock=clock)

        s0 = cb.record_error(
            profile,
            ProviderError(kind=ErrorKind.INVALID_REQUEST, message="bad schema", status_code=400),
        )
        assert s0.state == CircuitState.CLOSED
        assert s0.failure_count == 0

        # Ensure existing failure state is also left untouched.
        cb.record_error(profile, ProviderError(kind=ErrorKind.PROVIDER_5XX, message="500"))
        s_after = cb.record_error(
            profile,
            ProviderError(kind=ErrorKind.INVALID_REQUEST, message="bad arg", status_code=400),
        )
        assert s_after.state == CircuitState.CLOSED
        assert s_after.failure_count == 1
