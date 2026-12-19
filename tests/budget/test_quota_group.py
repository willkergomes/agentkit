"""Offline tests for AccountProfile.quota_group_id aggregation, propagation, and migration."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from agentkit.budget import (
    AccountProfile,
    ActualUsage,
    BudgetRouter,
    CallSpec,
    CircuitState,
    ErrorKind,
    ProviderError,
    RouterConfig,
    RoutingAction,
    SQLiteQuotaLedger,
)


def _now() -> datetime:
    return datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def test_quota_group_shares_rpm_and_rpd_usage() -> None:
    p_flash = AccountProfile(
        profile_id="flash",
        provider="gemini",
        account_id="acct-1",
        model="gemini-flash",
        tier="free",
        priority=0,
        rpm=2,
        rpd=2,
        safety_margin=1.0,
        quota_group_id="g1",
    )
    p_lite = AccountProfile(
        profile_id="lite",
        provider="gemini",
        account_id="acct-2",
        model="gemini-flash-lite",
        tier="free",
        priority=1,
        rpm=2,
        rpd=2,
        safety_margin=1.0,
        quota_group_id="g1",
    )
    p_other = AccountProfile(
        profile_id="other",
        provider="gemini",
        account_id="acct-3",
        model="gemini-other",
        tier="paid",
        priority=2,
        rpm=10,
        rpd=100,
        safety_margin=1.0,
    )
    spec = CallSpec(task_type="qa", prompt_text="hello")
    now = _now()

    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter([p_flash, p_lite, p_other], ledger, clock=lambda: now)
        for _ in range(2):
            d = router.plan_call(spec)
            assert d.action == RoutingAction.ALLOW
            assert d.profile is not None and d.estimate is not None
            router.record_outcome(
                d.profile.profile_id,
                spec,
                d.estimate,
                ActualUsage(input_tokens=10, output_tokens=5, timestamp_utc=now),
                reservation_id=d.reservation_id,
            )

        # Group g1 has 2/2 requests; lite shares g1 so router skips straight to other.
        snap_lite = ledger.get_usage(p_lite, now_utc=now)
        assert snap_lite.requests_last_minute == 2
        assert snap_lite.requests_today == 2

        d3 = router.plan_call(spec)
        assert d3.action == RoutingAction.FALLBACK
        assert d3.profile is not None and d3.profile.profile_id == "other"


def test_fatal_quota_daily_propagation_flag() -> None:
    p1 = AccountProfile(
        profile_id="g1-a",
        provider="gemini",
        account_id="acct-1",
        model="gemini-flash",
        tier="free",
        priority=0,
        quota_group_id="shared-g1",
    )
    p2 = AccountProfile(
        profile_id="g1-b",
        provider="gemini",
        account_id="acct-2",
        model="gemini-flash-lite",
        tier="free",
        priority=1,
        quota_group_id="shared-g1",
    )
    err = ProviderError(kind=ErrorKind.FATAL_QUOTA_DAILY, message="RPD exhausted")

    # propagate_group_daily_quota=True (default): trips sibling in same quota_group_id.
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter([p1, p2], ledger, clock=_now)
        router.record_error("g1-a", err)
        assert router.circuit_breaker.get_status("g1-a").state == CircuitState.OPEN
        assert router.circuit_breaker.get_status("g1-b").state == CircuitState.OPEN

    # propagate_group_daily_quota=False: sibling stays CLOSED.
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [p1, p2],
            ledger,
            config=RouterConfig(propagate_group_daily_quota=False),
            clock=_now,
        )
        router.record_error("g1-a", err)
        assert router.circuit_breaker.get_status("g1-a").state == CircuitState.OPEN
        assert router.circuit_breaker.get_status("g1-b").state == CircuitState.CLOSED


def test_legacy_v030_db_migrates_quota_group_id_cleanly(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy_v030.sqlite"
    conn = sqlite3.connect(db_file)
    try:
        conn.executescript(
            """
            CREATE TABLE call_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                profile_id TEXT NOT NULL, provider TEXT NOT NULL, account_id TEXT NOT NULL,
                model TEXT NOT NULL, task_type TEXT NOT NULL, thinking_level TEXT NOT NULL,
                est_input_tokens INTEGER NOT NULL, est_cached_tokens INTEGER NOT NULL,
                est_output_p50 INTEGER NOT NULL, est_output_p90 INTEGER NOT NULL,
                est_thinking_p90 INTEGER NOT NULL, est_cost_usd REAL NOT NULL,
                actual_input_tokens INTEGER NOT NULL, actual_cached_tokens INTEGER NOT NULL,
                actual_output_tokens INTEGER NOT NULL, actual_thinking_tokens INTEGER NOT NULL,
                actual_cost_usd REAL NOT NULL, latency_ms INTEGER NOT NULL, ts_epoch REAL NOT NULL
            );
            CREATE TABLE reservations (
                reservation_id TEXT PRIMARY KEY, profile_id TEXT NOT NULL,
                reserved_tokens INTEGER NOT NULL, reserved_cost_usd REAL NOT NULL,
                created_epoch REAL NOT NULL, expires_epoch REAL NOT NULL
            );
            """
        )
        conn.commit()
    finally:
        conn.close()

    with SQLiteQuotaLedger(db_file) as ledger:
        ce_cols = {
            r[1] for r in ledger._conn.execute("PRAGMA table_info(call_events);").fetchall()
        }
        res_cols = {
            r[1] for r in ledger._conn.execute("PRAGMA table_info(reservations);").fetchall()
        }
        assert "quota_group_id" in ce_cols
        assert "quota_group_id" in res_cols
