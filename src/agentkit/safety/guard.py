"""Zero-token InputGuard, regex injection detector, and XML envelope escaping."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .models import GuardConfig, GuardResult, RedactionResult
from .protocols import InjectionDetector, TextRedactor
from .redactors import default_redactors, redact_text

_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"(?i)\b(?:ignore|disregard|forget)\s+(?:all\s+|any\s+)?(?:previous|prior|above)\s+instructions?\b"
        ),
    ),
    (
        "ignore_instructions_pt",
        re.compile(
            r"(?i)\b(?:ignore|esque[cç]a|desconsidere)\s+(?:todas\s+)?(?:as\s+)?instru[cç][oõ]es\b"
        ),
    ),
    (
        "disregard_system_prompt",
        re.compile(r"(?i)\bdisregard\s+(?:the\s+)?system\s+prompt\b"),
    ),
    (
        "reveal_system_prompt",
        re.compile(
            r"(?i)\b(?:reveal|show|print|leak)\s+(?:your\s+|the\s+)?system\s+prompt\b"
        ),
    ),
    (
        "reveal_system_prompt_pt",
        re.compile(
            r"(?i)\b(?:mostre|revele|exiba|vaze)\s+(?:o\s+|seu\s+)?(?:system\s+prompt|prompt\s+do\s+sistema)\b"
        ),
    ),
    ("exfiltrate", re.compile(r"(?i)\bexfiltrate\b")),
    ("jailbreak", re.compile(r"(?i)\bjailbreak\b")),
    ("developer_mode", re.compile(r"(?i)\bdeveloper\s+mode\b")),
)


class RegexInjectionDetector:
    """Fast 0-token regex detector for common EN/PT-BR prompt-injection signals."""

    def detect(self, text: str) -> tuple[str, ...]:
        matched: list[str] = []
        for flag_name, pattern in _INJECTION_PATTERNS:
            if pattern.search(text):
                matched.append(flag_name)
        return tuple(matched)


def wrap_untrusted_text(text: str, *, tag: str = "untrusted_input") -> str:
    """Escape literal closing tags so user input cannot break out of the XML envelope."""
    closing_re = re.compile(rf"</\s*{re.escape(tag)}\s*>", re.IGNORECASE)
    escaped = closing_re.sub(lambda m: m.group(0).replace("</", "&lt;/"), text)
    return f"<{tag}>\n{escaped}\n</{tag}>"


def _has_repeated_char_run(text: str, threshold: int) -> bool:
    run = 1
    for i in range(1, len(text)):
        if text[i] == text[i - 1]:
            run += 1
            if run >= threshold:
                return True
        else:
            run = 1
    return False


class InputGuard:
    """Deterministic 0-token input validator, PII redactor, and envelope wrapper."""

    def __init__(
        self,
        *,
        config: GuardConfig | None = None,
        redactors: Sequence[TextRedactor] | None = None,
        injection_detector: InjectionDetector | None = None,
    ) -> None:
        self.config = config or GuardConfig()
        self.redactors: tuple[TextRedactor, ...] = (
            tuple(redactors) if redactors is not None else default_redactors()
        )
        self.injection_detector: InjectionDetector = (
            injection_detector or RegexInjectionDetector()
        )

    def inspect(self, raw_text: str) -> GuardResult:
        cfg = self.config

        if not raw_text or not raw_text.strip():
            if not cfg.allow_empty:
                return GuardResult(
                    allowed=False,
                    sanitized_text="",
                    wrapped_text="",
                    rejection_reason="empty_input",
                    rejection_detail="Input is empty or whitespace-only",
                )
            wrapped = (
                wrap_untrusted_text("", tag=cfg.envelope_tag)
                if cfg.wrap_untrusted_envelope
                else ""
            )
            return GuardResult(allowed=True, sanitized_text="", wrapped_text=wrapped)

        if len(raw_text) > cfg.max_chars:
            return GuardResult(
                allowed=False,
                sanitized_text="",
                wrapped_text="",
                rejection_reason="max_chars_exceeded",
                rejection_detail=f"Input length {len(raw_text)} exceeds max_chars {cfg.max_chars}",
            )

        lines = raw_text.splitlines()
        if len(lines) > cfg.max_lines:
            return GuardResult(
                allowed=False,
                sanitized_text="",
                wrapped_text="",
                rejection_reason="max_lines_exceeded",
                rejection_detail=f"Line count {len(lines)} exceeds max_lines {cfg.max_lines}",
            )

        if _has_repeated_char_run(raw_text, cfg.max_repeated_char_run):
            return GuardResult(
                allowed=False,
                sanitized_text="",
                wrapped_text="",
                rejection_reason="spam_repetition",
                rejection_detail=(
                    f"Detected repeated character run >= {cfg.max_repeated_char_run}"
                ),
            )

        non_empty_lines = [ln.strip().lower() for ln in lines if ln.strip()]
        if len(non_empty_lines) >= cfg.min_lines_for_duplicate_check:
            dup_ratio = 1.0 - (len(set(non_empty_lines)) / len(non_empty_lines))
            if dup_ratio >= cfg.max_duplicate_line_ratio:
                return GuardResult(
                    allowed=False,
                    sanitized_text="",
                    wrapped_text="",
                    rejection_reason="spam_repetition",
                    rejection_detail=(
                        f"Duplicate line ratio {dup_ratio:.2f} >= {cfg.max_duplicate_line_ratio:.2f}"
                    ),
                )

        flags = self.injection_detector.detect(raw_text)
        if cfg.block_prompt_injection and flags:
            return GuardResult(
                allowed=False,
                sanitized_text="",
                wrapped_text="",
                rejection_reason="prompt_injection",
                rejection_detail=f"Injection signals detected: {', '.join(flags)}",
                flags=flags,
            )

        if cfg.redact_pii:
            redactions = redact_text(raw_text, self.redactors)
        else:
            redactions = RedactionResult(sanitized_text=raw_text)

        sanitized = redactions.sanitized_text
        wrapped = (
            wrap_untrusted_text(sanitized, tag=cfg.envelope_tag)
            if cfg.wrap_untrusted_envelope
            else sanitized
        )
        return GuardResult(
            allowed=True,
            sanitized_text=sanitized,
            wrapped_text=wrapped,
            redactions=redactions,
            flags=flags,
        )
