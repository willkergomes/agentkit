"""Domain-agnostic data models for agentkit.safety."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal

GuardRejectionReason = Literal[
    "empty_input",
    "max_chars_exceeded",
    "max_lines_exceeded",
    "spam_repetition",
    "prompt_injection",
]

_TAG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class RedactionResult:
    """Sanitized text and aggregate redaction counts (never stores raw secrets)."""

    sanitized_text: str
    counts_by_kind: Mapping[str, int] = field(default_factory=dict)

    @property
    def total_redactions(self) -> int:
        return sum(self.counts_by_kind.values())


@dataclass(frozen=True)
class GuardConfig:
    """Configuration for deterministic 0-token InputGuard."""

    max_chars: int = 4_000
    max_lines: int = 80
    allow_empty: bool = False
    max_repeated_char_run: int = 24
    max_duplicate_line_ratio: float = 0.7
    min_lines_for_duplicate_check: int = 4
    block_prompt_injection: bool = True
    redact_pii: bool = True
    wrap_untrusted_envelope: bool = True
    envelope_tag: str = "untrusted_input"

    def __post_init__(self) -> None:
        if self.max_chars <= 0:
            raise ValueError(f"max_chars must be > 0, got {self.max_chars}")
        if self.max_lines <= 0:
            raise ValueError(f"max_lines must be > 0, got {self.max_lines}")
        if self.max_repeated_char_run < 4:
            raise ValueError(
                f"max_repeated_char_run must be >= 4, got {self.max_repeated_char_run}"
            )
        if not (0.0 < self.max_duplicate_line_ratio <= 1.0):
            raise ValueError(
                f"max_duplicate_line_ratio must be in (0.0, 1.0], got {self.max_duplicate_line_ratio}"
            )
        if self.min_lines_for_duplicate_check < 2:
            raise ValueError(
                f"min_lines_for_duplicate_check must be >= 2, got {self.min_lines_for_duplicate_check}"
            )
        if not _TAG_RE.match(self.envelope_tag):
            raise ValueError(
                f"envelope_tag must be alphanumeric/underscore starting with a letter, got {self.envelope_tag!r}"
            )


@dataclass(frozen=True)
class GuardResult:
    """Outcome of InputGuard.inspect()."""

    allowed: bool
    sanitized_text: str
    wrapped_text: str
    rejection_reason: GuardRejectionReason | None = None
    rejection_detail: str = ""
    redactions: RedactionResult = field(
        default_factory=lambda: RedactionResult(sanitized_text="")
    )
    flags: tuple[str, ...] = ()
