"""Offline unit tests for SQLiteQuotaLedger, windows, DST fallback, EWMA, and headers."""

from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agentkit.budget import (
    AccountProfile,
    ActualUsage,
    BudgetRouter,
    CallSpec,
    DefaultTokenEstimator,
    RateLimitSnapshot,
    RoutingAction,
    SQLiteQuotaLedger,
    TokenEstimate,
    daily_window_start_utc,
    next_daily_reset_utc,
    resolve_timezone,
)
from agentkit.budget.ledger import _US_PACIFIC_FALLBACK


def _profile(
    profile_id: str = "p1",
    *,
    tz: str = "UTC",
    window_mode: str = "calendar_day",
    rpm: int | None = 10,
    rpd: int | None = 100,
    safety_margin: float = 1.0,
) -> AccountProfile:
    return AccountProfile(
        profile_id=profile_id,
        provider="gemini",
        account_id="acct-1",
        model="gemini-test",
        tier="free",
        rpm=rpm,
        rpd=rpd,
        safety_margin=safety_margin,
        quota_reset_tz=tz,
        daily_window_mode=window_mode,  # type: ignore[arg-type]
    )


def _dummy_est(raw_in: int = 100, scaled_in: int | None = None) -> TokenEstimate:
    si = raw_in if scaled_in is None else scaled_in
    return TokenEstimate(
        input_tokens=si,
        cached_input_tokens=0,
        output_tokens_p50=50,
        output_tokens_p90=80,
        thinking_tokens_p90=0,
        estimated_cost_usd=0.001,
        calibration_samples=0,
        estimation_method="test",
        raw_input_tokens=raw_in,
        raw_cached_input_tokens=0,
    )


def test_wal_mode_and_persistence_across_reopen(tmp_path: Path) -> None:
    db_file = tmp_path / "quota.sqlite"
    profile = _profile()
    spec = CallSpec(task_type="qa", prompt_text="hello")
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)

    with SQLiteQuotaLedger(db_file) as ledger:
        mode_row = ledger._conn.execute("PRAGMA journal_mode;").fetchone()
        assert str(mode_row[0]).lower() == "wal"
        ledger.record_call(
            profile,
            spec,
            _dummy_est(100),
            ActualUsage(input_tokens=100, output_tokens=40, cost_usd=0.01, timestamp_utc=now),
        )

    # Reopen and verify state survived.
    with SQLiteQuotaLedger(db_file) as reopened:
        snap = reopened.get_usage(profile, now_utc=now)
        assert snap.requests_last_minute == 1
        assert snap.tokens_last_minute == 140
        assert snap.requests_today == 1
        assert math.isclose(snap.spend_today_usd, 0.01, rel_tol=1e-9)
        assert math.isclose(snap.spend_month_usd, 0.01, rel_tol=1e-9)

    conn = sqlite3.connect(db_file)
    try:
        count = conn.execute("SELECT COUNT(*) FROM call_events;").fetchone()[0]
        assert count == 1
    finally:
        conn.close()


def test_sliding_minute_daily_rolling_and_monthly_windows() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    cal_profile = _profile(window_mode="calendar_day")
    rolling_profile = _profile(window_mode="rolling_24h")
    spec = CallSpec(task_type="qa", prompt_text="hi")

    with SQLiteQuotaLedger(":memory:") as ledger:
        # 2 minutes ago (same day, outside 1m window)
        ledger.record_call(
            cal_profile,
            spec,
            _dummy_est(),
            ActualUsage(
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.5,
                timestamp_utc=now - timedelta(minutes=2),
            ),
        )
        # 30 seconds ago (inside 1m window)
        ledger.record_call(
            cal_profile,
            spec,
            _dummy_est(),
            ActualUsage(
                input_tokens=20,
                output_tokens=20,
                cost_usd=0.25,
                timestamp_utc=now - timedelta(seconds=30),
            ),
        )
        # 18 hours ago (yesterday in UTC calendar_day, inside rolling_24h, same month)
        ledger.record_call(
            cal_profile,
            spec,
            _dummy_est(),
            ActualUsage(
                input_tokens=50,
                output_tokens=50,
                cost_usd=1.0,
                timestamp_utc=now - timedelta(hours=18),
            ),
        )
        # 20 days ago (prior month)
        ledger.record_call(
            cal_profile,
            spec,
            _dummy_est(),
            ActualUsage(
                input_tokens=99,
                output_tokens=1,
                cost_usd=9.0,
                timestamp_utc=now - timedelta(days=20),
            ),
        )

        cal_snap = ledger.get_usage(cal_profile, now_utc=now)
        assert cal_snap.requests_last_minute == 1
        assert cal_snap.tokens_last_minute == 40
        assert cal_snap.requests_today == 2
        assert math.isclose(cal_snap.spend_today_usd, 0.75, rel_tol=1e-9)
        assert math.isclose(cal_snap.spend_month_usd, 1.75, rel_tol=1e-9)

        rolling_snap = ledger.get_usage(rolling_profile, now_utc=now)
        assert rolling_snap.requests_today == 3
        assert math.isclose(rolling_snap.spend_today_usd, 1.75, rel_tol=1e-9)


def test_us_pacific_dst_fallback_boundaries() -> None:
    # Verify fallback tzinfo directly (independent of whether tzdata is installed).
    winter = datetime(2026, 1, 15, 12, 0, tzinfo=timezone.utc).astimezone(_US_PACIFIC_FALLBACK)
    summer = datetime(2026, 7, 15, 12, 0, tzinfo=timezone.utc).astimezone(_US_PACIFIC_FALLBACK)
    assert winter.utcoffset() == timedelta(hours=-8)
    assert winter.tzname() == "PST"
    assert summer.utcoffset() == timedelta(hours=-7)
    assert summer.tzname() == "PDT"

    # 2026 DST starts March 8 10:00 UTC (02:00 PST -> 03:00 PDT).
    before_spring = datetime(2026, 3, 8, 9, 59, tzinfo=timezone.utc).astimezone(
        _US_PACIFIC_FALLBACK
    )
    after_spring = datetime(2026, 3, 8, 10, 0, tzinfo=timezone.utc).astimezone(
        _US_PACIFIC_FALLBACK
    )
    assert before_spring.utcoffset() == timedelta(hours=-8)
    assert after_spring.utcoffset() == timedelta(hours=-7)

    # 2026 DST ends Nov 1 09:00 UTC (02:00 PDT -> 01:00 PST).
    before_fall = datetime(2026, 11, 1, 8, 59, tzinfo=timezone.utc).astimezone(
        _US_PACIFIC_FALLBACK
    )
    after_fall = datetime(2026, 11, 1, 9, 0, tzinfo=timezone.utc).astimezone(
        _US_PACIFIC_FALLBACK
    )
    assert before_fall.utcoffset() == timedelta(hours=-7)
    assert after_fall.utcoffset() == timedelta(hours=-8)

    # Midnight LA reset check via resolve_timezone.
    assert resolve_timezone("America/Los_Angeles") is not None
    profile_la = _profile(tz="America/Los_Angeles", window_mode="calendar_day")
    summer_utc = datetime(2026, 7, 15, 6, 30, tzinfo=timezone.utc)  # July 14 23:30 PDT
    assert daily_window_start_utc(profile_la, summer_utc) == datetime(
        2026, 7, 14, 7, 0, tzinfo=timezone.utc
    )
    assert next_daily_reset_utc(profile_la, summer_utc) == datetime(
        2026, 7, 15, 7, 0, tzinfo=timezone.utc
    )


def test_reservations_lifecycle_and_ttl_expiry() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    profile = _profile()

    with SQLiteQuotaLedger(":memory:") as ledger:
        r1 = ledger.reserve(profile, _dummy_est(100), ttl_sec=60.0, now_utc=now)
        r2 = ledger.reserve(profile, _dummy_est(200), ttl_sec=10.0, now_utc=now)

        snap = ledger.get_usage(profile, now_utc=now)
        assert snap.reserved_requests_minute == 2
        assert snap.reserved_tokens_minute == 460  # (100+80) + (200+80)

        ledger.release_reservation(r1)
        snap_after_rel = ledger.get_usage(profile, now_utc=now)
        assert snap_after_rel.reserved_requests_minute == 1
        assert snap_after_rel.reserved_tokens_minute == 280

        # After r2 TTL expires.
        snap_expired = ledger.get_usage(profile, now_utc=now + timedelta(seconds=15))
        assert snap_expired.reserved_requests_minute == 0
        assert snap_expired.reserved_tokens_minute == 0
        assert r2  # silence unused warning


def test_ewma_converges_to_actual_over_raw_and_ignores_zero_actual() -> None:
    profile = _profile()
    estimator = DefaultTokenEstimator(use_tiktoken=False, min_calibration_samples=3)
    spec = CallSpec(task_type="extract", prompt_text="X" * 400)  # raw = 100 tokens
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)

    with SQLiteQuotaLedger(":memory:", ewma_alpha=0.25) as ledger:
        for i in range(20):
            cal = ledger.get_calibration(
                profile.provider, profile.model, spec.task_type, spec.thinking_level
            )
            est = estimator.estimate(spec, profile, calibration=cal)
            assert est.raw_total_input_tokens == 100
            # Actual input is consistently 2x the uncalibrated raw estimate.
            ledger.record_call(
                profile,
                spec,
                est,
                ActualUsage(
                    input_tokens=200,
                    output_tokens=60,
                    timestamp_utc=now + timedelta(seconds=i),
                ),
            )

        cal_after = ledger.get_calibration(
            profile.provider, profile.model, spec.task_type, spec.thinking_level
        )
        assert cal_after is not None
        assert cal_after.sample_count == 20
        # Closed-loop bug would decay toward 1.0; fixed code converges tightly to 2.0.
        assert 1.95 <= cal_after.input_ratio_ewma <= 2.05
        assert cal_after.output_tokens_p50 == 60
        assert cal_after.output_tokens_p90 == 60

        # Recording actual_total_input == 0 must not drag EWMA downward.
        est_next = estimator.estimate(spec, profile, calibration=cal_after)
        ledger.record_call(
            profile,
            spec,
            est_next,
            ActualUsage(input_tokens=0, output_tokens=60, timestamp_utc=now + timedelta(seconds=30)),
        )
        cal_final = ledger.get_calibration(
            profile.provider, profile.model, spec.task_type, spec.thinking_level
        )
        assert cal_final is not None
        assert math.isclose(cal_final.input_ratio_ewma, cal_after.input_ratio_ewma, rel_tol=1e-9)


def test_header_modes_conservative_authoritative_ignore() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    profile = _profile(rpm=10, rpd=100, safety_margin=1.0)
    spec = CallSpec(task_type="qa", prompt_text="hello")
    headers = RateLimitSnapshot(
        remaining_requests_minute=0,
        reset_at_utc=now + timedelta(seconds=20),
    )

    # Conservative: header 0 blocks admission even though local usage is 0.
    with SQLiteQuotaLedger(":memory:", header_mode="conservative") as ledger:
        ledger.reconcile_headers(profile, headers, now_utc=now)
        router = BudgetRouter([profile], ledger, clock=lambda: now)
        decision = router.plan_call(spec)
        assert decision.action == RoutingAction.WAIT
        assert math.isclose(decision.wait_seconds, 20.0, abs_tol=0.1)

    # Authoritative: header remaining=5 allows even after local RPM=10 exhausted.
    with SQLiteQuotaLedger(":memory:", header_mode="authoritative") as ledger:
        for i in range(10):
            ledger.record_call(
                profile,
                spec,
                _dummy_est(10),
                ActualUsage(input_tokens=10, output_tokens=5, timestamp_utc=now),
            )
        ledger.reconcile_headers(
            profile,
            RateLimitSnapshot(remaining_requests_minute=5, reset_at_utc=now + timedelta(seconds=30)),
            now_utc=now,
        )
        router = BudgetRouter([profile], ledger, clock=lambda: now)
        assert router.plan_call(spec).action == RoutingAction.ALLOW

    # Ignore: header remaining=0 is ignored completely.
    with SQLiteQuotaLedger(":memory:", header_mode="ignore") as ledger:
        ledger.reconcile_headers(profile, headers, now_utc=now)
        router = BudgetRouter([profile], ledger, clock=lambda: now)
        assert router.plan_call(spec).action == RoutingAction.ALLOW


def test_prune_removes_old_events_and_expired_snapshots() -> None:
    now = datetime(2026, 6, 15, 12, 0, tzinfo=timezone.utc)
    profile = _profile()
    spec = CallSpec(task_type="qa", prompt_text="hello")

    with SQLiteQuotaLedger(":memory:", header_ttl_sec=60.0) as ledger:
        ledger.record_call(
            profile,
            spec,
            _dummy_est(),
            ActualUsage(input_tokens=10, output_tokens=5, timestamp_utc=now - timedelta(days=40)),
        )
        ledger.record_call(
            profile,
            spec,
            _dummy_est(),
            ActualUsage(input_tokens=10, output_tokens=5, timestamp_utc=now - timedelta(days=5)),
        )
        ledger.reserve(profile, _dummy_est(), ttl_sec=5.0, now_utc=now - timedelta(seconds=30))
        ledger.reconcile_headers(
            profile,
            RateLimitSnapshot(remaining_requests_minute=0, reset_at_utc=now - timedelta(seconds=5)),
            now_utc=now - timedelta(seconds=30),
        )

        deleted = ledger.prune(retain_days=35, now_utc=now)
        assert deleted == 1
        assert ledger._conn.execute("SELECT COUNT(*) FROM call_events;").fetchone()[0] == 1
        assert ledger._conn.execute("SELECT COUNT(*) FROM reservations;").fetchone()[0] == 0
        assert ledger._conn.execute("SELECT COUNT(*) FROM header_snapshots;").fetchone()[0] == 0
