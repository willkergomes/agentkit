"""Deterministic stdlib PII and secret redactors with checksum validators."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .models import RedactionResult
from .protocols import TextRedactor

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]{16,}"),
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_CNPJ_RE = re.compile(r"(?<!\d)(?:\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}|\d{14})(?!\d)")
_CPF_RE = re.compile(r"(?<!\d)(?:\d{3}\.\d{3}\.\d{3}-\d{2}|\d{11})(?!\d)")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+\d{1,3}[\s-]?)?(?:\(\d{2,3}\)[\s-]?|\d{2}[\s-])(?:\d{4,5}[\s-]?\d{4})(?!\d)"
)
_DIGITS_RE = re.compile(r"\D+")


def _only_digits(text: str) -> str:
    return _DIGITS_RE.sub("", text)


def _is_valid_cpf(digits: str) -> bool:
    if len(digits) != 11 or not digits.isdigit() or len(set(digits)) == 1:
        return False
    nums = [int(c) for c in digits]
    s1 = sum(nums[i] * (10 - i) for i in range(9))
    d1 = (s1 * 10) % 11
    d1 = 0 if d1 == 10 else d1
    if nums[9] != d1:
        return False
    s2 = sum(nums[i] * (11 - i) for i in range(10))
    d2 = (s2 * 10) % 11
    d2 = 0 if d2 == 10 else d2
    return nums[10] == d2


def _is_valid_cnpj(digits: str) -> bool:
    if len(digits) != 14 or not digits.isdigit() or len(set(digits)) == 1:
        return False
    nums = [int(c) for c in digits]
    w1 = (5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    w2 = (6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2)
    r1 = sum(nums[i] * w1[i] for i in range(12)) % 11
    d1 = 0 if r1 < 2 else 11 - r1
    if nums[12] != d1:
        return False
    r2 = sum(nums[i] * w2[i] for i in range(13)) % 11
    d2 = 0 if r2 < 2 else 11 - r2
    return nums[13] == d2


def _passes_luhn(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        val = int(ch)
        if idx % 2 == 1:
            val *= 2
            if val > 9:
                val -= 9
        total += val
    return total % 10 == 0


class SecretTokenRedactor:
    """Redacts common API keys and Bearer tokens."""

    name = "secret_token"

    def redact(self, text: str) -> tuple[str, int]:
        count = 0
        current = text
        for pattern in _SECRET_PATTERNS:
            current, n = pattern.subn("[REDACTED_SECRET]", current)
            count += n
        return current, count


class EmailRedactor:
    """Redacts email addresses."""

    name = "email"

    def redact(self, text: str) -> tuple[str, int]:
        return _EMAIL_RE.subn("[REDACTED_EMAIL]", text)


class CreditCardRedactor:
    """Redacts 13-19 digit card numbers passing Luhn checksum."""

    name = "credit_card"

    def redact(self, text: str) -> tuple[str, int]:
        count = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal count
            digits = _only_digits(match.group(0))
            if _passes_luhn(digits):
                count += 1
                return "[REDACTED_CARD]"
            return match.group(0)

        return _CARD_RE.sub(_repl, text), count


class CnpjRedactor:
    """Redacts Brazilian CNPJ numbers passing check-digit validation."""

    name = "cnpj"

    def redact(self, text: str) -> tuple[str, int]:
        count = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal count
            digits = _only_digits(match.group(0))
            if _is_valid_cnpj(digits):
                count += 1
                return "[REDACTED_CNPJ]"
            return match.group(0)

        return _CNPJ_RE.sub(_repl, text), count


class CpfRedactor:
    """Redacts Brazilian CPF numbers passing check-digit validation."""

    name = "cpf"

    def redact(self, text: str) -> tuple[str, int]:
        count = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal count
            digits = _only_digits(match.group(0))
            if _is_valid_cpf(digits):
                count += 1
                return "[REDACTED_CPF]"
            return match.group(0)

        return _CPF_RE.sub(_repl, text), count


class PhoneRedactor:
    """Redacts Brazilian and international phone numbers without matching prices/dates."""

    name = "phone"

    def redact(self, text: str) -> tuple[str, int]:
        count = 0

        def _repl(match: re.Match[str]) -> str:
            nonlocal count
            raw = match.group(0)
            digits = _only_digits(raw)
            if len(digits) < 10 or len(digits) > 15:
                return raw
            count += 1
            return "[REDACTED_PHONE]"

        return _PHONE_RE.sub(_repl, text), count


def default_redactors() -> tuple[TextRedactor, ...]:
    """Return ordered default redactors (longer structured patterns before phone)."""
    return (
        SecretTokenRedactor(),
        EmailRedactor(),
        CreditCardRedactor(),
        CnpjRedactor(),
        CpfRedactor(),
        PhoneRedactor(),
    )


def redact_text(
    text: str,
    redactors: Sequence[TextRedactor] | None = None,
) -> RedactionResult:
    """Apply redactors sequentially and return sanitized text with aggregate counts."""
    active = tuple(redactors) if redactors is not None else default_redactors()
    current = text
    counts: dict[str, int] = {}
    for redactor in active:
        current, count = redactor.redact(current)
        if count > 0:
            counts[redactor.name] = counts.get(redactor.name, 0) + count
    return RedactionResult(sanitized_text=current, counts_by_kind=counts)
