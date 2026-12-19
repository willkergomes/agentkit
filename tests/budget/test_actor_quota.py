"""Offline unit tests for ActorQuotaGuard, PlanRegistry, SQLiteActorQuotaStore, and GuardedBudgetRouter."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from agentkit.budget import (
    AccountProfile,
    ActorQuotaGuard,
    ActorQuotaStore,
    ActualUsage,
    BudgetRouter,
    CallSpec,
    CircuitState,
    ErrorKind,
    GuardedBudgetRouter,
    MediaItem,
    PlanRegistry,
    ProviderError,
    RoutingAction,
    SQLiteActorQuotaStore,
    SQLiteQuotaLedger,
)


class _FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _registry() -> PlanRegistry:
    return PlanRegistry.from_mapping(
        {
            "free": {
                "requests_per_minute": 2,
                "text_requests_per_day": 3,
                "multimodal_requests_per_day": 5,
                "multimodal_requests_per_scope": 1,
                "estimated_tokens_per_day": 5_000,
                "daily_budget_usd": 0.10,
            },
            "admin": {"unlimited": True},
        },
        default_plan_id="free",
    )


def _profile(pid: str = "p1", *, rpm: int = 100, rpd: int = 1000) -> AccountProfile:
    return AccountProfile(
        profile_id=pid,
        provider="gemini",
        account_id="acct-1",
        model="gemini-flash",
        tier="paid",
        rpm=rpm,
        rpd=rpd,
        safety_margin=1.0,
        input_cost_per_1m=1.0,
        output_cost_per_1m=2.0,
        supports_vision=True,
    )


def test_plan_registry_resolution_and_strict_mode() -> None:
    reg = _registry()
    assert reg.resolve(None).plan_id == "free"
    assert reg.resolve("unknown").plan_id == "free"
    assert reg.resolve("admin").unlimited is True
    with pytest.raises(KeyError):
        reg.resolve("unknown", strict=True)


def test_actor_quota_guard_enforces_rpm_rpd_scope_tokens_budget_and_unlimited(tmp_path: Path) -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=UTC))
    db_file = tmp_path / "actor.sqlite"
    with SQLiteActorQuotaStore(db_file) as store:
        assert isinstance(store, ActorQuotaStore)
        guard = ActorQuotaGuard(store, _registry(), clock=clock)

        # Scope-scoped multimodal limit: scope A exhausted does NOT block scope B.
        d_a1 = guard.check_and_reserve("u1", scope_id="conv-A", modality="multimodal")
        assert d_a1.allowed is True
        guard.record_usage(
            "u1",
            scope_id="conv-A",
            modality="multimodal",
            actual_tokens=100,
            actual_cost_usd=0.01,
            reservation_id=d_a1.reservation_id,
        )
        d_a2 = guard.check_and_reserve("u1", scope_id="conv-A", modality="multimodal")
        assert d_a2.allowed is False
        assert "actor_multimodal_scope_exceeded" in d_a2.reason

        d_b1 = guard.check_and_reserve("u1", scope_id="conv-B", modality="multimodal")
        assert d_b1.allowed is True
        guard.release_reservation(d_b1.reservation_id)

        # RPM limit (2/min): 2nd call hits RPM with retry_after_sec > 0.
        d_txt = guard.check_and_reserve("u1", modality="text")
        assert d_txt.allowed is True
        d_rpm = guard.check_and_reserve("u1", modality="text")
        assert d_rpm.allowed is False
        assert "actor_rpm_exceeded" in d_rpm.reason
        assert d_rpm.retry_after_sec > 0.0
        guard.release_reservation(d_txt.reservation_id)

        # Admin unlimited plan bypasses all actor limits.
        for _ in range(5):
            assert guard.check_and_reserve("staff", plan_id="admin", modality="text").allowed

        # estimated_tokens_per_day check on a fresh actor.
        d_tok = guard.check_and_reserve("u2", modality="text", estimated_tokens=6_000)
        assert d_tok.allowed is False
        assert "actor_tokens_per_day_exceeded" in d_tok.reason

        # daily_budget_usd check on a fresh actor.
        d_bud = guard.check_and_reserve("u3", modality="text", estimated_cost_usd=0.50)
        assert d_bud.allowed is False
        assert "actor_daily_budget_exceeded" in d_bud.reason

        # Text RPD check (3/day across separate minutes).
        for i in range(3):
            dec = guard.check_and_reserve("u4", modality="text")
            assert dec.allowed is True
            guard.record_usage(
                "u4",
                modality="text",
                actual_tokens=10,
                actual_cost_usd=0.001,
                reservation_id=dec.reservation_id,
            )
            clock.advance(65.0)
        d_rpd = guard.check_and_reserve("u4", modality="text")
        assert d_rpd.allowed is False
        assert "actor_text_rpd_exceeded" in d_rpd.reason


def test_guarded_budget_router_denial_error_release_and_concurrency(tmp_path: Path) -> None:
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=UTC))
    spec = CallSpec(
        task_type="vision",
        prompt_text="check",
        media_items=(MediaItem(kind="image", width=128, height=128),),
    )

    with (
        SQLiteQuotaLedger(":memory:") as ledger,
        SQLiteActorQuotaStore(tmp_path / "actor_g.sqlite") as store,
    ):
        router = BudgetRouter([_profile()], ledger, clock=clock)
        guard = ActorQuotaGuard(store, _registry(), clock=clock)
        guarded = GuardedBudgetRouter(router, guard)

        # 1) Provider error releases actor reservation without burning user quota.
        g1 = guarded.plan_call(spec, actor_id="u1", scope_id="s1")
        assert g1.action == RoutingAction.ALLOW
        guarded.record_error(
            g1,
            ProviderError(kind=ErrorKind.PROVIDER_5XX, message="503", status_code=503),
        )
        # Re-attempt succeeds because reservation was released.
        g2 = guarded.plan_call(spec, actor_id="u1", scope_id="s1")
        assert g2.action == RoutingAction.ALLOW
        guarded.record_outcome(
            g2,
            spec,
            ActualUsage(input_tokens=20, output_tokens=10, cost_usd=0.001, timestamp_utc=clock()),
        )

        # 2) Actor quota exhausted returns DENY_ACTOR_QUOTA with zero CircuitBreaker mutation.
        g3 = guarded.plan_call(spec, actor_id="u1", scope_id="s1")
        assert g3.action == RoutingAction.DENY_ACTOR_QUOTA
        assert router.circuit_breaker.get_status("p1").state == CircuitState.CLOSED
        assert router.circuit_breaker.get_status("p1").failure_count == 0  # g2 reset; g3 untouched

        # 3) Concurrent plan_call respects tight actor RPM=2 with zero over-admission.
        with ThreadPoolExecutor(max_workers=8) as pool:
            decisions = list(
                pool.map(
                    lambda _: guarded.plan_call(
                        CallSpec(task_type="chat", prompt_text="hi"),
                        actor_id="burst-user",
                    ),
                    range(12),
                )
            )
        admitted = [d for d in decisions if d.action == RoutingAction.ALLOW]
        denied = [d for d in decisions if d.action == RoutingAction.DENY_ACTOR_QUOTA]
        assert len(admitted) == 2
        assert len(denied) == 10
