"""Offline tests for v0.2.0 budget capabilities: modality routing, pacer, and TimeoutExecutor."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from agentkit.budget import (
    AccountProfile,
    BudgetRouter,
    CallSpec,
    ErrorKind,
    MediaItem,
    ProviderError,
    RouterConfig,
    RoutingAction,
    SQLiteQuotaLedger,
    TimeoutExecutor,
)


class _FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def test_modality_routing_selects_preferred_model_per_modality() -> None:
    hydrogen = AccountProfile(
        profile_id="hydrogen",
        provider="gemini",
        account_id="acct-1",
        model="gemini-4-hydrogen",
        tier="paid",
        priority=10,
        modality_priorities={"text": 0, "multimodal": 2},
        supports_vision=True,
    )
    neon = AccountProfile(
        profile_id="neon",
        provider="gemini",
        account_id="acct-1",
        model="gemini-4-neon",
        tier="paid",
        priority=10,
        modality_priorities={"text": 2, "multimodal": 0},
        supports_vision=True,
    )
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=UTC))

    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter([hydrogen, neon], ledger, clock=clock)

        d_text = router.plan_call(CallSpec(task_type="chat", prompt_text="hello"))
        assert d_text.action == RoutingAction.ALLOW
        assert d_text.profile is not None and d_text.profile.profile_id == "hydrogen"

        d_vision = router.plan_call(
            CallSpec(task_type="vision", prompt_text="describe", requires_vision=True)
        )
        assert d_vision.action == RoutingAction.ALLOW
        assert d_vision.profile is not None and d_vision.profile.profile_id == "neon"

        d_media = router.plan_call(
            CallSpec(
                task_type="img",
                prompt_text="check",
                media_items=(MediaItem(kind="image", width=256, height=256),),
            )
        )
        assert d_media.action == RoutingAction.ALLOW
        assert d_media.profile is not None and d_media.profile.profile_id == "neon"


def test_quota_pacer_waits_and_rolls_back_on_model_not_found() -> None:
    p1 = AccountProfile(
        profile_id="retired-model",
        provider="gemini",
        account_id="acct-1",
        model="old-model",
        tier="paid",
        priority=0,
    )
    p2 = AccountProfile(
        profile_id="live-model",
        provider="gemini",
        account_id="acct-1",
        model="new-model",
        tier="paid",
        priority=1,
    )
    clock = _FakeClock(datetime(2026, 6, 15, 12, 0, tzinfo=UTC))
    spec = CallSpec(task_type="qa", prompt_text="hi")

    with SQLiteQuotaLedger(":memory:") as ledger:
        router = BudgetRouter(
            [p1, p2],
            ledger,
            config=RouterConfig(min_interval_seconds=15.0),
            clock=clock,
        )

        d1 = router.plan_call(spec)
        assert d1.action == RoutingAction.ALLOW
        assert d1.profile is not None and d1.profile.profile_id == "retired-model"

        # Immediate second call hits pacer WAIT.
        d_wait = router.plan_call(spec)
        assert d_wait.action == RoutingAction.WAIT
        assert d_wait.wait_seconds == 15.0
        assert "quota_pacer" in d_wait.reason

        # MODEL_NOT_FOUND (404) rolls back pacer so fallback dispatches immediately.
        router.record_error(
            "retired-model",
            ProviderError(kind=ErrorKind.MODEL_NOT_FOUND, message="404 retired", status_code=404),
            reservation_id=d1.reservation_id,
        )
        d_fb = router.plan_call(spec)
        assert d_fb.action == RoutingAction.FALLBACK
        assert d_fb.profile is not None and d_fb.profile.profile_id == "live-model"

        # Subsequent call waits full interval until clock advances >= 15s.
        assert router.plan_call(spec).action == RoutingAction.WAIT
        clock.advance(15.0)
        d_ok = router.plan_call(spec)
        assert d_ok.action == RoutingAction.FALLBACK
        assert d_ok.profile is not None and d_ok.profile.profile_id == "live-model"


def test_timeout_executor_fast_and_timeout_with_and_without_fallback() -> None:
    with TimeoutExecutor(timeout_sec=0.05) as executor:
        fast = executor.run(lambda: "ok")
        assert fast.timed_out is False
        assert fast.used_fallback is False
        assert fast.value == "ok"

        slow_fb = executor.run(
            lambda: (time.sleep(0.5), "late")[1],
            fallback=lambda: "fallback-val",
        )
        assert slow_fb.timed_out is True
        assert slow_fb.used_fallback is True
        assert slow_fb.value == "fallback-val"

        slow_no_fb = executor.run(lambda: (time.sleep(0.5), "late")[1])
        assert slow_no_fb.timed_out is True
        assert slow_no_fb.used_fallback is False
        assert slow_no_fb.value is None
