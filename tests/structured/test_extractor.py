"""Offline unit tests for agentkit.structured.extractor."""

from __future__ import annotations

import pytest

from agentkit.structured import (
    ExtractionError,
    extract_json,
    strip_thinking_and_fences,
    strip_thinking_and_outer_fences,
)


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


def test_strip_thinking_blocks_prefers_final_json_over_draft() -> None:
    raw = '<think>draft {"wrong": true} let me reconsider</think>\n{"final": 42}'
    assert extract_json(raw) == {"final": 42}


def test_strip_thinking_blocks_case_insensitive_multiline_and_fenced() -> None:
    raw = (
        "<THINK>\n"
        'step 1: {"draft": 1}\n'
        "</THINK>\n"
        "Here is the answer:\n"
        "```json\n"
        '{"ok": true, "value": 7}\n'
        "```"
    )
    assert extract_json(raw) == {"ok": True, "value": 7}


def test_unclosed_think_block_raises_extraction_error() -> None:
    raw = '<think>still reasoning {"truncated": 1}'
    with pytest.raises(ExtractionError):
        extract_json(raw)


def test_strip_thinking_false_preserves_legacy_behavior() -> None:
    raw = '<think>{"draft": 99}</think> {"final": 42}'
    assert extract_json(raw, strip_thinking=False) == {"draft": 99}


def test_strip_thinking_and_fences_closed_and_unclosed_think() -> None:
    closed = "<think>drafting...</think>\n```python\ndef add(a, b):\n    return a + b\n```"
    assert strip_thinking_and_fences(closed) == "def add(a, b):\n    return a + b"

    unclosed_only = "<think>still reasoning without closing"
    assert strip_thinking_and_fences(unclosed_only) == ""

    trailing_unclosed = "```python\nx = 1\n```\n<think>trailing note"
    assert strip_thinking_and_fences(trailing_unclosed) == "x = 1"


def test_strip_thinking_and_fences_languages_filter_and_fallbacks() -> None:
    mixed = (
        "First JSON:\n"
        "```json\n"
        '{"skip": true}\n'
        "```\n"
        "Then Python:\n"
        "```PY\n"
        "print('ok')\n"
        "```\n"
    )
    assert strip_thinking_and_fences(mixed, languages=("python", "py")) == "print('ok')"

    unlabeled = "Result:\n```\nvalue = 42\n```"
    assert strip_thinking_and_fences(unlabeled, languages=("python", "py")) == "value = 42"

    # Fallback strips outer fence lines when language doesn't match or fence is unclosed.
    unclosed_fence = "```python\ndef f():\n    return 7"
    assert strip_thinking_and_fences(unclosed_fence) == "def f():\n    return 7"

    bare_mismatch = "```ruby\nputs 'hi'\n```"
    assert strip_thinking_and_fences(bare_mismatch, languages=("python",)) == "puts 'hi'"

    plain = "  plain text without fences  "
    assert strip_thinking_and_fences(plain) == "plain text without fences"


def test_strip_thinking_and_outer_fences_preserves_inner_code_blocks() -> None:
    raw = (
        "<think>planning docs</think>\n"
        "```markdown\n"
        "# Guide\n\n"
        "```python\n"
        "print('hello')\n"
        "```\n\n"
        "Done.\n"
        "```"
    )
    expected = "# Guide\n\n```python\nprint('hello')\n```\n\nDone."
    assert strip_thinking_and_outer_fences(raw) == expected

    no_outer = "<think>ok</think>\n# Title\n```bash\necho hi\n```"
    assert strip_thinking_and_outer_fences(no_outer) == "# Title\n```bash\necho hi\n```"
