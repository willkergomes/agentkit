"""BudgetRouter: pre-flight admission control and multi-account/model routing."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime

from ._pacer import _QuotaPacer
from .circuit_breaker import CircuitBreaker
from .estimator import DefaultTokenEstimator
from .models import (
    AccountProfile,
    ActualUsage,
    BreakerStatus,
    CallSpec,
    ErrorKind,
    HeaderMode,
    Modality,
    ProviderError,
    RateLimitPolicy,
    RateLimitSnapshot,
    RoutingAction,
    RoutingDecision,
    ThinkingLevel,
    TokenEstimate,
    UsageSnapshot,
)
from .protocols import QuotaLedger, TokenEstimator


@dataclass(frozen=True)
class RouterConfig:
    """Parameterizable routing and admission-control trade-offs."""

    rate_limit_policy: RateLimitPolicy = "same_tier_fallback_then_wait"
    max_wait_seconds: float = 30.0
    reserve_on_allow: bool = True
    reservation_ttl_sec: float = 120.0
    enable_thinking_downgrade: bool = True
    thinking_fallback_order: tuple[ThinkingLevel, ...] = ("HIGH", "MEDIUM", "LOW", "NONE")
    min_interval_seconds: float = 0.0
    propagate_group_daily_quota: bool = True

    def __post_init__(self) -> None:
        if self.min_interval_seconds < 0.0:
            raise ValueError(f"min_interval_seconds must be >= 0.0, got {self.min_interval_seconds}")


@dataclass(frozen=True)
class _WaitCandidate:
    profile: AccountProfile
    estimate: TokenEstimate
    wait_seconds: float
    thinking_level: ThinkingLevel
    reason: str


class BudgetRouter:
    """Evaluates candidate AccountProfiles before any LLM network call."""

    def __init__(
        self,
        profiles: Sequence[AccountProfile],
        ledger: QuotaLedger,
        estimator: TokenEstimator | None = None,
        circuit_breaker: CircuitBreaker | None = None,
        *,
        config: RouterConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._profiles = sorted(profiles, key=lambda p: (p.priority, p.profile_id))
        self._profile_map = {p.profile_id: p for p in self._profiles}
        self.ledger = ledger
        self.estimator = estimator or DefaultTokenEstimator()
        self.config = config or RouterConfig()
        self._clock = clock or (lambda: datetime.now(UTC))
        self.circuit_breaker = circuit_breaker or CircuitBreaker(ledger, clock=self._clock)
        self._pacer = _QuotaPacer(self.config.min_interval_seconds)

    @property
    def profiles(self) -> tuple[AccountProfile, ...]:
        return tuple(self._profiles)

    def _now(self) -> datetime:
        dt = self._clock()
        return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)

    def _header_mode(self) -> HeaderMode:
        return getattr(self.ledger, "header_mode", "conservative")

    def _effective_remaining(
        self, *, limit: int | None, safety_margin: float, used: int, reserved: int, header_remaining: int | None
    ) -> int | None:
        local_rem: int | None = None
        if limit is not None:
            safe_cap = max(0, math.floor(limit * safety_margin))
            local_rem = max(0, safe_cap - used - reserved)

        mode = self._header_mode()
        if mode == "ignore" or header_remaining is None:
            return local_rem
        if mode == "authoritative":
            return max(0, header_remaining - reserved)
        # conservative (default)
        if local_rem is None:
            return max(0, header_remaining - reserved)
        return min(local_rem, max(0, header_remaining - reserved))

    def _estimate_for(self, profile: AccountProfile, spec: CallSpec) -> TokenEstimate:
        cal = self.ledger.get_calibration(profile.provider, profile.model, spec.task_type, spec.thinking_level)
        return self.estimator.estimate(spec, profile, cal)

    def _check_capabilities(self, profile: AccountProfile, spec: CallSpec) -> str | None:
        needs_vision = spec.requires_vision or any(m.kind == "image" for m in spec.media_items)
        needs_video = spec.requires_video or any(m.kind == "video" for m in spec.media_items)
        if needs_vision and not profile.supports_vision:
            return "missing_capability:vision"
        if needs_video and not profile.supports_video:
            return "missing_capability:video"
        return None

    def _check_daily_and_budget(
        self, profile: AccountProfile, estimate: TokenEstimate, usage: UsageSnapshot
    ) -> str | None:
        rem_rpd = self._effective_remaining(
            limit=profile.rpd, safety_margin=profile.safety_margin,
            used=usage.requests_today, reserved=usage.reserved_requests_minute,
            header_remaining=usage.header_remaining_rpd,
        )
        if rem_rpd is not None and rem_rpd < 1:
            return "rpd_exhausted"

        rem_tpd = self._effective_remaining(
            limit=profile.tpd, safety_margin=profile.safety_margin,
            used=usage.tokens_today, reserved=usage.reserved_tokens_minute,
            header_remaining=usage.header_remaining_tpd,
        )
        if rem_tpd is not None and rem_tpd < estimate.worst_case_total_tokens:
            return "tpd_exhausted"

        if profile.daily_budget_usd is not None:
            safe_daily = profile.daily_budget_usd * profile.safety_margin
            projected = usage.spend_today_usd + usage.reserved_cost_usd + estimate.estimated_cost_usd
            if projected > safe_daily:
                return f"daily_budget_exceeded:{projected:.6f}>{safe_daily:.6f}"

        if profile.monthly_budget_usd is not None:
            safe_monthly = profile.monthly_budget_usd * profile.safety_margin
            projected = usage.spend_month_usd + usage.reserved_cost_usd + estimate.estimated_cost_usd
            if projected > safe_monthly:
                return f"monthly_budget_exceeded:{projected:.6f}>{safe_monthly:.6f}"

        return None

    def _check_minute_limits(
        self, profile: AccountProfile, estimate: TokenEstimate, usage: UsageSnapshot, now_epoch: float
    ) -> tuple[bool, float, str]:
        rem_rpm = self._effective_remaining(
            limit=profile.rpm, safety_margin=profile.safety_margin,
            used=usage.requests_last_minute, reserved=usage.reserved_requests_minute,
            header_remaining=usage.header_remaining_rpm,
        )
        rpm_blocked = rem_rpm is not None and rem_rpm < 1

        rem_tpm = self._effective_remaining(
            limit=profile.tpm, safety_margin=profile.safety_margin,
            used=usage.tokens_last_minute, reserved=usage.reserved_tokens_minute,
            header_remaining=usage.header_remaining_tpm,
        )
        tpm_blocked = rem_tpm is not None and rem_tpm < estimate.worst_case_total_tokens

        if not rpm_blocked and not tpm_blocked:
            return False, 0.0, ""

        reason = "rpm_saturated" if rpm_blocked else "tpm_saturated"
        if usage.header_reset_at_epoch is not None and usage.header_reset_at_epoch > now_epoch:
            wait_sec = usage.header_reset_at_epoch - now_epoch
        elif usage.oldest_minute_event_epoch is not None:
            wait_sec = (usage.oldest_minute_event_epoch + 60.0) - now_epoch
        else:
            wait_sec = 60.0
        return True, max(0.5, wait_sec), reason

    def _lower_thinking_levels(self, current: ThinkingLevel) -> list[ThinkingLevel]:
        order = self.config.thinking_fallback_order
        if current not in order:
            return []
        idx = order.index(current)
        return list(order[idx + 1 :])

    def _try_downgrade_for_cost(
        self,
        profile: AccountProfile,
        spec: CallSpec,
        usage: UsageSnapshot,
    ) -> tuple[ThinkingLevel, TokenEstimate] | None:
        if (
            not self.config.enable_thinking_downgrade
            or not spec.allow_downgrade
            or not profile.supports_thinking
            or spec.thinking_level == "NONE"
        ):
            return None

        for level in self._lower_thinking_levels(spec.thinking_level):
            candidate_spec = replace(spec, thinking_level=level)
            est = self._estimate_for(profile, candidate_spec)
            if est.worst_case_total_tokens > profile.context_window:
                continue
            if spec.max_cost_usd is not None and est.estimated_cost_usd > spec.max_cost_usd:
                continue
            if self._check_daily_and_budget(profile, est, usage) is not None:
                continue
            return level, est
        return None

    def _finalize_allow(
        self,
        *,
        action: RoutingAction,
        profile: AccountProfile,
        estimate: TokenEstimate,
        thinking_level: ThinkingLevel,
        now: datetime,
        reason: str,
        rejected: list[tuple[str, str]],
    ) -> RoutingDecision:
        reservation_id: str | None = None
        if self.config.reserve_on_allow:
            reservation_id = self.ledger.reserve(
                profile,
                estimate,
                ttl_sec=self.config.reservation_ttl_sec,
                now_utc=now,
            )
        self._pacer.mark_dispatched(now)
        return RoutingDecision(
            action=action,
            profile=profile,
            estimate=estimate,
            wait_seconds=0.0,
            effective_thinking_level=thinking_level,
            reservation_id=reservation_id,
            reason=reason,
            rejected_profiles=tuple(rejected),
        )

    def _build_wait_decision(
        self,
        candidate: _WaitCandidate,
        rejected: list[tuple[str, str]],
    ) -> RoutingDecision:
        return RoutingDecision(
            action=RoutingAction.WAIT,
            profile=candidate.profile,
            estimate=candidate.estimate,
            wait_seconds=round(candidate.wait_seconds, 3),
            effective_thinking_level=candidate.thinking_level,
            reason=f"{candidate.reason}; wait {candidate.wait_seconds:.1f}s",
            rejected_profiles=tuple(rejected),
        )

    def plan_call(self, spec: CallSpec) -> RoutingDecision:
        """Select an eligible profile before any network call (zero I/O to providers)."""
        with self._lock:
            now = self._now()
            now_epoch = now.timestamp()
            pacer_wait = self._pacer.wait_seconds(now)
            if pacer_wait > 0.0:
                return RoutingDecision(
                    action=RoutingAction.WAIT,
                    wait_seconds=pacer_wait,
                    reason="quota_pacer: min_interval_seconds not elapsed",
                )
            rejected: list[tuple[str, str]] = []
            wait_candidates: list[_WaitCandidate] = []
            batch_profile: AccountProfile | None = None
            first_tier_wait: _WaitCandidate | None = None
            modality: Modality = (
                "multimodal"
                if (spec.requires_vision or spec.requires_video or bool(spec.media_items))
                else "text"
            )
            enabled_profiles = sorted(
                (p for p in self._profiles if p.enabled),
                key=lambda p: (p.priority_for(modality), p.profile_id),
            )
            preferred_profile_id = enabled_profiles[0].profile_id if enabled_profiles else None

            for profile in enabled_profiles:
                # If policy is same_tier_fallback_then_wait and we crossed into a different tier,
                # prefer waiting on the earlier tier if wait_seconds <= max_wait_seconds.
                if (
                    self.config.rate_limit_policy == "same_tier_fallback_then_wait"
                    and first_tier_wait is not None
                    and profile.tier != first_tier_wait.profile.tier
                    and first_tier_wait.wait_seconds <= self.config.max_wait_seconds
                ):
                    return self._build_wait_decision(first_tier_wait, rejected)

                cap_err = self._check_capabilities(profile, spec)
                if cap_err is not None:
                    rejected.append((profile.profile_id, cap_err))
                    continue

                if not self.circuit_breaker.is_available(profile.profile_id):
                    status = self.circuit_breaker.get_status(profile.profile_id)
                    rejected.append((profile.profile_id, f"breaker_open:{status.reason}"))
                    continue

                effective_level: ThinkingLevel = spec.thinking_level
                estimate = self._estimate_for(profile, spec)

                if estimate.worst_case_total_tokens > profile.context_window:
                    rejected.append(
                        (
                            profile.profile_id,
                            f"context_window_exceeded:{estimate.worst_case_total_tokens}>{profile.context_window}",
                        )
                    )
                    continue

                if batch_profile is None and profile.supports_batch_api:
                    batch_profile = profile

                usage = self.ledger.get_usage(profile, now_utc=now)

                downgraded = False
                cost_exceeded = (
                    spec.max_cost_usd is not None and estimate.estimated_cost_usd > spec.max_cost_usd
                )
                budget_err = self._check_daily_and_budget(profile, estimate, usage)

                if cost_exceeded or budget_err is not None:
                    dg = self._try_downgrade_for_cost(profile, spec, usage)
                    if dg is not None:
                        effective_level, estimate = dg
                        downgraded = True
                    else:
                        reason = (
                            f"max_cost_exceeded:{estimate.estimated_cost_usd:.6f}>{spec.max_cost_usd:.6f}"
                            if cost_exceeded and spec.max_cost_usd is not None
                            else (budget_err or "budget_exceeded")
                        )
                        rejected.append((profile.profile_id, reason))
                        continue

                minute_blocked, wait_sec, minute_reason = self._check_minute_limits(
                    profile, estimate, usage, now_epoch
                )
                if minute_blocked:
                    cand = _WaitCandidate(
                        profile=profile,
                        estimate=estimate,
                        wait_seconds=wait_sec,
                        thinking_level=effective_level,
                        reason=minute_reason,
                    )
                    rejected.append((profile.profile_id, f"{minute_reason}:wait={wait_sec:.1f}s"))
                    wait_candidates.append(cand)

                    if (
                        self.config.rate_limit_policy == "wait"
                        and wait_sec <= self.config.max_wait_seconds
                    ):
                        return self._build_wait_decision(cand, rejected)

                    if (
                        self.config.rate_limit_policy == "same_tier_fallback_then_wait"
                        and first_tier_wait is None
                    ) or (
                        self.config.rate_limit_policy == "same_tier_fallback_then_wait"
                        and first_tier_wait is not None
                        and profile.tier == first_tier_wait.profile.tier
                        and wait_sec < first_tier_wait.wait_seconds
                    ):
                        first_tier_wait = cand
                    continue

                if downgraded:
                    action = RoutingAction.DOWNGRADE
                    reason = (
                        f"Downgraded thinking_level {spec.thinking_level}->{effective_level} "
                        f"on {profile.profile_id} to stay within cost/budget limit"
                    )
                elif profile.profile_id != preferred_profile_id:
                    action = RoutingAction.FALLBACK
                    reason = f"Selected fallback profile {profile.profile_id} ({profile.tier})"
                else:
                    action = RoutingAction.ALLOW
                    reason = f"Admitted on preferred profile {profile.profile_id}"

                return self._finalize_allow(
                    action=action,
                    profile=profile,
                    estimate=estimate,
                    thinking_level=effective_level,
                    now=now,
                    reason=reason,
                    rejected=rejected,
                )

            # No profile was immediately available.
            viable_waits = [
                c for c in wait_candidates if c.wait_seconds <= self.config.max_wait_seconds
            ]
            if viable_waits:
                best_wait = min(viable_waits, key=lambda c: c.wait_seconds)
                return self._build_wait_decision(best_wait, rejected)

            if spec.allow_batch_defer and batch_profile is not None:
                return RoutingDecision(
                    action=RoutingAction.DEFER_BATCH,
                    profile=batch_profile,
                    reason="No synchronous profile within cost/quota limits; defer to batch API",
                    rejected_profiles=tuple(rejected),
                )

            return RoutingDecision(
                action=RoutingAction.DENY,
                reason="No eligible profile available within capability, quota, or cost constraints",
                rejected_profiles=tuple(rejected),
            )

    def record_outcome(
        self,
        profile_id: str,
        spec: CallSpec,
        estimate: TokenEstimate,
        usage: ActualUsage,
        *,
        rate_limits: RateLimitSnapshot | None = None,
        reservation_id: str | None = None,
        effective_thinking_level: ThinkingLevel | None = None,
    ) -> None:
        """Persist actual usage, update calibration, reconcile headers, and close breaker."""
        profile = self._profile_map.get(profile_id)
        if profile is None:
            raise KeyError(f"Unknown profile_id: {profile_id!r}")
        recorded_spec = (
            replace(spec, thinking_level=effective_thinking_level)
            if (
                effective_thinking_level is not None
                and effective_thinking_level != spec.thinking_level
            )
            else spec
        )
        self.ledger.record_call(
            profile,
            recorded_spec,
            estimate,
            usage,
            rate_limits=rate_limits,
            reservation_id=reservation_id,
        )
        self.circuit_breaker.record_success(profile_id)

    def record_error(
        self,
        profile_id: str,
        error: ProviderError,
        *,
        reservation_id: str | None = None,
    ) -> BreakerStatus:
        """Release any in-flight reservation, reconcile headers, and update CircuitBreaker."""
        if reservation_id:
            self.ledger.release_reservation(reservation_id)
        profile = self._profile_map.get(profile_id)
        if profile is None:
            raise KeyError(f"Unknown profile_id: {profile_id!r}")
        if error.rate_limits is not None:
            self.ledger.reconcile_headers(profile, error.rate_limits, now_utc=self._now())
        if error.kind == ErrorKind.MODEL_NOT_FOUND:
            self._pacer.rollback()
        status = self.circuit_breaker.record_error(profile, error)
        gid = profile.quota_group_id
        if error.kind == ErrorKind.FATAL_SPEND_CAP:
            for sib in self._profiles:
                if sib.profile_id == profile.profile_id:
                    continue
                same_acct = sib.provider == profile.provider and sib.account_id == profile.account_id
                same_grp = bool(gid) and sib.quota_group_id == gid
                if same_acct or same_grp:
                    self.circuit_breaker.record_error(sib, error)
        elif error.kind == ErrorKind.FATAL_QUOTA_DAILY and self.config.propagate_group_daily_quota and gid:
            for sib in self._profiles:
                if sib.profile_id != profile.profile_id and sib.quota_group_id == gid:
                    self.circuit_breaker.record_error(sib, error)
        return status
