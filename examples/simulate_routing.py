"""Zero-token end-to-end simulation composing budget, structured, batch, and evals."""

from __future__ import annotations

import json
import sys
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Allow running directly without editable install.
_REPO_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_REPO_SRC) not in sys.path:
    sys.path.insert(0, str(_REPO_SRC))

from agentkit.batch import (
    BatchConfig,
    BatchItem,
    BatchRunner,
    FileTraceStore,
    RunFingerprint,
    SQLiteCheckpointStore,
    TraceRecorder,
    hash_text,
)
from agentkit.budget import (
    AccountProfile,
    ActualUsage,
    BudgetRouter,
    CallSpec,
    CircuitState,
    DefaultTokenEstimator,
    ErrorKind,
    ProviderError,
    RouterConfig,
    SQLiteQuotaLedger,
    compute_cost_usd,
)
from agentkit.evals import UsageReportBuilder, render_usage_report_markdown
from agentkit.structured import (
    RepairConfig,
    RepairResponse,
    StructuredPipeline,
    VerificationResult,
    apply_defaults,
    chain_normalizers,
    coerce_list_fields,
    strip_strings,
)


class _SimVerifier:
    def verify(self, payload: Mapping[str, Any]) -> VerificationResult:
        errors: list[str] = []
        if not isinstance(payload.get("tags"), list) or not payload["tags"]:
            errors.append("tags must be a non-empty list")
        if not isinstance(payload.get("status"), str) or not payload["status"]:
            errors.append("status must be a non-empty string")
        return VerificationResult(passed=not errors, errors=tuple(errors))


class _SimRepairClient:
    def repair(self, prompt: str, *, thinking_level: str = "LOW") -> RepairResponse:
        fixed = json.dumps({"tags": ["repaired"], "status": "ok"})
        return RepairResponse(
            text=fixed,
            model="paid-flash",
            input_tokens=60,
            output_tokens=20,
            thinking_tokens=10,
            latency_ms=95,
        )


class _FakeClock:
    def __init__(self, start: datetime) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


def _build_profiles() -> list[AccountProfile]:
    return [
        AccountProfile(
            profile_id="free-1",
            provider="gemini",
            account_id="acct-free",
            model="gemini-free",
            tier="free",
            priority=0,
            rpm=10,
            rpd=2,
            safety_margin=1.0,
            quota_reset_tz="America/Los_Angeles",
        ),
        AccountProfile(
            profile_id="paid-A-flash",
            provider="gemini",
            account_id="acct-A",
            model="paid-flash",
            tier="paid",
            priority=1,
            rpm=60,
            rpd=10_000,
            safety_margin=1.0,
            input_cost_per_1m=0.30,
            output_cost_per_1m=2.50,
            supports_thinking=True,
        ),
        AccountProfile(
            profile_id="paid-A-pro",
            provider="gemini",
            account_id="acct-A",
            model="paid-pro",
            tier="paid",
            priority=2,
            rpm=60,
            rpd=10_000,
            safety_margin=1.0,
            input_cost_per_1m=1.25,
            output_cost_per_1m=10.00,
            supports_thinking=True,
        ),
        AccountProfile(
            profile_id="paid-B-flash",
            provider="gemini",
            account_id="acct-B",
            model="paid-flash",
            tier="paid",
            priority=3,
            rpm=60,
            rpd=10_000,
            safety_margin=1.0,
            input_cost_per_1m=0.30,
            output_cost_per_1m=2.50,
            supports_thinking=True,
        ),
    ]


def main() -> int:
    clock = _FakeClock(datetime(2026, 6, 15, 16, 0, tzinfo=UTC))
    profiles = _build_profiles()
    normalizer = chain_normalizers(
        strip_strings,
        lambda p: coerce_list_fields(p, ("tags",)),
        lambda p: apply_defaults(p, {"status": "ok"}),
    )
    pipeline = StructuredPipeline(
        verifier=_SimVerifier(),
        normalizer=normalizer,
        repair_client=_SimRepairClient(),
        repair_config=RepairConfig(max_attempts=1, thinking_level="LOW"),
    )
    items = [
        BatchItem("c1", '{"tags": "  alpha  ", "status": null}', cache_key="grp-A"),
        BatchItem("c2", '{"tags": "beta", "status": "ok"}', cache_key="grp-B"),
        BatchItem("c3", '{"tags": "gamma"}', cache_key="grp-A"),
        BatchItem("c4", '{"tags": [], "status": "ok"}', cache_key="grp-A"),  # triggers repair
        BatchItem("c5", '{"tags": "delta", "status": "ok"}', cache_key="grp-B"),
        BatchItem("c6", '{"tags": "epsilon", "status": "ok"}', cache_key=None),
    ]
    spend_cap_injected = False
    routing_log: list[str] = []

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ledger = SQLiteQuotaLedger(root / "ledger.sqlite")
        ckpt = SQLiteCheckpointStore(root / "ckpt.sqlite")
        traces = FileTraceStore(root / "traces")
        router = BudgetRouter(
            profiles,
            ledger,
            estimator=DefaultTokenEstimator(use_tiktoken=False, min_calibration_samples=2),
            config=RouterConfig(rate_limit_policy="fallback"),
            clock=clock,
        )

        def process_item(item: BatchItem[str], recorder: TraceRecorder) -> Mapping[str, Any]:
            nonlocal spend_cap_injected
            clock.advance(1.0)
            spec = CallSpec(task_type="classify", prompt_text=item.payload * 4)
            decision = router.plan_call(spec)
            assert decision.profile is not None and decision.estimate is not None
            profile = decision.profile
            estimate = decision.estimate
            routing_log.append(f"{item.item_id}: {decision.action.value} -> {profile.profile_id}")

            # Simulate FATAL_SPEND_CAP on paid-A-flash to demonstrate sibling propagation.
            if profile.profile_id == "paid-A-flash" and not spend_cap_injected:
                spend_cap_injected = True
                err = ProviderError(
                    kind=ErrorKind.FATAL_SPEND_CAP,
                    message="Simulated monthly spend cap on acct-A",
                    status_code=429,
                )
                router.record_error(
                    profile.profile_id,
                    err,
                    reservation_id=decision.reservation_id,
                )
                recorder.record_error(message=err.message, name="spend_cap")
                decision = router.plan_call(spec)
                assert decision.profile is not None and decision.estimate is not None
                profile = decision.profile
                estimate = decision.estimate
                routing_log.append(
                    f"{item.item_id} (rerouted): {decision.action.value} -> {profile.profile_id}"
                )

            actual_in = max(1, round(estimate.raw_total_input_tokens * 1.8))
            actual_out = 45
            actual_cost = compute_cost_usd(
                profile,
                input_tokens=actual_in,
                output_tokens=actual_out,
            )
            usage = ActualUsage(
                input_tokens=actual_in,
                output_tokens=actual_out,
                cost_usd=actual_cost,
                latency_ms=110,
                timestamp_utc=clock(),
            )
            router.record_outcome(
                profile.profile_id,
                spec,
                estimate,
                usage,
                reservation_id=decision.reservation_id,
            )
            recorder.record_llm_call(
                name="classify",
                model=profile.model,
                input_tokens=actual_in,
                output_tokens=actual_out,
                cost_usd=actual_cost,
                latency_ms=110,
            )

            res = pipeline.run(item.payload)
            for att in res.repair_attempts:
                recorder.record_repair(
                    model=att.model,
                    input_tokens=att.input_tokens,
                    output_tokens=att.output_tokens,
                    thinking_tokens=att.thinking_tokens,
                    latency_ms=att.latency_ms,
                )
            assert res.succeeded and res.payload is not None
            return res.payload

        try:
            fp = RunFingerprint(
                mode="simulation",
                model="multi-profile",
                prompt_hash=hash_text("classify-v1"),
                schema_version="v1",
            )
            batch_result = BatchRunner(
                processor=process_item,
                checkpoint_store=ckpt,
                trace_store=traces,
                config=BatchConfig(concurrency=1, group_by_cache_key=True),
                clock=clock,
            ).run(items, fingerprint=fp)

            report = UsageReportBuilder.from_trace_dir(root / "traces", clock=clock)
            pro_state = router.circuit_breaker.get_status("paid-A-pro").state
            cal = ledger.get_calibration("gemini", "paid-flash", "classify", "NONE")

            print("=== Routing Trace ===")
            for line in routing_log:
                print(f"  {line}")
            print(f"\nBatch: {batch_result.succeeded_count}/{batch_result.total_items} succeeded")
            print(
                f"Sibling paid-A-pro breaker after acct-A spend cap: {pro_state.value} "
                f"(expected {CircuitState.OPEN.value})"
            )
            if cal is not None:
                print(
                    f"Calibration (paid-flash/classify): samples={cal.sample_count}, "
                    f"input_ratio_ewma={cal.input_ratio_ewma:.3f}"
                )
            print()
            print(render_usage_report_markdown(report, title="Usage Report"))
        finally:
            ckpt.close()
            ledger.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
