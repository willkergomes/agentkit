"""Robust JSON extractor handling BOM, markdown fences, and surrounding prose."""

from __future__ import annotations

import json
import re
from typing import Any

from .models import ExtractionError

_FENCE_RE = re.compile(
    r"```(?:json|JSON)?\s*\r?\n(.*?)\r?\n?```",
    re.DOTALL,
)


def _strip_bom_and_ws(raw_text: str) -> str:
    return raw_text.lstrip("\ufeff").strip()


def _unwrap_fence(text: str) -> str:
    if text.startswith("```") and text.endswith("```"):
        lines = text.splitlines()
        if len(lines) >= 2 and lines[0].startswith("```") and lines[-1].strip() == "```":
            return "\n".join(lines[1:-1]).strip()
    match = _FENCE_RE.search(text)
    if match:
        return match.group(1).strip()
    return text


def _scan_raw_decode(text: str, *, expect_object: bool) -> Any:
    decoder = json.JSONDecoder()
    target_chars = ("{",) if expect_object else ("{", "[")
    idx = 0
    length = len(text)
    while idx < length:
        char = text[idx]
        if char in target_chars:
            try:
                value, _ = decoder.raw_decode(text, idx)
            except json.JSONDecodeError:
                idx += 1
                continue
            if expect_object and not isinstance(value, dict):
                idx += 1
                continue
            return value
        idx += 1
    raise ExtractionError(
        reason="No valid JSON object found" if expect_object else "No valid JSON value found",
        raw_excerpt=text[:500],
    )


def extract_json(raw_text: str, *, expect_object: bool = True) -> Any:
    """Extract and decode JSON from raw LLM text.

    Handles UTF-8 BOM, fenced markdown code blocks, surrounding prose, and
    braces nested inside JSON string values.
    """
    if not isinstance(raw_text, str):
        raise ExtractionError(
            reason=f"Expected str input, got {type(raw_text).__name__}",
            raw_excerpt="",
        )

    cleaned = _strip_bom_and_ws(raw_text)
    if not cleaned:
        raise ExtractionError(reason="Empty model response", raw_excerpt="")

    candidate = _unwrap_fence(cleaned)

    # Fast path: direct JSON decode of the unwrapped candidate.
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        parsed = _scan_raw_decode(candidate, expect_object=expect_object)
        return parsed

    if expect_object and not isinstance(parsed, dict):
        raise ExtractionError(
            reason=f"Expected top-level JSON object, got {type(parsed).__name__}",
            raw_excerpt=raw_text[:500],
        )
    return parsed
