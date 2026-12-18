"""Zero-token, immutable payload normalizers executed before schema verification."""

from __future__ import annotations

import copy
from collections.abc import Callable, Collection, Mapping
from typing import Any

from .protocols import Normalizer


def _strip_value(value: Any, *, recursive: bool) -> Any:
    if isinstance(value, str):
        return value.strip()
    if recursive and isinstance(value, dict):
        return {k: _strip_value(v, recursive=True) for k, v in value.items()}
    if recursive and isinstance(value, list):
        return [_strip_value(item, recursive=True) for item in value]
    return copy.deepcopy(value)


def strip_strings(payload: dict[str, Any], *, recursive: bool = True) -> dict[str, Any]:
    """Return a copy of payload with leading/trailing whitespace stripped from strings."""
    return {k: _strip_value(v, recursive=recursive) for k, v in payload.items()}


def _coerce_to_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return copy.deepcopy(value)
    return [copy.deepcopy(value)]


def _coerce_list_at_path(node: Any, parts: list[str]) -> Any:
    if not parts:
        return node
    head, rest = parts[0], parts[1:]

    if head == "*":
        if isinstance(node, list):
            return [_coerce_list_at_path(item, rest) for item in node]
        return copy.deepcopy(node)

    if isinstance(node, dict):
        updated = dict(node)
        if head in updated:
            if not rest:
                updated[head] = _coerce_to_list(updated[head])
            else:
                updated[head] = _coerce_list_at_path(updated[head], rest)
        return updated

    return copy.deepcopy(node)


def coerce_list_fields(payload: dict[str, Any], fields: Collection[str]) -> dict[str, Any]:
    """Coerce top-level or wildcard list-of-dicts paths (e.g. 'items.*.arms') into lists.

    Scalars are wrapped in a single-element list, None becomes [], existing lists stay lists.
    """
    result = copy.deepcopy(payload)
    for field_path in fields:
        parts = [p for p in field_path.split(".") if p]
        if not parts:
            continue
        result = _coerce_list_at_path(result, parts)
    return result


def _parse_numeric(value: Any, *, want_int: bool) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if want_int and value.is_integer():
            return int(value)
        return value
    if isinstance(value, str):
        cleaned = value.strip()
        if not cleaned:
            return value
        try:
            num = float(cleaned)
        except ValueError:
            return value
        if want_int and num.is_integer():
            return int(num)
        return num
    return value


def coerce_numeric_fields(
    payload: dict[str, Any],
    fields: Collection[str],
    *,
    as_int: Collection[str] = (),
) -> dict[str, Any]:
    """Convert clean numeric strings to float (or int when listed in as_int).

    Leaves booleans and unparseable strings untouched so the Verifier catches them.
    """
    int_set = set(as_int)
    result = copy.deepcopy(payload)
    for field in fields:
        if field in result:
            result[field] = _parse_numeric(result[field], want_int=field in int_set)
    for field in int_set:
        if field in result and field not in fields:
            result[field] = _parse_numeric(result[field], want_int=True)
    return result


def apply_defaults(
    payload: dict[str, Any],
    defaults: Mapping[str, Any],
    *,
    replace_none: bool = True,
) -> dict[str, Any]:
    """Populate missing keys (and optionally None values) with deep-copied defaults."""
    result = copy.deepcopy(payload)
    for key, default_val in defaults.items():
        if key not in result or (replace_none and result[key] is None):
            result[key] = copy.deepcopy(default_val)
    return result


def drop_unknown_keys(payload: dict[str, Any], allowed_keys: Collection[str]) -> dict[str, Any]:
    """Return a copy containing only keys present in allowed_keys."""
    allowed = set(allowed_keys)
    return {k: copy.deepcopy(v) for k, v in payload.items() if k in allowed}


class FunctionNormalizer:
    """Adapt a plain callable into a Normalizer protocol implementation."""

    def __init__(self, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self._fn = fn

    def normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._fn(copy.deepcopy(payload))


class CompositeNormalizer:
    """Apply multiple Normalizer steps sequentially without mutating caller input."""

    def __init__(self, steps: Collection[Normalizer]) -> None:
        self._steps: tuple[Normalizer, ...] = tuple(steps)

    def normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        current = copy.deepcopy(payload)
        for step in self._steps:
            current = step.normalize(current)
        return current


def chain_normalizers(
    *steps: Normalizer | Callable[[dict[str, Any]], dict[str, Any]],
) -> CompositeNormalizer:
    """Compose Normalizers or callables into a single CompositeNormalizer."""
    wrapped: list[Normalizer] = [
        step if isinstance(step, Normalizer) else FunctionNormalizer(step)
        for step in steps
    ]
    return CompositeNormalizer(wrapped)
