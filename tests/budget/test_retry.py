"""Offline unit tests for RetrySamplingPolicy and SamplingParams."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from agentkit.budget import RetrySamplingPolicy, SamplingParams


def test_for_attempt_deterministic_and_progression_with_cap() -> None:
    policy = RetrySamplingPolicy(
        base_temperature=0.1,
        temperature_step=0.1,
        max_temperature=0.35,
        base_seed=42,
        seed_step=1,
    )

    assert policy.for_attempt(1) == SamplingParams(temperature=0.1, seed=42)
    assert policy.for_attempt(2) == SamplingParams(temperature=0.2, seed=44)
    assert policy.for_attempt(3) == SamplingParams(temperature=0.3, seed=45)
    assert policy.for_attempt(4) == SamplingParams(temperature=0.35, seed=46)
    assert policy.for_attempt(10) == SamplingParams(temperature=0.35, seed=52)


def test_for_attempt_clamps_non_positive_attempts_to_one() -> None:
    policy = RetrySamplingPolicy(base_temperature=0.05, base_seed=7, seed_step=3)
    assert policy.for_attempt(0) == SamplingParams(temperature=0.05, seed=7)
    assert policy.for_attempt(-5) == SamplingParams(temperature=0.05, seed=7)


def test_for_attempt_with_base_seed_none_and_custom_seed_step() -> None:
    no_seed = RetrySamplingPolicy(
        base_temperature=0.2,
        temperature_step=0.0,
        max_temperature=0.5,
        base_seed=None,
    )
    assert no_seed.for_attempt(1) == SamplingParams(temperature=0.2, seed=None)
    assert no_seed.for_attempt(3) == SamplingParams(temperature=0.2, seed=None)

    seeded = RetrySamplingPolicy(base_temperature=0.0, temperature_step=0.15, max_temperature=0.6, base_seed=10, seed_step=5)
    assert seeded.for_attempt(1) == SamplingParams(temperature=0.0, seed=10)
    assert seeded.for_attempt(2) == SamplingParams(temperature=0.15, seed=20)
    assert seeded.for_attempt(3) == SamplingParams(temperature=0.3, seed=25)


@pytest.mark.parametrize(
    ("kwargs"),
    [
        {"base_temperature": -0.1, "max_temperature": 0.5},
        {"base_temperature": 0.6, "max_temperature": 0.5},
        {"base_temperature": 0.1, "max_temperature": 0.5, "temperature_step": -0.05},
        {"base_temperature": float("nan"), "max_temperature": 0.5},
        {"base_temperature": 0.1, "max_temperature": 0.5, "temperature_step": float("nan")},
    ],
)
def test_invalid_policy_raises_value_error(kwargs: dict[str, float]) -> None:
    with pytest.raises(ValueError):
        RetrySamplingPolicy(**kwargs)


def test_sampling_params_and_policy_are_frozen() -> None:
    params = SamplingParams(temperature=0.2, seed=99)
    policy = RetrySamplingPolicy()
    with pytest.raises(FrozenInstanceError):
        params.temperature = 0.5  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        policy.base_temperature = 0.5  # type: ignore[misc]
