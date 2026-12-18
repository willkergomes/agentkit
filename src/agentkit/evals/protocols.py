"""PEP 544 Protocol interfaces for strict module isolation in agentkit.evals."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from .models import CheckResult, EvalCase, JudgeResult


@runtime_checkable
class DeterministicCheck(Protocol):
    """Layer 1 zero-token deterministic check contract."""

    name: str

    def check(self, case: EvalCase) -> CheckResult:
        ...


@runtime_checkable
class RubricJudge(Protocol):
    """Layer 2 optional rubric or LLM-as-judge contract."""

    def judge(self, case: EvalCase, checks: tuple[CheckResult, ...]) -> JudgeResult:
        ...
