"""DualLayerEvaluator: Layer 1 deterministic checks + optional Layer 2 rubric judge."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from .models import (
    CaseEvaluation,
    CheckResult,
    EvalCase,
    EvalSummary,
    JudgeFailPolicy,
    JudgeResult,
    Verdict,
)
from .protocols import DeterministicCheck, RubricJudge

CheckFn = Callable[[EvalCase], CheckResult]
JudgeFn = Callable[[EvalCase, tuple[CheckResult, ...]], JudgeResult]


class DualLayerEvaluator:
    """Evaluates cases using zero-token deterministic checks plus an optional judge."""

    def __init__(
        self,
        *,
        checks: Sequence[DeterministicCheck | CheckFn],
        judge: RubricJudge | JudgeFn | None = None,
        judge_fail_policy: JudgeFailPolicy = "downgrade_to_warn",
        run_judge_on_layer1_fail: bool = False,
    ) -> None:
        self.checks = tuple(checks)
        self.judge = judge
        self.judge_fail_policy = judge_fail_policy
        self.run_judge_on_layer1_fail = run_judge_on_layer1_fail

    @staticmethod
    def _run_check(check_obj: DeterministicCheck | CheckFn, case: EvalCase) -> CheckResult:
        if isinstance(check_obj, DeterministicCheck):
            return check_obj.check(case)
        return check_obj(case)

    @staticmethod
    def _run_judge(
        judge_obj: RubricJudge | JudgeFn,
        case: EvalCase,
        checks: tuple[CheckResult, ...],
    ) -> JudgeResult:
        if isinstance(judge_obj, RubricJudge):
            return judge_obj.judge(case, checks)
        return judge_obj(case, checks)

    def evaluate_case(self, case: EvalCase) -> CaseEvaluation:
        if case.output_data is None:
            return CaseEvaluation(
                case_id=case.case_id,
                overall_verdict="FAIL",
                checks=(),
                judge=None,
                errors=("Missing output_data",),
                warnings=(),
                summary="Missing output_data",
            )

        check_results: list[CheckResult] = []
        errors: list[str] = []
        warnings: list[str] = []

        for chk in self.checks:
            res = self._run_check(chk, case)
            check_results.append(res)
            errors.extend(res.errors)
            warnings.extend(res.warnings)

        if any(r.verdict == "FAIL" for r in check_results):
            layer1_verdict: Verdict = "FAIL"
        elif any(r.verdict == "WARN" for r in check_results):
            layer1_verdict = "WARN"
        else:
            layer1_verdict = "PASS"

        checks_tuple = tuple(check_results)
        judge_result: JudgeResult | None = None
        judge_errored = False

        if self.judge is not None and (
            layer1_verdict != "FAIL" or self.run_judge_on_layer1_fail
        ):
            try:
                judge_result = self._run_judge(self.judge, case, checks_tuple)
            except Exception as exc:  # noqa: BLE001 — degrade gracefully on judge failures
                judge_errored = True
                warnings.append(f"Rubric judge skipped due to error: {exc}")

        if layer1_verdict == "FAIL":
            overall: Verdict = "FAIL"
        elif judge_result is not None and judge_result.verdict == "FAIL":
            overall = "FAIL" if self.judge_fail_policy == "fail" else "WARN"
        elif (
            layer1_verdict == "WARN"
            or (judge_result is not None and judge_result.verdict == "WARN")
            or judge_errored
        ):
            overall = "WARN"
        else:
            overall = "PASS"

        summary_parts = [f"L1={layer1_verdict}"]
        if judge_result is not None:
            summary_parts.append(f"L2={judge_result.verdict}")
            if judge_result.summary:
                summary_parts.append(judge_result.summary)
        elif judge_errored:
            summary_parts.append("L2=ERROR")

        return CaseEvaluation(
            case_id=case.case_id,
            overall_verdict=overall,
            checks=checks_tuple,
            judge=judge_result,
            errors=tuple(errors),
            warnings=tuple(warnings),
            summary="; ".join(summary_parts),
        )

    def evaluate_all(self, cases: Sequence[EvalCase]) -> EvalSummary:
        evaluations = tuple(self.evaluate_case(c) for c in cases)
        total = len(evaluations)
        pass_count = sum(1 for e in evaluations if e.overall_verdict == "PASS")
        warn_count = sum(1 for e in evaluations if e.overall_verdict == "WARN")
        fail_count = sum(1 for e in evaluations if e.overall_verdict == "FAIL")
        pass_rate = (pass_count / total) if total > 0 else 0.0

        by_check: dict[str, dict[str, int]] = {}
        for ev in evaluations:
            for chk in ev.checks:
                bucket = by_check.setdefault(chk.name, {"PASS": 0, "WARN": 0, "FAIL": 0})
                bucket[chk.verdict] += 1

        return EvalSummary(
            total_cases=total,
            pass_count=pass_count,
            warn_count=warn_count,
            fail_count=fail_count,
            pass_rate=pass_rate,
            by_check=by_check,
            evaluations=evaluations,
        )
