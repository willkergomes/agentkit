"""Strict per-tier budget routing over a shared QuotaLedger with fail-closed sanitization."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from .models import (
    AccountProfile,
    ActualUsage,
    CallSpec,
    ProviderCallError,
    ProviderError,
    RoutingAction,
    RoutingDecision,
)
from .protocols import LLMProvider, QuotaLedger, TokenEstimator
from .router import BudgetRouter, RouterConfig

_ADMITTED_ACTIONS = frozenset(
    {RoutingAction.ALLOW, RoutingAction.FALLBACK, RoutingAction.DOWNGRADE}
)


@dataclass(frozen=True)
class SanitizationDecision:
    """Result returned by a PromptSanitizer hook before cloud/external dispatch."""

    allowed: bool
    text: str
    redactions_count: int = 0
    rejection_reason: str | None = None


@runtime_checkable
class PromptSanitizer(Protocol):
    """PEP 544 sanitization hook invoked before dispatching to sanitizer-gated tiers."""

    def sanitize(
        self, text: str, *, tier: str, external_untrusted: bool = False
    ) -> SanitizationDecision:
        """Inspect and optionally redact prompt text; return SanitizationDecision."""
        ...


@dataclass(frozen=True)
class TierLaneConfig:
    """Configuration for a single execution lane bound to an isolated tier."""

    tier: str
    profile: AccountProfile
    provider: LLMProvider
    require_sanitizer: bool = False
    router_config: RouterConfig | None = None

    def __post_init__(self) -> None:
        if not self.tier.strip():
            raise ValueError("tier must be non-empty")


@dataclass(frozen=True)
class TieredCallResult:
    """Outcome of TieredBudgetRouter.invoke()."""

    ok: bool
    tier: str
    action: RoutingAction
    profile_id: str = ""
    model: str = ""
    text: str = ""
    usage: ActualUsage | None = None
    error: ProviderError | None = None
    rejection_reason: str | None = None
    redactions_count: int = 0
    wait_seconds: float | None = None
    decision: RoutingDecision | None = None


class TieredBudgetRouter:
    """Enforces strict per-tier routing over a shared QuotaLedger without cross-tier failover."""

    def __init__(
        self,
        ledger: QuotaLedger,
        lanes: Sequence[TierLaneConfig],
        *,
        estimator: TokenEstimator | None = None,
        sanitizer: PromptSanitizer | None = None,
        default_router_config: RouterConfig | None = None,
    ) -> None:
        if not lanes:
            raise ValueError("lanes must not be empty")

        self.ledger = ledger
        self._sanitizer = sanitizer
        self._providers: dict[str, LLMProvider] = {}
        grouped: dict[str, list[TierLaneConfig]] = {}

        for lane in lanes:
            pid = lane.profile.profile_id
            if pid in self._providers:
                raise ValueError(f"Duplicate profile_id across lanes: {pid!r}")
            self._providers[pid] = lane.provider
            key = lane.tier.strip()
            grouped.setdefault(key, []).append(lane)

        self._routers: dict[str, BudgetRouter] = {}
        self._requires_sanitizer: dict[str, bool] = {}

        for key, tier_lanes in grouped.items():
            profiles = [lane.profile for lane in tier_lanes]
            tier_cfg = next(
                (lane.router_config for lane in tier_lanes if lane.router_config is not None),
                default_router_config,
            )
            self._routers[key] = BudgetRouter(
                profiles, ledger, estimator=estimator, config=tier_cfg
            )
            self._requires_sanitizer[key] = any(lane.require_sanitizer for lane in tier_lanes)

    @property
    def tiers(self) -> tuple[str, ...]:
        """Ordered tuple of configured tier names."""
        return tuple(self._routers.keys())

    def router_for(self, tier: str) -> BudgetRouter | None:
        """Return the isolated BudgetRouter for a tier, or None if unknown."""
        return self._routers.get(tier.strip())

    def plan_call(self, tier: str, spec: CallSpec) -> RoutingDecision:
        """Plan admission strictly within the requested tier (never falls over to another tier)."""
        key = tier.strip()
        router = self._routers.get(key)
        if router is None:
            return RoutingDecision(action=RoutingAction.DENY, reason=f"unknown_tier:{tier}")
        return router.plan_call(spec)

    def invoke(
        self, tier: str, spec: CallSpec, *, external_untrusted: bool = False
    ) -> TieredCallResult:
        """Enforce sanitization (if required), route strictly within tier, and invoke provider."""
        key = tier.strip()
        router = self._routers.get(key)
        if router is None:
            return TieredCallResult(
                ok=False, tier=key, action=RoutingAction.DENY, rejection_reason=f"unknown_tier:{tier}"
            )

        eff_spec = spec
        redactions_count = 0
        if self._requires_sanitizer[key]:
            if self._sanitizer is None:
                return TieredCallResult(
                    ok=False,
                    tier=key,
                    action=RoutingAction.DENY,
                    rejection_reason="sanitizer_required",
                )
            san = self._sanitizer.sanitize(
                spec.prompt_text, tier=key, external_untrusted=external_untrusted
            )
            if not san.allowed:
                return TieredCallResult(
                    ok=False,
                    tier=key,
                    action=RoutingAction.DENY,
                    rejection_reason=san.rejection_reason or "safety_rejected",
                    redactions_count=san.redactions_count,
                )
            eff_spec = replace(spec, prompt_text=san.text)
            redactions_count = san.redactions_count

        decision = router.plan_call(eff_spec)
        if (
            decision.action not in _ADMITTED_ACTIONS
            or decision.profile is None
            or decision.estimate is None
        ):
            return TieredCallResult(
                ok=False,
                tier=key,
                action=decision.action,
                profile_id=decision.profile.profile_id if decision.profile else "",
                model=decision.profile.model if decision.profile else "",
                rejection_reason=decision.reason,
                redactions_count=redactions_count,
                wait_seconds=decision.wait_seconds,
                decision=decision,
            )

        profile = decision.profile
        estimate = decision.estimate
        provider = self._providers[profile.profile_id]

        try:
            resp = provider.invoke(profile, eff_spec)
        except ProviderCallError as exc:
            router.record_error(
                profile.profile_id, exc.error, reservation_id=decision.reservation_id
            )
            return TieredCallResult(
                ok=False,
                tier=key,
                action=decision.action,
                profile_id=profile.profile_id,
                model=profile.model,
                error=exc.error,
                rejection_reason=exc.error.message,
                redactions_count=redactions_count,
                decision=decision,
            )
        except BaseException:
            if decision.reservation_id:
                self.ledger.release_reservation(decision.reservation_id)
            raise

        router.record_outcome(
            profile.profile_id,
            eff_spec,
            estimate,
            resp.usage,
            rate_limits=resp.rate_limits,
            reservation_id=decision.reservation_id,
            effective_thinking_level=decision.effective_thinking_level,
        )
        return TieredCallResult(
            ok=True,
            tier=key,
            action=decision.action,
            profile_id=profile.profile_id,
            model=profile.model,
            text=resp.text,
            usage=resp.usage,
            redactions_count=redactions_count,
            decision=decision,
        )
