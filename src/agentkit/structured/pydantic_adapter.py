"""Optional Pydantic v2 Verifier adapter (lazy import, zero mandatory dependency)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .models import VerificationResult


def _load_validation_error() -> type[BaseException]:
    try:
        import pydantic  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ImportError(
            "Install optional extra: pip install 'agentkit[pydantic]'"
        ) from exc
    validation_error: type[BaseException] = pydantic.ValidationError
    return validation_error


class PydanticVerifier:
    """Adapt a Pydantic v2 BaseModel class into a deterministic Verifier."""

    def __init__(self, model_cls: type[Any]) -> None:
        self.model_cls = model_cls

    def verify(self, payload: Mapping[str, Any]) -> VerificationResult:
        validation_error_cls = _load_validation_error()
        try:
            self.model_cls.model_validate(payload)
        except validation_error_cls as exc:
            raw_errors = exc.errors() if hasattr(exc, "errors") else ()
            formatted: list[str] = []
            for err in raw_errors:
                loc_parts = [str(part) for part in err.get("loc", ())]
                loc = ".".join(loc_parts) if loc_parts else "<root>"
                msg = str(err.get("msg", "validation error"))
                formatted.append(f"{loc}: {msg}")
            if not formatted:
                formatted.append(str(exc))
            return VerificationResult(passed=False, errors=tuple(formatted))
        return VerificationResult(passed=True)
