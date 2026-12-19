"""agentkit.safety: 0-token InputGuard, validated PII redactors, and defensive XML envelopes."""

from .guard import InputGuard, RegexInjectionDetector, wrap_untrusted_text
from .models import GuardConfig, GuardRejectionReason, GuardResult, RedactionResult
from .protocols import InjectionDetector, TextRedactor
from .redactors import (
    CnpjRedactor,
    CpfRedactor,
    CreditCardRedactor,
    EmailRedactor,
    PhoneRedactor,
    SecretTokenRedactor,
    default_redactors,
    redact_text,
)

__all__ = [
    "CnpjRedactor",
    "CpfRedactor",
    "CreditCardRedactor",
    "EmailRedactor",
    "GuardConfig",
    "GuardRejectionReason",
    "GuardResult",
    "InjectionDetector",
    "InputGuard",
    "PhoneRedactor",
    "RedactionResult",
    "RegexInjectionDetector",
    "SecretTokenRedactor",
    "TextRedactor",
    "default_redactors",
    "redact_text",
    "wrap_untrusted_text",
]
