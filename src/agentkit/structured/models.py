"""Domain-agnostic data models for agentkit.structured."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

RepairStage = Literal["extract", "verify"]


class ExtractionError(ValueError):
    """Raised when structured JSON cannot be extracted from raw model text."""

    def __init__(self, reason: str, raw_excerpt: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.raw_excerpt = raw_excerpt


@dataclass(frozen=True)
class VerificationResult:
    """Result returned by a deterministic Verifier."""

    passed: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class RepairResponse:
    """Response and telemetry returned by a stateless RepairClient."""

    text: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_ms: int = 0
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RepairAttempt:
    """Telemetry record for a single stateless repair invocation."""

    attempt: int
    stage: RepairStage
    errors_sent: tuple[str, ...]
    thinking_level: str
    model: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_ms: int = 0
    succeeded: bool = False
    error: str | None = None


@dataclass(frozen=True)
class RepairConfig:
    """Configuration for stateless targeted repair loops."""

    max_attempts: int = 2
    thinking_level: str = "LOW"
    max_raw_excerpt_chars: int = 1_500
    prompt_template: str | None = None

    def __post_init__(self) -> None:
        if self.max_attempts < 0:
            raise ValueError(f"max_attempts must be >= 0, got {self.max_attempts}")
        if self.max_raw_excerpt_chars <= 0:
            raise ValueError(
                f"max_raw_excerpt_chars must be > 0, got {self.max_raw_excerpt_chars}"
            )


@dataclass(frozen=True)
class PipelineResult:
    """Final outcome of StructuredPipeline.run()."""

    payload: dict[str, Any] | None
    verification: VerificationResult
    repair_attempts: tuple[RepairAttempt, ...] = ()
    normalized: bool = False
    merged: bool = False
    extraction_error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.payload is not None and self.verification.passed
