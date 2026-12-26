"""Code, environment, and local-path redaction helpers for safe cloud LLM prompts."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .guard import InputGuard
from .models import GuardConfig
from .redactors import default_redactors

_REDACTION_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
        "[REDACTED_PEM_KEY]",
    ),
    (
        re.compile(
            r"\b(?:postgres(?:ql)?|mysql|mariadb|redis|rediss|mongodb(?:\+srv)?)://"
            r"[^:\s/@]+:[^@\s]+@[^\s'\")\]>]+",
            re.IGNORECASE,
        ),
        "[REDACTED_DSN]",
    ),
    (
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
        "[REDACTED_AWS_KEY]",
    ),
    (
        re.compile(r"""[A-Za-z]:\\Users\\[^\\\s'"`]+(?:\\[^\s'"`]+)*"""),
        "[REDACTED_LOCAL_PATH]",
    ),
    (
        re.compile(r"""/(?:home|Users)/[^/\s'"`]+(?:/[^\s'"`]+)*"""),
        "[REDACTED_LOCAL_PATH]",
    ),
    (
        re.compile(
            r"(?im)^(\s*(?:export\s+)?[A-Z0-9_]*(?:SECRET|PASSWORD|TOKEN|API_KEY|PRIVATE_KEY)"
            r"[A-Z0-9_]*\s*=\s*)([^\r\n#]+)"
        ),
        r"\1[REDACTED_SECRET]",
    ),
)


class CodeAndEnvRedactor:
    """Deterministic redactor for PEM keys, DB DSNs, AWS keys, home paths, and .env secrets."""

    name: str = "code_and_env_secret"

    def redact(self, text: str) -> tuple[str, int]:
        current = text
        total_redactions = 0
        for pattern, replacement in _REDACTION_RULES:
            current, count = pattern.subn(replacement, current)
            total_redactions += count
        return current, total_redactions


@dataclass(frozen=True)
class CloudSanitizationResult:
    """Outcome of sanitize_for_cloud() without retaining raw secrets or PII."""

    allowed: bool
    sanitized_text: str
    wrapped_text: str
    redactions_count: int
    rejection_reason: str | None = None


def build_code_input_guard(
    *,
    external_untrusted: bool = False,
    max_chars: int = 32_000,
    max_lines: int = 600,
) -> InputGuard:
    """Build an InputGuard configured for source code and environment-safe cloud prompts."""
    config = GuardConfig(
        max_chars=max_chars,
        max_lines=max_lines,
        max_repeated_char_run=120,
        max_duplicate_line_ratio=0.90,
        min_lines_for_duplicate_check=4,
        block_prompt_injection=external_untrusted,
        redact_pii=True,
        wrap_untrusted_envelope=True,
        envelope_tag="untrusted_external" if external_untrusted else "repo_source",
    )
    return InputGuard(
        config=config,
        redactors=(CodeAndEnvRedactor(), *default_redactors()),
    )


def sanitize_for_cloud(
    text: str,
    *,
    external_untrusted: bool = False,
    max_chars: int = 32_000,
    max_lines: int = 600,
) -> CloudSanitizationResult:
    """Inspect, redact secrets/PII, and envelope-wrap code or text for cloud dispatch."""
    res = build_code_input_guard(
        external_untrusted=external_untrusted,
        max_chars=max_chars,
        max_lines=max_lines,
    ).inspect(text)
    if not res.allowed:
        return CloudSanitizationResult(
            allowed=False,
            sanitized_text="",
            wrapped_text="",
            redactions_count=0,
            rejection_reason=res.rejection_reason or "rejected",
        )
    return CloudSanitizationResult(
        allowed=True,
        sanitized_text=res.sanitized_text,
        wrapped_text=res.wrapped_text,
        redactions_count=res.redactions.total_redactions,
    )
