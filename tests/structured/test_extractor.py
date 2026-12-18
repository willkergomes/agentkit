"""Offline unit tests for agentkit.structured.extractor."""

from __future__ import annotations

import pytest

from agentkit.structured import ExtractionError, extract_json


def test_raw_json_object_and_bom() -> None:
    assert extract_json('\ufeff  {"a": 1, "b": "ok"}  ') == {"a": 1, "b": "ok"}


def test_markdown_fenced_json_block() -> None:
    raw = 'Here is the answer:\n```json\n{"status": "done", "count": 3}\n```\nHope this helps!'
    assert extract_json(raw) == {"status": "done", "count": 3}


def test_prose_surrounding_json_with_braces_in_strings() -> None:
    raw = (
        "Summary follows: "
        '{"note": "use {x} and {y}", "nested": {"ok": true}}'
        " -- end of response."
    )
    parsed = extract_json(raw)
    assert parsed == {"note": "use {x} and {y}", "nested": {"ok": True}}


def test_expect_object_rejects_array_and_allows_when_false() -> None:
    with pytest.raises(ExtractionError):
        extract_json("[1, 2, 3]", expect_object=True)

    assert extract_json("[1, 2, 3]", expect_object=False) == [1, 2, 3]


def test_invalid_text_raises_extraction_error_with_excerpt() -> None:
    raw = "not json at all " * 50
    with pytest.raises(ExtractionError) as exc_info:
        extract_json(raw)
    assert len(exc_info.value.raw_excerpt) <= 500
    assert exc_info.value.raw_excerpt.startswith("not json at all")


def test_empty_text_raises_extraction_error() -> None:
    with pytest.raises(ExtractionError, match="Empty"):
        extract_json("   \n  ")
