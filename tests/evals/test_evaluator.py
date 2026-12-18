"""Offline unit tests for DualLayerEvaluator."""

from __future__ import annotations

from agentkit.evals import (
    CheckResult,
    DeterministicCheck,
    DualLayerEvaluator,
    EvalCase,
    JudgeResult,
    RubricJudge,
)


class _RequiredKeyCheck:
    name = "required_key"

    def check(self, case: EvalCase) -> CheckResult:
        assert case.output_data is not None
        if "answer" in case.output_data:
            return CheckResult(name=self.name, verdict="PASS")
        return CheckResult(name=self.name, verdict="FAIL", errors=("missing 'answer'",))


class _RecordingJudge:
    def __init__(self, verdict: str = "PASS", raise_error: bool = False) -> None:
        self.verdict = verdict
        self.raise_error = raise_error
        self.calls: list[str] = []

    def judge(self, case: EvalCase, checks: tuple[CheckResult, ...]) -> JudgeResult:
        self.calls.append(case.case_id)
        if self.raise_error:
            raise RuntimeError("judge timeout")
        return JudgeResult(verdict=self.verdict, score=0.9, summary="rubric checked")  # type: ignore[arg-type]


def _warn_check(case: EvalCase) -> CheckResult:
    assert case.output_data is not None
    if case.output_data.get("short"):
        return CheckResult(name="length", verdict="WARN", warnings=("too short",))
    return CheckResult(name="length", verdict="PASS")


def test_missing_output_short_circuits_without_checks_or_judge() -> None:
    judge = _RecordingJudge()
    called: list[str] = []

    def track_check(case: EvalCase) -> CheckResult:
        called.append(case.case_id)
        return CheckResult(name="track", verdict="PASS")

    ev = DualLayerEvaluator(checks=[track_check], judge=judge).evaluate_case(
        EvalCase(case_id="c-missing", input_data={}, output_data=None)
    )
    assert ev.overall_verdict == "FAIL"
    assert ev.errors == ("Missing output_data",)
    assert ev.checks == ()
    assert called == []
    assert judge.calls == []


def test_layer1_summary_by_check_and_protocol_conformance() -> None:
    req = _RequiredKeyCheck()
    judge = _RecordingJudge(verdict="PASS")
    assert isinstance(req, DeterministicCheck)
    assert isinstance(judge, RubricJudge)

    evaluator = DualLayerEvaluator(checks=[req, _warn_check], judge=judge)
    summary = evaluator.evaluate_all(
        [
            EvalCase("c1", {}, {"answer": "ok"}),
            EvalCase("c2", {}, {"answer": "ok", "short": True}),
            EvalCase("c3", {}, {}),
        ]
    )
    assert summary.total_cases == 3
    assert summary.pass_count == 1
    assert summary.warn_count == 1
    assert summary.fail_count == 1
    assert summary.pass_rate == 1 / 3
    assert summary.by_check == {
        "required_key": {"PASS": 2, "WARN": 0, "FAIL": 1},
        "length": {"PASS": 2, "WARN": 1, "FAIL": 0},
    }
    # run_judge_on_layer1_fail=False skips c3.
    assert judge.calls == ["c1", "c2"]


def test_run_judge_on_layer1_fail_and_judge_fail_policies() -> None:
    req = _RequiredKeyCheck()

    # run_judge_on_layer1_fail=True calls judge even on FAIL, overall remains FAIL.
    j_fail_l1 = _RecordingJudge(verdict="PASS")
    ev_l1 = DualLayerEvaluator(
        checks=[req],
        judge=j_fail_l1,
        run_judge_on_layer1_fail=True,
    ).evaluate_case(EvalCase("bad", {}, {}))
    assert ev_l1.overall_verdict == "FAIL"
    assert j_fail_l1.calls == ["bad"]

    # judge_fail_policy="downgrade_to_warn" turns judge FAIL on L1 PASS into WARN.
    ev_warn = DualLayerEvaluator(
        checks=[req],
        judge=lambda c, ch: JudgeResult(verdict="FAIL", summary="tone"),
        judge_fail_policy="downgrade_to_warn",
    ).evaluate_case(EvalCase("c1", {}, {"answer": "ok"}))
    assert ev_warn.overall_verdict == "WARN"

    # judge_fail_policy="fail" turns judge FAIL on L1 PASS into FAIL.
    ev_hard = DualLayerEvaluator(
        checks=[req],
        judge=_RecordingJudge(verdict="FAIL"),
        judge_fail_policy="fail",
    ).evaluate_case(EvalCase("c1", {}, {"answer": "ok"}))
    assert ev_hard.overall_verdict == "FAIL"


def test_judge_exception_degrades_gracefully_to_warn() -> None:
    evaluator = DualLayerEvaluator(
        checks=[_RequiredKeyCheck()],
        judge=_RecordingJudge(raise_error=True),
    )
    summary = evaluator.evaluate_all([EvalCase("c1", {}, {"answer": "ok"})])
    ev = summary.evaluations[0]
    assert ev.overall_verdict == "WARN"
    assert ev.judge is None
    assert any("judge timeout" in w for w in ev.warnings)
