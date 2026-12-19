"""Per-actor quota enforcement (ActorQuotaGuard, PlanRegistry, and GuardedBudgetRouter)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from .ledger import resolve_timezone
from .models import (
    ActorUsageSnapshot,
    ActualUsage,
    BreakerStatus,
    CallSpec,
    Modality,
    ProviderError,
    RateLimitSnapshot,
    RoutingAction,
    RoutingDecision,
)
from .protocols import ActorQuotaStore
from .router import BudgetRouter


def _actor_day_start_utc(tz_name: str, now_utc: datetime) -> datetime:
    tz = resolve_timezone(tz_name)
    local_now = now_utc.astimezone(tz)
    local_start = datetime(local_now.year, local_now.month, local_now.day, 0, 0, 0, tzinfo=tz)
    return local_start.astimezone(UTC)


def _spec_modality(spec: CallSpec) -> Modality:
    return (
        "multimodal"
        if (spec.requires_vision or spec.requires_video or bool(spec.media_items))
        else "text"
    )


@dataclass(frozen=True)
class ActorQuotaPolicy:
    """Per-plan limits enforced before touching provider-level BudgetRouter."""

    plan_id: str
    unlimited: bool = False
    requests_per_minute: int | None = None
    text_requests_per_day: int | None = None
    multimodal_requests_per_day: int | None = None
    multimodal_requests_per_scope: int | None = None
    estimated_tokens_per_day: int | None = None
    daily_budget_usd: float | None = None
    quota_reset_tz: str = "UTC"


@dataclass(frozen=True)
class ActorQuotaDecision:
    """Outcome of ActorQuotaGuard.check_and_reserve()."""

    allowed: bool
    actor_id: str
    plan_id: str
    reason: str = ""
    retry_after_sec: float = 0.0
    reservation_id: str | None = None


@dataclass(frozen=True)
class GuardedRoutingDecision:
    """Combined decision from GuardedBudgetRouter.plan_call()."""

    routing: RoutingDecision
    actor_decision: ActorQuotaDecision
    actor_id: str
    scope_id: str | None = None
    modality: Modality = "text"

    @property
    def action(self) -> RoutingAction:
        return self.routing.action


class PlanRegistry:
    """Config-driven registry mapping plan IDs to ActorQuotaPolicy objects."""

    def __init__(
        self,
        plans: Mapping[str, ActorQuotaPolicy],
        *,
        default_plan_id: str = "free",
    ) -> None:
        if default_plan_id not in plans:
            raise ValueError(
                f"default_plan_id {default_plan_id!r} not found in plans: {sorted(plans)}"
            )
        self._plans = dict(plans)
        self.default_plan_id = default_plan_id

    @property
    def plans(self) -> Mapping[str, ActorQuotaPolicy]:
        return dict(self._plans)

    def resolve(self, plan_id: str | None = None, *, strict: bool = False) -> ActorQuotaPolicy:
        if plan_id is None:
            return self._plans[self.default_plan_id]
        policy = self._plans.get(plan_id)
        if policy is not None:
            return policy
        if strict:
            raise KeyError(f"Unknown plan_id: {plan_id!r}")
        return self._plans[self.default_plan_id]

    @classmethod
    def from_mapping(
        cls,
        raw: Mapping[str, Mapping[str, Any]],
        *,
        default_plan_id: str = "free",
    ) -> PlanRegistry:
        policies: dict[str, ActorQuotaPolicy] = {}
        for key, cfg in raw.items():
            plan_id = str(cfg.get("plan_id") or key)
            policies[key] = ActorQuotaPolicy(
                plan_id=plan_id,
                unlimited=bool(cfg.get("unlimited", False)),
                requests_per_minute=(
                    int(cfg["requests_per_minute"])
                    if cfg.get("requests_per_minute") is not None
                    else None
                ),
                text_requests_per_day=(
                    int(cfg["text_requests_per_day"])
                    if cfg.get("text_requests_per_day") is not None
                    else None
                ),
                multimodal_requests_per_day=(
                    int(cfg["multimodal_requests_per_day"])
                    if cfg.get("multimodal_requests_per_day") is not None
                    else None
                ),
                multimodal_requests_per_scope=(
                    int(cfg["multimodal_requests_per_scope"])
                    if cfg.get("multimodal_requests_per_scope") is not None
                    else None
                ),
                estimated_tokens_per_day=(
                    int(cfg["estimated_tokens_per_day"])
                    if cfg.get("estimated_tokens_per_day") is not None
                    else None
                ),
                daily_budget_usd=(
                    float(cfg["daily_budget_usd"])
                    if cfg.get("daily_budget_usd") is not None
                    else None
                ),
                quota_reset_tz=str(cfg.get("quota_reset_tz", "UTC")),
            )
        return cls(policies, default_plan_id=default_plan_id)


class ActorQuotaGuard:
    """Thread-safe per-actor quota checker and reservation guard."""

    def __init__(
        self,
        store: ActorQuotaStore,
        registry: PlanRegistry,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.store = store
        self.registry = registry
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()

    def _now(self) -> datetime:
        dt = self._clock()
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    def check_and_reserve(
        self,
        actor_id: str,
        *,
        plan_id: str | None = None,
        scope_id: str | None = None,
        modality: Modality = "text",
        estimated_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
        reserve: bool = True,
        ttl_sec: float = 120.0,
    ) -> ActorQuotaDecision:
        with self._lock:
            policy = self.registry.resolve(plan_id)
            if policy.unlimited:
                return ActorQuotaDecision(
                    allowed=True,
                    actor_id=actor_id,
                    plan_id=policy.plan_id,
                    reason="unlimited_plan",
                )

            now = self._now()
            day_start = _actor_day_start_utc(policy.quota_reset_tz, now)
            usage = self.store.get_usage(
                actor_id,
                scope_id=scope_id,
                day_start_utc=day_start,
                now_utc=now,
            )

            # RPM check
            if policy.requests_per_minute is not None:
                used_rpm = usage.requests_last_minute + usage.reserved_requests_minute
                if used_rpm + 1 > policy.requests_per_minute:
                    if usage.oldest_minute_event_epoch is not None:
                        retry = max(0.5, (usage.oldest_minute_event_epoch + 60.0) - now.timestamp())
                    else:
                        retry = 60.0
                    return ActorQuotaDecision(
                        allowed=False,
                        actor_id=actor_id,
                        plan_id=policy.plan_id,
                        reason=f"actor_rpm_exceeded:{used_rpm}/{policy.requests_per_minute}",
                        retry_after_sec=round(retry, 3),
                    )

            # Modality daily and scope checks
            if modality == "text" and policy.text_requests_per_day is not None:
                used_txt = usage.text_requests_today + usage.reserved_text_today
                if used_txt + 1 > policy.text_requests_per_day:
                    return ActorQuotaDecision(
                        allowed=False,
                        actor_id=actor_id,
                        plan_id=policy.plan_id,
                        reason=(
                            f"actor_text_rpd_exceeded:{used_txt}/{policy.text_requests_per_day}"
                        ),
                    )

            if modality == "multimodal":
                if policy.multimodal_requests_per_day is not None:
                    used_mm = usage.multimodal_requests_today + usage.reserved_multimodal_today
                    if used_mm + 1 > policy.multimodal_requests_per_day:
                        return ActorQuotaDecision(
                            allowed=False,
                            actor_id=actor_id,
                            plan_id=policy.plan_id,
                            reason=(
                                f"actor_multimodal_rpd_exceeded:"
                                f"{used_mm}/{policy.multimodal_requests_per_day}"
                            ),
                        )
                if scope_id is not None and policy.multimodal_requests_per_scope is not None:
                    used_scope = (
                        usage.multimodal_requests_in_scope + usage.reserved_multimodal_in_scope
                    )
                    if used_scope + 1 > policy.multimodal_requests_per_scope:
                        return ActorQuotaDecision(
                            allowed=False,
                            actor_id=actor_id,
                            plan_id=policy.plan_id,
                            reason=(
                                f"actor_multimodal_scope_exceeded:"
                                f"{used_scope}/{policy.multimodal_requests_per_scope}"
                            ),
                        )

            # Token and daily budget checks
            if policy.estimated_tokens_per_day is not None:
                proj_tok = usage.tokens_today + usage.reserved_tokens_today + max(0, estimated_tokens)
                if proj_tok > policy.estimated_tokens_per_day:
                    return ActorQuotaDecision(
                        allowed=False,
                        actor_id=actor_id,
                        plan_id=policy.plan_id,
                        reason=(
                            f"actor_tokens_per_day_exceeded:"
                            f"{proj_tok}/{policy.estimated_tokens_per_day}"
                        ),
                    )

            if policy.daily_budget_usd is not None:
                proj_cost = usage.spend_today_usd + usage.reserved_cost_usd + max(0.0, estimated_cost_usd)
                if proj_cost > policy.daily_budget_usd:
                    return ActorQuotaDecision(
                        allowed=False,
                        actor_id=actor_id,
                        plan_id=policy.plan_id,
                        reason=(
                            f"actor_daily_budget_exceeded:"
                            f"{proj_cost:.6f}/{policy.daily_budget_usd:.6f}"
                        ),
                    )

            res_id: str | None = None
            if reserve:
                res_id = self.store.reserve(
                    actor_id,
                    scope_id=scope_id,
                    modality=modality,
                    estimated_tokens=estimated_tokens,
                    estimated_cost_usd=estimated_cost_usd,
                    ttl_sec=ttl_sec,
                    now_utc=now,
                )
            return ActorQuotaDecision(
                allowed=True,
                actor_id=actor_id,
                plan_id=policy.plan_id,
                reason="allowed",
                reservation_id=res_id,
            )

    def release_reservation(self, reservation_id: str | None) -> None:
        if reservation_id:
            self.store.release_reservation(reservation_id)

    def record_usage(
        self,
        actor_id: str,
        *,
        scope_id: str | None = None,
        modality: Modality = "text",
        actual_tokens: int,
        actual_cost_usd: float,
        reservation_id: str | None = None,
        timestamp_utc: datetime | None = None,
    ) -> None:
        ts = timestamp_utc if timestamp_utc is not None else self._now()
        self.store.record_usage(
            actor_id,
            scope_id=scope_id,
            modality=modality,
            actual_tokens=actual_tokens,
            actual_cost_usd=actual_cost_usd,
            reservation_id=reservation_id,
            timestamp_utc=ts,
        )


class GuardedBudgetRouter:
    """Composes ActorQuotaGuard in front of BudgetRouter without coupling their stores."""

    def __init__(self, router: BudgetRouter, actor_guard: ActorQuotaGuard) -> None:
        self.router = router
        self.actor_guard = actor_guard

    def _estimate_for_actor(self, spec: CallSpec, modality: Modality) -> tuple[int, float]:
        enabled = sorted(
            (p for p in self.router.profiles if p.enabled),
            key=lambda p: (p.priority_for(modality), p.profile_id),
        )
        if not enabled:
            return 0, 0.0
        est = self.router.estimator.estimate(spec, enabled[0], None)
        return est.worst_case_total_tokens, est.estimated_cost_usd

    def plan_call(
        self,
        spec: CallSpec,
        *,
        actor_id: str,
        plan_id: str | None = None,
        scope_id: str | None = None,
    ) -> GuardedRoutingDecision:
        modality = _spec_modality(spec)
        est_tokens, est_cost = self._estimate_for_actor(spec, modality)
        actor_dec = self.actor_guard.check_and_reserve(
            actor_id,
            plan_id=plan_id,
            scope_id=scope_id,
            modality=modality,
            estimated_tokens=est_tokens,
            estimated_cost_usd=est_cost,
            reserve=True,
        )
        if not actor_dec.allowed:
            return GuardedRoutingDecision(
                routing=RoutingDecision(
                    action=RoutingAction.DENY_ACTOR_QUOTA,
                    wait_seconds=actor_dec.retry_after_sec,
                    reason=actor_dec.reason,
                ),
                actor_decision=actor_dec,
                actor_id=actor_id,
                scope_id=scope_id,
                modality=modality,
            )

        routing = self.router.plan_call(spec)
        if routing.action not in (
            RoutingAction.ALLOW,
            RoutingAction.FALLBACK,
            RoutingAction.DOWNGRADE,
        ):
            self.actor_guard.release_reservation(actor_dec.reservation_id)
            actor_dec = ActorQuotaDecision(
                allowed=actor_dec.allowed,
                actor_id=actor_dec.actor_id,
                plan_id=actor_dec.plan_id,
                reason=actor_dec.reason,
                retry_after_sec=actor_dec.retry_after_sec,
                reservation_id=None,
            )

        return GuardedRoutingDecision(
            routing=routing,
            actor_decision=actor_dec,
            actor_id=actor_id,
            scope_id=scope_id,
            modality=modality,
        )

    def record_outcome(
        self,
        decision: GuardedRoutingDecision,
        spec: CallSpec,
        usage: ActualUsage,
        *,
        rate_limits: RateLimitSnapshot | None = None,
    ) -> None:
        if decision.routing.profile is not None and decision.routing.estimate is not None:
            self.router.record_outcome(
                decision.routing.profile.profile_id,
                spec,
                decision.routing.estimate,
                usage,
                rate_limits=rate_limits,
                reservation_id=decision.routing.reservation_id,
                effective_thinking_level=decision.routing.effective_thinking_level,
            )
        self.actor_guard.record_usage(
            decision.actor_id,
            scope_id=decision.scope_id,
            modality=decision.modality,
            actual_tokens=usage.total_tokens,
            actual_cost_usd=usage.cost_usd,
            reservation_id=decision.actor_decision.reservation_id,
            timestamp_utc=usage.timestamp_utc,
        )

    def record_error(
        self,
        decision: GuardedRoutingDecision,
        error: ProviderError,
    ) -> BreakerStatus:
        self.actor_guard.release_reservation(decision.actor_decision.reservation_id)
        if decision.routing.profile is None:
            raise ValueError("Cannot record provider error for a decision without a profile")
        return self.router.record_error(
            decision.routing.profile.profile_id,
            error,
            reservation_id=decision.routing.reservation_id,
        )


__all__ = [
    "ActorQuotaDecision",
    "ActorQuotaGuard",
    "ActorQuotaPolicy",
    "ActorUsageSnapshot",
    "GuardedBudgetRouter",
    "GuardedRoutingDecision",
    "PlanRegistry",
]
