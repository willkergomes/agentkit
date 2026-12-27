"""Deterministic retry sampling policies for bounded LLM repair loops."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["RetrySamplingPolicy", "SamplingParams"]


@dataclass(frozen=True)
class SamplingParams:
    """Immutable sampling parameters applied to a single LLM invocation attempt."""

    temperature: float
    seed: int | None = None


@dataclass(frozen=True)
class RetrySamplingPolicy:
    """Deterministic temperature and seed progression across retry attempts."""

    base_temperature: float = 0.1
    temperature_step: float = 0.1
    max_temperature: float = 0.35
    base_seed: int | None = 42
    seed_step: int = 1

    def __post_init__(self) -> None:
        if not (0.0 <= self.base_temperature <= self.max_temperature):
            raise ValueError(
                "base_temperature must satisfy 0.0 <= base_temperature <= max_temperature, "
                f"got base_temperature={self.base_temperature}, max_temperature={self.max_temperature}"
            )
        if not (self.temperature_step >= 0.0):
            raise ValueError(
                f"temperature_step must be >= 0.0, got {self.temperature_step}"
            )

    def for_attempt(self, attempt_no: int) -> SamplingParams:
        """Return sampling parameters for 1-indexed ``attempt_no`` (clamped to >= 1)."""
        attempt = max(1, int(attempt_no))
        if attempt == 1:
            return SamplingParams(temperature=self.base_temperature, seed=self.base_seed)
        temp = round(
            min(
                self.max_temperature,
                self.base_temperature + self.temperature_step * (attempt - 1),
            ),
            4,
        )
        seed = None if self.base_seed is None else self.base_seed + self.seed_step * attempt
        return SamplingParams(temperature=temp, seed=seed)
