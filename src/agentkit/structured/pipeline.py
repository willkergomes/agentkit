"""Extract -> Normalize -> Merge -> Verify -> Stateless Targeted Repair pipeline."""

from __future__ import annotations

import copy
import json
from collections.abc import Collection, Mapping
from typing import Any

from .extractor import extract_json
from .models import (
    ExtractionError,
    PipelineResult,
    RepairAttempt,
    RepairConfig,
    RepairStage,
    VerificationResult,
)
from .protocols import Normalizer, PayloadMerger, RepairClient, Verifier

_DEFAULT_REPAIR_TEMPLATE = (
    "Fix the JSON object so it satisfies all validation errors below.\n"
    "Return ONLY the corrected JSON object with no commentary.\n\n"
    "Validation errors:\n{errors}\n\n"
    "Current payload:\n{payload}"
)


def _deep_merge_dicts(base: dict[str, Any], delta: Mapping[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in delta.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, Mapping):
            merged[key] = _deep_merge_dicts(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


class DefaultPayloadMerger:
    """Merge deterministic base payload with LLM qualitative delta, protecting key fields."""

    def __init__(self, *, deep: bool = False) -> None:
        self.deep = deep

    def merge(
        self,
        base: Mapping[str, Any],
        delta: Mapping[str, Any],
        *,
        protected_keys: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        if self.deep:
            merged = _deep_merge_dicts(dict(base), delta)
        else:
            merged = copy.deepcopy(dict(base))
            for key, value in delta.items():
                merged[key] = copy.deepcopy(value)

        for key in protected_keys:
            if key in base:
                merged[key] = copy.deepcopy(base[key])
        return merged


class StructuredPipeline:
    """Orchestrates Extract -> Normalize -> Merge -> Verify -> Stateless Repair."""

    def __init__(
        self,
        *,
        verifier: Verifier,
        normalizer: Normalizer | None = None,
        repair_client: RepairClient | None = None,
        merger: PayloadMerger | None = None,
        repair_config: RepairConfig | None = None,
    ) -> None:
        self.verifier = verifier
        self.normalizer = normalizer
        self.repair_client = repair_client
        self.merger: PayloadMerger = merger or DefaultPayloadMerger()
        self.repair_config = repair_config or RepairConfig()

    def _build_repair_prompt(
        self,
        *,
        payload_text: str,
        errors: tuple[str, ...],
    ) -> str:
        template = self.repair_config.prompt_template or _DEFAULT_REPAIR_TEMPLATE
        bullet_errors = "\n".join(f"- {err}" for err in errors)
        return template.format(errors=bullet_errors, payload=payload_text)

    def _process_candidate(
        self,
        raw_text: str,
        *,
        base_payload: Mapping[str, Any] | None,
        protected: frozenset[str],
    ) -> tuple[dict[str, Any] | None, VerificationResult, bool, bool, str | None]:
        try:
            extracted = extract_json(raw_text, expect_object=True)
        except ExtractionError as exc:
            return (
                None,
                VerificationResult(passed=False, errors=(exc.reason,)),
                False,
                False,
                exc.reason,
            )

        payload: dict[str, Any] = extracted
        normalized = False
        if self.normalizer is not None:
            payload = self.normalizer.normalize(payload)
            normalized = True

        merged = False
        if base_payload is not None:
            payload = self.merger.merge(base_payload, payload, protected_keys=protected)
            merged = True

        verification = self.verifier.verify(payload)
        return payload, verification, normalized, merged, None

    def run(
        self,
        raw_text: str,
        *,
        base_payload: Mapping[str, Any] | None = None,
        protected_keys: Collection[str] = (),
    ) -> PipelineResult:
        """Execute Extract -> Normalize -> Merge -> Verify, then optional stateless repair."""
        protected = frozenset(protected_keys)
        payload, verification, normalized, merged, extraction_error = self._process_candidate(
            raw_text,
            base_payload=base_payload,
            protected=protected,
        )

        attempts: list[RepairAttempt] = []
        if (
            (payload is None or not verification.passed)
            and self.repair_client is not None
            and self.repair_config.max_attempts > 0
        ):
            current_raw = raw_text
            for attempt_num in range(1, self.repair_config.max_attempts + 1):
                stage: RepairStage = "extract" if payload is None else "verify"
                errors_to_send = verification.errors or (
                    (extraction_error,) if extraction_error else ("Unknown validation failure",)
                )
                if payload is None:
                    payload_text = current_raw[: self.repair_config.max_raw_excerpt_chars]
                else:
                    payload_text = json.dumps(payload, ensure_ascii=False, indent=2)

                prompt = self._build_repair_prompt(
                    payload_text=payload_text,
                    errors=errors_to_send,
                )
                response = self.repair_client.repair(
                    prompt,
                    thinking_level=self.repair_config.thinking_level,
                )
                current_raw = response.text

                (
                    payload,
                    verification,
                    normalized,
                    merged,
                    extraction_error,
                ) = self._process_candidate(
                    current_raw,
                    base_payload=base_payload,
                    protected=protected,
                )
                succeeded = payload is not None and verification.passed
                attempts.append(
                    RepairAttempt(
                        attempt=attempt_num,
                        stage=stage,
                        errors_sent=errors_to_send,
                        thinking_level=self.repair_config.thinking_level,
                        model=response.model,
                        input_tokens=response.input_tokens,
                        output_tokens=response.output_tokens,
                        thinking_tokens=response.thinking_tokens,
                        latency_ms=response.latency_ms,
                        succeeded=succeeded,
                        error=extraction_error,
                    )
                )
                if succeeded:
                    break

        return PipelineResult(
            payload=payload,
            verification=verification,
            repair_attempts=tuple(attempts),
            normalized=normalized,
            merged=merged,
            extraction_error=extraction_error,
        )
