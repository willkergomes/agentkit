"""PEP 544 Protocol interfaces for strict module isolation in agentkit.structured."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

from .models import RepairResponse, VerificationResult

if TYPE_CHECKING:
    from .dialogue import LocalIntentResult


@runtime_checkable
class Normalizer(Protocol):
    """Zero-token payload normalizer contract."""

    def normalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Return a normalized copy of payload without mutating the input."""
        ...


@runtime_checkable
class Verifier(Protocol):
    """Zero-token deterministic payload verifier contract."""

    def verify(self, payload: Mapping[str, Any]) -> VerificationResult:
        ...


@runtime_checkable
class RepairClient(Protocol):
    """Stateless LLM repair client contract."""

    def repair(self, prompt: str, *, thinking_level: str = "LOW") -> RepairResponse:
        ...


@runtime_checkable
class PayloadMerger(Protocol):
    """Deterministic base+delta merger protecting authoritative keys."""

    def merge(
        self,
        base: Mapping[str, Any],
        delta: Mapping[str, Any],
        *,
        protected_keys: frozenset[str] = frozenset(),
    ) -> dict[str, Any]:
        ...


@runtime_checkable
class IntentRouter(Protocol):
    """Zero-token local intent router evaluated before calling any LLM."""

    def route(
        self,
        user_message: str,
        current_draft: Mapping[str, Any],
    ) -> LocalIntentResult | None:
        ...


@runtime_checkable
class DraftModelClient(Protocol):
    """Stateless LLM completion client used by ConversationalDraftEngine."""

    def complete(self, prompt: str, *, thinking_level: str = "LOW") -> RepairResponse:
        ...
