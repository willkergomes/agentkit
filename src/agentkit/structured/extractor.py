"""Robust JSON extractor handling BOM, <think> blocks, markdown fences, and surrounding prose."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from .models import ExtractionError

_FENCE_RE = re.compile(
    r"```(?:json|JSON)?\s*\r?\n(.*?)\r?\n?```",
    re.DOTALL,
)
_ANY_FENCE_RE = re.compile(
    r"```([^\s`]*)[ \t]*\r?\n(.*?)\r?\n?[ \t]*```",
    re.DOTALL,
)
_DEFAULT_LANG_RE = re.compile(r"^[A-Za-z0-9_+-]*$")
_CLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*?</think>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<think\b[^>]*>.*$", re.DOTALL | re.IGNORECASE)


def strip_thinking_blocks(text: str) -> str:
    """Remove closed <think>...</think> blocks and any trailing unclosed <think> block."""
    cleaned = _CLOSED_THINK_RE.sub("", text)
    return _UNCLOSED_THINK_RE.sub("", cleaned)


def strip_thinking_and_fences(
    text: str,
    *,
    languages: Sequence[str] | None = None,
) -> str:
    """Strip <think> blocks and extract code/text from a matching fenced markdown block."""
    cleaned = strip_thinking_blocks(text).strip()
    if not cleaned:
        return ""

    if languages is None:
        lang_re = _DEFAULT_LANG_RE
    elif languages:
        escaped = "|".join(re.escape(lang) for lang in languages)
        lang_re = re.compile(rf"^(?:{escaped})?$", re.IGNORECASE)
    else:
        lang_re = re.compile(r"^$")

    for match in _ANY_FENCE_RE.finditer(cleaned):
        if lang_re.fullmatch(match.group(1)):
            return match.group(2).strip()

    lines = cleaned.splitlines()
    if lines and lines[0].strip().startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip() == "```":
        lines = lines[:-1]
    return "\n".join(lines).strip()


def strip_thinking_and_outer_fences(text: str) -> str:
    """Strip <think> blocks and ONLY outer markdown fences, preserving inner code blocks."""
    cleaned = strip_thinking_blocks(text).strip()
    lines = cleaned.splitlines()
    if len(lines) >= 2 and lines[0].strip().startswith("```") and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return cleaned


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


def extract_json(
    raw_text: str,
    *,
    expect_object: bool = True,
    strip_thinking: bool = True,
) -> Any:
    """Extract and decode JSON from raw LLM text.

    Handles UTF-8 BOM, <think> reasoning blocks, fenced markdown code blocks,
    surrounding prose, and braces nested inside JSON string values.
    """
    if not isinstance(raw_text, str):
        raise ExtractionError(
            reason=f"Expected str input, got {type(raw_text).__name__}",
            raw_excerpt="",
        )

    cleaned = _strip_bom_and_ws(raw_text)
    if strip_thinking:
        cleaned = strip_thinking_blocks(cleaned).strip()
    if not cleaned:
        raise ExtractionError(reason="Empty model response", raw_excerpt=raw_text[:500])

    candidate = _unwrap_fence(cleaned)

    # Fast path: direct JSON decode of the unwrapped candidate.
    try:
        parsed = json.loads(candidate)
    except json.JSONDecodeError:
        return _scan_raw_decode(candidate, expect_object=expect_object)

    if expect_object and not isinstance(parsed, dict):
        raise ExtractionError(
            reason=f"Expected top-level JSON object, got {type(parsed).__name__}",
            raw_excerpt=raw_text[:500],
        )
    return parsed
