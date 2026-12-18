"""agentkit.evals: DualLayerEvaluator, event-sourced UsageReport, and Markdown renderers."""

from .evaluator import DualLayerEvaluator
from .models import (
    CaseEvaluation,
    CheckResult,
    EvalCase,
    EvalSummary,
    JudgeFailPolicy,
    JudgeResult,
    ModelUsageStats,
    UsageReport,
    Verdict,
)
from .protocols import DeterministicCheck, RubricJudge
from .reports import render_evaluation_markdown, render_usage_report_markdown
from .usage_report import UsageReportBuilder

__all__ = [
    "CaseEvaluation",
    "CheckResult",
    "DeterministicCheck",
    "DualLayerEvaluator",
    "EvalCase",
    "EvalSummary",
    "JudgeFailPolicy",
    "JudgeResult",
    "ModelUsageStats",
    "RubricJudge",
    "UsageReport",
    "UsageReportBuilder",
    "Verdict",
    "render_evaluation_markdown",
    "render_usage_report_markdown",
]
