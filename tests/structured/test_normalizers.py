"""Offline unit tests for zero-token immutable normalizers."""

from __future__ import annotations

from agentkit.structured import (
    Normalizer,
    apply_defaults,
    chain_normalizers,
    coerce_list_fields,
    coerce_numeric_fields,
    drop_unknown_keys,
    strip_strings,
)


def test_strip_strings_recursive_and_immutable() -> None:
    raw = {"name": "  alice  ", "nested": {"tags": ["  a ", "b  "]}}
    cleaned = strip_strings(raw)

    assert cleaned == {"name": "alice", "nested": {"tags": ["a", "b"]}}
    assert raw["name"] == "  alice  "


def test_coerce_list_fields_top_level_and_wildcard() -> None:
    raw = {
        "tags": "single",
        "empty_tags": None,
        "already": ["x", "y"],
        "items": [
            {"id": 1, "arms": "control"},
            {"id": 2, "arms": None},
            {"id": 3, "arms": ["a", "b"]},
        ],
    }
    res = coerce_list_fields(raw, ("tags", "empty_tags", "already", "items.*.arms"))

    assert res["tags"] == ["single"]
    assert res["empty_tags"] == []
    assert res["already"] == ["x", "y"]
    assert res["items"][0]["arms"] == ["control"]
    assert res["items"][1]["arms"] == []
    assert res["items"][2]["arms"] == ["a", "b"]
    # Input untouched
    assert raw["tags"] == "single"
    assert raw["items"][0]["arms"] == "control"


def test_coerce_numeric_fields_preserves_bool_and_invalid() -> None:
    raw = {
        "score": "15.5",
        "count": " 42 ",
        "flag": True,
        "bad": "not_a_number",
    }
    res = coerce_numeric_fields(raw, ("score", "flag", "bad"), as_int=("count",))

    assert res["score"] == 15.5
    assert res["count"] == 42 and type(res["count"]) is int
    assert res["flag"] is True
    assert res["bad"] == "not_a_number"


def test_apply_defaults_deep_copies_and_replaces_none() -> None:
    default_list: list[str] = []
    raw = {"status": None}
    res = apply_defaults(raw, {"status": "ok", "refs": default_list}, replace_none=True)

    assert res == {"status": "ok", "refs": []}
    res["refs"].append("mutated")
    assert default_list == []
    assert raw["status"] is None


def test_drop_unknown_keys_and_chain_normalizers() -> None:
    norm = chain_normalizers(
        strip_strings,
        lambda p: coerce_list_fields(p, ("tags",)),
        lambda p: apply_defaults(p, {"status": "ok"}),
        lambda p: drop_unknown_keys(p, ("tags", "status")),
    )
    assert isinstance(norm, Normalizer)

    raw = {"tags": "  alpha  ", "status": None, "extra": 123}
    res = norm.normalize(raw)
    assert res == {"tags": ["alpha"], "status": "ok"}
    assert "extra" in raw
