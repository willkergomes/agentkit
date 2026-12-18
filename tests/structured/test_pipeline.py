"""Offline unit tests for StructuredPipeline and DefaultPayloadMerger."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentkit.structured import (
    DefaultPayloadMerger,
    RepairConfig,
    RepairResponse,
    StructuredPipeline,
    VerificationResult,
    apply_defaults,
    chain_normalizers,
    coerce_list_fields,
    strip_strings,
)


class _DictVerifier:
    def __init__(self, required_list: str = "tags", required_str: str = "status") -> None:
        self.required_list = required_list
        self.required_str = required_str

    def verify(self, payload: Mapping[str, Any]) -> VerificationResult:
        errors: list[str] = []
        if not isinstance(payload.get(self.required_list), list):
            errors.append(f"{self.required_list} must be a list")
        if not isinstance(payload.get(self.required_str), str) or not payload[self.required_str]:
            errors.append(f"{self.required_str} must be a non-empty string")
        return VerificationResult(passed=not errors, errors=tuple(errors))


class _FakeRepairClient:
    def __init__(self, responses: list[RepairResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def repair(self, prompt: str, *, thinking_level: str = "LOW") -> RepairResponse:
        self.calls.append((prompt, thinking_level))
        return self._responses.pop(0)


def test_zero_token_normalization_avoids_repair() -> None:
    normalizer = chain_normalizers(
        strip_strings,
        lambda p: coerce_list_fields(p, ("tags",)),
        lambda p: apply_defaults(p, {"status": "ok"}),
    )
    repair_client = _FakeRepairClient([])
    pipeline = StructuredPipeline(
        verifier=_DictVerifier(),
        normalizer=normalizer,
        repair_client=repair_client,
    )

    result = pipeline.run('{"tags": "  alpha  ", "status": null}')
    assert result.succeeded
    assert result.normalized is True
    assert result.payload == {"tags": ["alpha"], "status": "ok"}
    assert result.repair_attempts == ()
    assert repair_client.calls == []


def test_protected_deterministic_merge_prevents_overwrite() -> None:
    merger = DefaultPayloadMerger(deep=True)
    pipeline = StructuredPipeline(
        verifier=_DictVerifier(),
        merger=merger,
    )
    base = {"case_id": "C-1", "total": 100.0, "meta": {"a": 1, "b": 2}}
    raw_delta = '{"case_id": "EVIL", "total": 999.0, "tags": ["ok"], "status": "done", "meta": {"b": 99}}'

    result = pipeline.run(
        raw_delta,
        base_payload=base,
        protected_keys=("case_id", "total"),
    )
    assert result.succeeded
    assert result.merged is True
    assert result.payload == {
        "case_id": "C-1",
        "total": 100.0,
        "tags": ["ok"],
        "status": "done",
        "meta": {"a": 1, "b": 99},
    }
    assert base["meta"]["b"] == 2


def test_stateless_targeted_repair_recovers_and_records_telemetry() -> None:
    repair_client = _FakeRepairClient(
        [
            RepairResponse(
                text='{"tags": ["fixed"], "status": "ok"}',
                model="gemini-fast",
                input_tokens=45,
                output_tokens=15,
                thinking_tokens=10,
                latency_ms=120,
            )
        ]
    )
    pipeline = StructuredPipeline(
        verifier=_DictVerifier(),
        repair_client=repair_client,
        repair_config=RepairConfig(max_attempts=2, thinking_level="LOW"),
    )

    result = pipeline.run('{"tags": "not-a-list", "status": ""}')
    assert result.succeeded
    assert len(result.repair_attempts) == 1
    attempt = result.repair_attempts[0]
    assert attempt.attempt == 1
    assert attempt.stage == "verify"
    assert attempt.thinking_level == "LOW"
    assert attempt.model == "gemini-fast"
    assert attempt.input_tokens == 45
    assert attempt.output_tokens == 15
    assert attempt.thinking_tokens == 10
    assert attempt.latency_ms == 120
    assert attempt.succeeded is True
    assert attempt.error is None

    prompt_sent, level_sent = repair_client.calls[0]
    assert level_sent == "LOW"
    assert "tags must be a list" in prompt_sent
    assert "status must be a non-empty string" in prompt_sent
    assert '"not-a-list"' in prompt_sent


def test_extraction_error_triggers_repair_and_exhaustion() -> None:
    # Recover on attempt 1 from unparseable output.
    client_ok = _FakeRepairClient(
        [RepairResponse(text='{"tags": ["a"], "status": "ok"}', model="fast")]
    )
    pipe_ok = StructuredPipeline(
        verifier=_DictVerifier(),
        repair_client=client_ok,
        repair_config=RepairConfig(max_attempts=2, max_raw_excerpt_chars=25),
    )
    bad_raw = "completely broken output " * 5
    res_ok = pipe_ok.run(bad_raw)
    assert res_ok.succeeded
    assert len(res_ok.repair_attempts) == 1
    assert res_ok.repair_attempts[0].stage == "extract"
    assert bad_raw[:25] in client_ok.calls[0][0]
    assert bad_raw[:40] not in client_ok.calls[0][0]

    # Exhaust max_attempts when repair keeps returning invalid JSON.
    client_fail = _FakeRepairClient(
        [
            RepairResponse(text="still broken 1"),
            RepairResponse(text="still broken 2"),
        ]
    )
    pipe_fail = StructuredPipeline(
        verifier=_DictVerifier(),
        repair_client=client_fail,
        repair_config=RepairConfig(max_attempts=2),
    )
    res_fail = pipe_fail.run("broken start")
    assert not res_fail.succeeded
    assert res_fail.payload is None
    assert res_fail.extraction_error is not None
    assert len(res_fail.repair_attempts) == 2
    assert all(not a.succeeded for a in res_fail.repair_attempts)


def test_no_repair_client_returns_failed_result_cleanly() -> None:
    pipeline = StructuredPipeline(verifier=_DictVerifier(), repair_client=None)
    result = pipeline.run('{"tags": "wrong"}')
    assert not result.succeeded
    assert result.repair_attempts == ()
    assert len(result.verification.errors) == 2
