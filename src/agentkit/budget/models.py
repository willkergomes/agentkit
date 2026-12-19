"""Domain-agnostic data models, enums, and error taxonomy for agentkit.budget."""

from __future__ import annotations

import base64
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

Tier = Literal["free", "paid"]
ThinkingLevel = Literal["NONE", "LOW", "MEDIUM", "HIGH"]
DailyWindowMode = Literal["rolling_24h", "calendar_day"]
RateLimitPolicy = Literal["same_tier_fallback_then_wait", "wait", "fallback"]
HeaderMode = Literal["conservative", "authoritative", "ignore"]
MediaKind = Literal["image", "video", "audio", "document"]
Modality = Literal["text", "multimodal"]


class ErrorKind(StrEnum):
    """Canonical classification of LLM provider failures."""

    TRANSIENT_RATE_LIMIT = "transient_rate_limit"  # RPM/TPM 429
    FATAL_QUOTA_DAILY = "fatal_quota_daily"        # Free-tier RPD/TPD exhausted
    FATAL_SPEND_CAP = "fatal_spend_cap"            # Monthly/project spend cap 429
    AUTH_ERROR = "auth_error"                      # 401/403
    MODEL_NOT_FOUND = "model_not_found"            # 404 retired/unknown model
    INVALID_REQUEST = "invalid_request"            # 4xx client error (bad schema/payload)
    PROVIDER_5XX = "provider_5xx"                  # 500/502/503/504
    NETWORK = "network"                            # Timeout, DNS, connection reset


class RoutingAction(StrEnum):
    """Pre-flight admission control decision emitted by BudgetRouter."""

    ALLOW = "allow"
    WAIT = "wait"
    FALLBACK = "fallback"
    DOWNGRADE = "downgrade"
    DEFER_BATCH = "defer_batch"
    DENY = "deny"
    DENY_ACTOR_QUOTA = "deny_actor_quota"


class CircuitState(StrEnum):
    """Per-profile circuit breaker state."""

    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass(frozen=True)
class AccountProfile:
    """Configuration for a single (provider, account, model, tier) execution target."""

    profile_id: str
    provider: str
    account_id: str
    model: str
    tier: Tier
    priority: int = 0  # Lower = preferred

    # Limits (None = unbounded)
    context_window: int = 128_000
    max_output_tokens: int = 8_192
    rpm: int | None = None
    tpm: int | None = None
    rpd: int | None = None
    tpd: int | None = None
    daily_budget_usd: float | None = None
    monthly_budget_usd: float | None = None
    safety_margin: float = 0.85

    # Pricing (USD per 1M tokens)
    input_cost_per_1m: float = 0.0
    output_cost_per_1m: float = 0.0
    cached_input_cost_per_1m: float = 0.0
    thinking_cost_per_1m: float | None = None  # None -> defaults to output_cost_per_1m

    # Capabilities
    supports_vision: bool = False
    supports_video: bool = False
    supports_thinking: bool = False
    supports_batch_api: bool = False

    # Quota reset window configuration
    quota_reset_tz: str = "UTC"
    daily_window_mode: DailyWindowMode = "calendar_day"
    modality_priorities: Mapping[Modality, int] = field(default_factory=dict)
    quota_group_id: str | None = None
    enabled: bool = True

    def priority_for(self, modality: Modality) -> int:
        return self.modality_priorities.get(modality, self.priority)

    def __post_init__(self) -> None:
        if not (0.0 < self.safety_margin <= 1.0):
            raise ValueError(f"safety_margin must be in (0.0, 1.0], got {self.safety_margin}")
        if self.context_window <= 0:
            raise ValueError(f"context_window must be positive, got {self.context_window}")
        if self.max_output_tokens <= 0:
            raise ValueError(f"max_output_tokens must be positive, got {self.max_output_tokens}")

    @property
    def effective_thinking_cost_per_1m(self) -> float:
        return (
            self.output_cost_per_1m
            if self.thinking_cost_per_1m is None
            else self.thinking_cost_per_1m
        )


@dataclass(frozen=True)
class MediaItem:
    """Descriptor for multimodal inputs used during pre-flight token estimation and REST calls."""

    kind: MediaKind
    mime_type: str = "application/octet-stream"
    width: int | None = None
    height: int | None = None
    duration_sec: float | None = None
    fps: float = 1.0
    size_bytes: int | None = None
    data_bytes: bytes | None = None
    inline_b64: str | None = None

    def to_base64(self) -> str | None:
        if self.inline_b64 is not None:
            return self.inline_b64
        if self.data_bytes is not None:
            return base64.b64encode(self.data_bytes).decode("ascii")
        return None

    def encoded_size_bytes(self) -> int:
        if self.data_bytes is not None:
            return len(self.data_bytes)
        if self.inline_b64 is not None:
            stripped = self.inline_b64.strip().rstrip("=")
            return (len(stripped) * 3) // 4
        return self.size_bytes or 0


@dataclass(frozen=True)
class CallSpec:
    """Domain-agnostic description of a planned LLM call."""

    task_type: str
    system_text: str = ""
    prompt_text: str = ""
    media_items: tuple[MediaItem, ...] = ()
    cache_prefix_chars: int = 0
    expected_output_tokens: int | None = None
    thinking_level: ThinkingLevel = "NONE"
    requires_vision: bool = False
    requires_video: bool = False
    max_cost_usd: float | None = None
    allow_batch_defer: bool = False
    allow_downgrade: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class TokenEstimate:
    """Pre-flight token and worst-case cost estimate."""

    input_tokens: int
    cached_input_tokens: int
    output_tokens_p50: int
    output_tokens_p90: int
    thinking_tokens_p90: int
    estimated_cost_usd: float
    calibration_samples: int
    estimation_method: str
    raw_input_tokens: int | None = None
    raw_cached_input_tokens: int | None = None

    @property
    def total_input_tokens(self) -> int:
        return self.input_tokens + self.cached_input_tokens

    @property
    def raw_total_input_tokens(self) -> int:
        if self.raw_input_tokens is not None or self.raw_cached_input_tokens is not None:
            return (self.raw_input_tokens or 0) + (self.raw_cached_input_tokens or 0)
        return self.total_input_tokens

    @property
    def worst_case_total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.cached_input_tokens
            + self.output_tokens_p90
            + self.thinking_tokens_p90
        )


@dataclass(frozen=True)
class RateLimitSnapshot:
    """Normalized rate-limit metadata extracted from provider HTTP headers."""

    remaining_requests_minute: int | None = None
    remaining_tokens_minute: int | None = None
    remaining_requests_day: int | None = None
    remaining_tokens_day: int | None = None
    retry_after_sec: float | None = None
    reset_at_utc: datetime | None = None
    raw_headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ActualUsage:
    """Actual token/cost/latency telemetry returned after a completed call."""

    input_tokens: int
    output_tokens: int
    cached_input_tokens: int = 0
    thinking_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    timestamp_utc: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.cached_input_tokens
            + self.output_tokens
            + self.thinking_tokens
        )


@dataclass(frozen=True)
class ProviderError:
    """Canonical representation of an HTTP/transport/provider error."""

    kind: ErrorKind
    message: str
    status_code: int | None = None
    retry_after_sec: float | None = None
    reset_at_utc: datetime | None = None
    provider_code: str | None = None
    rate_limits: RateLimitSnapshot | None = None


class ProviderCallError(RuntimeError):
    """Exception raised by LLMProvider implementations carrying a classified ProviderError."""

    def __init__(self, error: ProviderError) -> None:
        super().__init__(f"[{error.kind.value}] {error.message}")
        self.error = error


@dataclass(frozen=True)
class ProviderResponse:
    """Normalized response returned by LLMProvider.invoke()."""

    text: str
    usage: ActualUsage
    rate_limits: RateLimitSnapshot = field(default_factory=RateLimitSnapshot)
    function_calls: tuple[dict[str, Any], ...] = ()
    raw: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CalibrationStats:
    """Rolling estimated-vs-actual statistics used to self-calibrate future estimates."""

    provider: str
    model: str
    task_type: str
    thinking_level: ThinkingLevel
    sample_count: int
    input_ratio_ewma: float
    output_tokens_p50: int
    output_tokens_p90: int
    thinking_tokens_p50: int
    thinking_tokens_p90: int


@dataclass(frozen=True)
class UsageSnapshot:
    """Current sliding-window and budget consumption for an AccountProfile."""

    profile_id: str
    requests_last_minute: int
    tokens_last_minute: int
    requests_today: int
    tokens_today: int
    spend_today_usd: float
    spend_month_usd: float
    reserved_requests_minute: int = 0
    reserved_tokens_minute: int = 0
    reserved_cost_usd: float = 0.0
    oldest_minute_event_epoch: float | None = None
    header_remaining_rpm: int | None = None
    header_remaining_tpm: int | None = None
    header_remaining_rpd: int | None = None
    header_remaining_tpd: int | None = None
    header_reset_at_epoch: float | None = None


@dataclass(frozen=True)
class BreakerStatus:
    """Persisted circuit breaker state for a profile."""

    profile_id: str
    state: CircuitState
    failure_count: int = 0
    last_error_kind: ErrorKind | None = None
    opened_until_utc: datetime | None = None
    reason: str = ""


@dataclass(frozen=True)
class RoutingDecision:
    """Result of BudgetRouter.plan_call()."""

    action: RoutingAction
    profile: AccountProfile | None = None
    estimate: TokenEstimate | None = None
    wait_seconds: float = 0.0
    effective_thinking_level: ThinkingLevel | None = None
    reservation_id: str | None = None
    reason: str = ""
    rejected_profiles: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ActorUsageSnapshot:
    """Per-actor sliding-window and scoped quota consumption."""

    actor_id: str
    requests_last_minute: int
    text_requests_today: int
    multimodal_requests_today: int
    multimodal_requests_in_scope: int
    tokens_today: int
    spend_today_usd: float
    reserved_requests_minute: int = 0
    reserved_text_today: int = 0
    reserved_multimodal_today: int = 0
    reserved_multimodal_in_scope: int = 0
    reserved_tokens_today: int = 0
    reserved_cost_usd: float = 0.0
    oldest_minute_event_epoch: float | None = None


def compute_cost_usd(
    profile: AccountProfile,
    *,
    input_tokens: int,
    cached_input_tokens: int = 0,
    output_tokens: int = 0,
    thinking_tokens: int = 0,
) -> float:
    """Compute USD cost using the profile's per-1M-token pricing rates."""
    return (
        (max(0, input_tokens) / 1_000_000.0) * profile.input_cost_per_1m
        + (max(0, cached_input_tokens) / 1_000_000.0) * profile.cached_input_cost_per_1m
        + (max(0, output_tokens) / 1_000_000.0) * profile.output_cost_per_1m
        + (max(0, thinking_tokens) / 1_000_000.0) * profile.effective_thinking_cost_per_1m
    )
