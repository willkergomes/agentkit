"""PEP 544 Protocol interfaces for strict module isolation in agentkit.safety."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class TextRedactor(Protocol):
    """Redacts sensitive tokens or PII from text and returns (sanitized, count)."""

    name: str

    def redact(self, text: str) -> tuple[str, int]:
        ...


@runtime_checkable
class InjectionDetector(Protocol):
    """Detects prompt-injection or exfiltration signals and returns matched flag names."""

    def detect(self, text: str) -> tuple[str, ...]:
        ...
