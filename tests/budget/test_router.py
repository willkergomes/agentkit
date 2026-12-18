"""Offline unit tests for BudgetRouter policies, downgrade, spend-cap propagation, and concurrency."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

from agentkit.budget import (
    AccountProfile,
    ActualUsage,
    BudgetRouter,
    CallSpec,
    CircuitState,
    DefaultTokenEstimator,
    ErrorKind,
    MediaItem,
    ProviderError,
    RouterConfig,
    RoutingAction,
    SQLiteQuotaLedger,
)


def _now() -> datetime:
    return datetime(2026, 6, 15, 12, 0, tzinfo=UTC)


def _free(pid: str, priority: int, *, account_id: str = "free-1", **kw: object) -> AccountProfile:
    base = {
        "profile_id": pid,
        "provider": "gemini",
        "account_id": account_id,
        "model": "gemini-free",
        "tier": "free",
        "priority": priority,
        "rpm": 1,
        "rpd": 10,
        "safety_margin": 1.0,
        "supports_vision": True,
        "supports_thinking": True,
    }
    base.update(kw)
    return AccountProfile(**base)  # type: ignore[arg-type]


def _paid(pid: str, priority: int, *, account_id: str = "paid-1", **kw: object) -> AccountProfile:
    base = {
        "profile_id": pid,
        "provider": "gemini",
        "account_id": account_id,
        "model": "gemini-pro",
        "tier": "paid",
        "priority": priority,
        "rpm": 10,
        "rpd": 1000,
        "safety_margin": 1.0,
        "input_cost_per_1m": 2.0,
        "output_cost_per_1m": 10.0,
        "thinking_cost_per_1m": 10.0,
        "supports_vision": True,
        "supports_thinking": True,
    }
    base.update(kw)
    return AccountProfile(**base)  # type: ignore[arg-type]


def test_rate_limit_policies_same_tier_wait_and_fallback() -> None:
    now = _now()
    f1 = _free("free-a", 0, account_id="acct-fa", rpm=1)
    f2 = _free("free-b", 1, account_id="acct-fb", rpm=1)
    p1 = _paid("paid-a", 2, account_id="acct-pa", rpm=10)
    spec = CallSpec(task_type="qa", prompt_text="hello")

    # 1) same_tier_fallback_then_wait: free-a saturated -> uses free-b (same tier);
    #    both free saturated -> WAIT before escalating to paid.
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [f1, f2, p1],
            ledger,
            config=RouterConfig(rate_limit_policy="same_tier_fallback_then_wait", max_wait_seconds=60.0),
            clock=lambda: now,
        )
        d1 = router.plan_call(spec)
        assert d1.action == RoutingAction.ALLOW
        assert d1.profile is not None and d1.profile.profile_id == "free-a"

        d2 = router.plan_call(spec)
        assert d2.action == RoutingAction.FALLBACK
        assert d2.profile is not None and d2.profile.profile_id == "free-b"

        # Record calls so wait_seconds is calculable (< 60s).
        router.record_outcome(
            "free-a",
            spec,
            d1.estimate,  # type: ignore[arg-type]
            ActualUsage(input_tokens=5, output_tokens=5, timestamp_utc=now - timedelta(seconds=10)),
            reservation_id=d1.reservation_id,
        )
        router.record_outcome(
            "free-b",
            spec,
            d2.estimate,  # type: ignore[arg-type]
            ActualUsage(input_tokens=5, output_tokens=5, timestamp_utc=now - timedelta(seconds=20)),
            reservation_id=d2.reservation_id,
        )
        d3 = router.plan_call(spec)
        assert d3.action == RoutingAction.WAIT
        assert d3.profile is not None and d3.profile.profile_id == "free-b"  # shorter wait (40s)

    # 2) wait policy: waits immediately on free-a instead of using free-b.
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [f1, f2, p1],
            ledger,
            config=RouterConfig(rate_limit_policy="wait", max_wait_seconds=60.0),
            clock=lambda: now,
        )
        d1 = router.plan_call(spec)
        router.record_outcome(
            "free-a",
            spec,
            d1.estimate,  # type: ignore[arg-type]
            ActualUsage(input_tokens=5, output_tokens=5, timestamp_utc=now - timedelta(seconds=10)),
            reservation_id=d1.reservation_id,
        )
        d2 = router.plan_call(spec)
        assert d2.action == RoutingAction.WAIT
        assert d2.profile is not None and d2.profile.profile_id == "free-a"

    # 3) fallback policy: immediately escalates to paid if free tier saturated.
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [f1, p1],
            ledger,
            config=RouterConfig(rate_limit_policy="fallback", max_wait_seconds=60.0),
            clock=lambda: now,
        )
        d1 = router.plan_call(spec)
        assert d1.profile is not None and d1.profile.profile_id == "free-a"
        d2 = router.plan_call(spec)
        assert d2.action == RoutingAction.FALLBACK
        assert d2.profile is not None and d2.profile.profile_id == "paid-a"


def test_downgrade_records_calibration_under_effective_thinking_level() -> None:
    now = _now()
    profile = _paid("paid-1", 0)
    # HIGH thinking = 4096 tokens * $10/1M = $0.04096 + output; LOW/NONE fits under $0.005.
    spec = CallSpec(
        task_type="reason",
        prompt_text="Explain briefly.",
        expected_output_tokens=100,
        thinking_level="HIGH",
        max_cost_usd=0.005,
        allow_downgrade=True,
    )
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [profile],
            ledger,
            estimator=DefaultTokenEstimator(use_tiktoken=False),
            clock=lambda: now,
        )
        decision = router.plan_call(spec)
        assert decision.action == RoutingAction.DOWNGRADE
        assert decision.effective_thinking_level in ("LOW", "NONE")
        assert decision.profile is not None and decision.estimate is not None

        router.record_outcome(
            decision.profile.profile_id,
            spec,
            decision.estimate,
            ActualUsage(input_tokens=10, output_tokens=80, thinking_tokens=120, timestamp_utc=now),
            reservation_id=decision.reservation_id,
            effective_thinking_level=decision.effective_thinking_level,
        )

        assert ledger.get_calibration("gemini", "gemini-pro", "reason", "HIGH") is None
        downgraded_cal = ledger.get_calibration(
            "gemini",
            "gemini-pro",
            "reason",
            decision.effective_thinking_level,  # type: ignore[arg-type]
        )
        assert downgraded_cal is not None
        assert downgraded_cal.sample_count == 1
        assert downgraded_cal.output_tokens_p50 == 80


def test_defer_batch_respects_eligibility_and_attaches_profile() -> None:
    now = _now()
    small_batch = _paid(
        "small-batch",
        0,
        context_window=50,
        supports_batch_api=True,
        supports_vision=False,
    )
    valid_batch = _paid(
        "valid-batch",
        1,
        context_window=10_000,
        supports_batch_api=True,
        supports_vision=True,
        input_cost_per_1m=100.0,
        output_cost_per_1m=100.0,
    )
    spec = CallSpec(
        task_type="img_batch",
        prompt_text="describe",
        media_items=(MediaItem(kind="image", width=256, height=256),),
        max_cost_usd=0.0001,
        allow_batch_defer=True,
        allow_downgrade=False,
    )

    # When a valid batch-capable profile exists (rejected only by cost), DEFER_BATCH attaches it.
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter([small_batch, valid_batch], ledger, clock=lambda: now)
        decision = router.plan_call(spec)
        assert decision.action == RoutingAction.DEFER_BATCH
        assert decision.profile is not None
        assert decision.profile.profile_id == "valid-batch"

    # When the only batch profile fails capability/context checks, DENY (not DEFER_BATCH).
    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter([small_batch], ledger, clock=lambda: now)
        decision = router.plan_call(spec)
        assert decision.action == RoutingAction.DENY
        assert decision.profile is None


def test_fatal_spend_cap_propagates_to_same_account_siblings_only() -> None:
    now = _now()
    p_a1 = _paid("acctA-flash", 0, account_id="acct-A", model="gemini-flash")
    p_a2 = _paid("acctA-pro", 1, account_id="acct-A", model="gemini-pro")
    p_b1 = _paid("acctB-flash", 2, account_id="acct-B", model="gemini-flash")
    spec = CallSpec(task_type="qa", prompt_text="hello")

    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter([p_a1, p_a2, p_b1], ledger, clock=lambda: now)
        d1 = router.plan_call(spec)
        assert d1.profile is not None and d1.profile.profile_id == "acctA-flash"

        router.record_error(
            "acctA-flash",
            ProviderError(kind=ErrorKind.FATAL_SPEND_CAP, message="Monthly spend cap hit"),
            reservation_id=d1.reservation_id,
        )

        # Both profiles on acct-A must be OPEN; acct-B remains CLOSED and selected as fallback.
        assert router.circuit_breaker.get_status("acctA-flash").state == CircuitState.OPEN
        assert router.circuit_breaker.get_status("acctA-pro").state == CircuitState.OPEN
        assert router.circuit_breaker.get_status("acctB-flash").state == CircuitState.CLOSED

        d2 = router.plan_call(spec)
        assert d2.action == RoutingAction.FALLBACK
        assert d2.profile is not None and d2.profile.profile_id == "acctB-flash"


def test_concurrent_plan_call_never_over_admits() -> None:
    now = _now()
    profile = _free("tight", 0, rpm=3, rpd=3, safety_margin=1.0)
    spec = CallSpec(task_type="burst", prompt_text="hello")

    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [profile],
            ledger,
            config=RouterConfig(rate_limit_policy="fallback", max_wait_seconds=60.0),
            clock=lambda: now,
        )
        with ThreadPoolExecutor(max_workers=12) as pool:
            decisions = list(pool.map(lambda _: router.plan_call(spec), range(20)))

        admitted = [d for d in decisions if d.action == RoutingAction.ALLOW]
        assert len(admitted) == 3
        assert all(d.reservation_id is not None for d in admitted)
        assert all(d.action != RoutingAction.ALLOW for d in decisions if d not in admitted)
