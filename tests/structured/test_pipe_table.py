"""Offline unit tests for PipeTableSerializer."""

from __future__ import annotations

from agentkit.structured import PipeTableSerializer


def test_empty_rows() -> None:
    serializer = PipeTableSerializer()
    assert serializer.serialize([]) == "(empty)"
    assert serializer.serialize([], title="Metrics") == "Metrics\n(empty)"


def test_formatting_bool_float_int_null_and_nested() -> None:
    serializer = PipeTableSerializer()
    rows = [
        {
            "name": "arm_a",
            "active": True,
            "disabled": False,
            "whole": 15.0,
            "frac": 12.50,
            "count": 7,
            "missing": None,
            "meta": {"k": [1, 2]},
        }
    ]
    out = serializer.serialize(rows, title="Arms", null_repr="-")
    lines = out.splitlines()
    assert lines[0] == "Arms"
    assert lines[1] == "name | active | disabled | whole | frac | count | missing | meta"
    assert lines[2] == 'arm_a | true | false | 15 | 12.5 | 7 | - | {"k":[1,2]}'


def test_escape_pipes_and_collapse_newlines() -> None:
    serializer = PipeTableSerializer()
    out = serializer.serialize([{"text": "a | b\nline2\r\nline3"}])
    assert out == "text\na \\| b line2 line3"


def test_omit_empty_columns_and_max_rows_truncation() -> None:
    serializer = PipeTableSerializer()
    rows = [
        {"id": 1, "note": "ok", "empty_col": None},
        {"id": 2, "note": "warn", "empty_col": ""},
        {"id": 3, "note": "ignored", "empty_col": "later"},
    ]
    out = serializer.serialize(rows, max_rows=2, omit_empty_columns=True)
    lines = out.splitlines()
    assert lines == [
        "id | note",
        "1 | ok",
        "2 | warn",
        "... (1 more rows truncated)",
    ]
