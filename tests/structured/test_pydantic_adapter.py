"""Offline unit tests for optional PydanticVerifier lazy adapter."""

from __future__ import annotations

import builtins
import sys
import types
from collections.abc import Mapping
from typing import Any

import pytest

from agentkit.structured import PydanticVerifier, Verifier


class _FakeValidationError(Exception):
    def __init__(self, errs: list[dict[str, Any]]) -> None:
        super().__init__("validation failed")
        self._errs = errs

    def errors(self) -> list[dict[str, Any]]:
        return self._errs


class _FakeModel:
    @classmethod
    def model_validate(cls, payload: Mapping[str, Any]) -> Mapping[str, Any]:
        if "name" not in payload:
            raise _FakeValidationError([{"loc": ("name",), "msg": "Field required"}])
        return payload


def test_pydantic_verifier_protocol_and_fake_module(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_pydantic = types.ModuleType("pydantic")
    fake_pydantic.ValidationError = _FakeValidationError  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "pydantic", fake_pydantic)

    verifier = PydanticVerifier(_FakeModel)
    assert isinstance(verifier, Verifier)

    ok = verifier.verify({"name": "alice"})
    assert ok.passed is True
    assert ok.errors == ()

    bad = verifier.verify({})
    assert bad.passed is False
    assert bad.errors == ("name: Field required",)


def test_pydantic_verifier_raises_helpful_import_error(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = builtins.__import__

    def blocked_import(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "pydantic":
            raise ImportError("No module named 'pydantic'")
        return real_import(name, *args, **kwargs)

    monkeypatch.delitem(sys.modules, "pydantic", raising=False)
    monkeypatch.setattr(builtins, "__import__", blocked_import)

    verifier = PydanticVerifier(_FakeModel)
    with pytest.raises(ImportError, match=r"agentkit\[pydantic\]"):
        verifier.verify({"name": "alice"})
