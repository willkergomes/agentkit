"""Offline unit tests for validated PII and secret redactors."""

from __future__ import annotations

from agentkit.safety import TextRedactor, default_redactors, redact_text

# Checksum-valid test fixtures (synthetic, non-real).
VALID_CPF_FMT = "529.982.247-25"
VALID_CPF_RAW = "52998224725"
INVALID_CPF = "123.456.789-00"
VALID_CNPJ_FMT = "11.222.333/0001-81"
VALID_CNPJ_RAW = "11222333000181"
INVALID_CNPJ = "11.222.333/0001-99"
VALID_LUHN_CARD = "4532 0151 1283 0366"
INVALID_LUHN_CARD = "4532 0151 1283 0367"


def test_default_redactors_conform_to_protocol() -> None:
    for r in default_redactors():
        assert isinstance(r, TextRedactor)


def test_redacts_valid_pii_and_secrets_with_exact_counts() -> None:
    raw = (
        f"key=sk-1234567890abcdef1234 gkey=AIzaSyDummyKeyValue123456789 "
        f"auth=Bearer tok_abcdef123456789012 "
        f"email=alice@example.com "
        f"card={VALID_LUHN_CARD} "
        f"cnpj={VALID_CNPJ_FMT} cnpj2={VALID_CNPJ_RAW} "
        f"cpf={VALID_CPF_FMT} cpf2={VALID_CPF_RAW} "
        f"tel=+55 (85) 99999-8888 tel2=(11) 98765-4321"
    )
    result = redact_text(raw)

    assert "sk-1234567890abcdef1234" not in result.sanitized_text
    assert "AIzaSyDummyKeyValue123456789" not in result.sanitized_text
    assert "tok_abcdef123456789012" not in result.sanitized_text
    assert "alice@example.com" not in result.sanitized_text
    assert VALID_LUHN_CARD not in result.sanitized_text
    assert VALID_CNPJ_FMT not in result.sanitized_text
    assert VALID_CNPJ_RAW not in result.sanitized_text
    assert VALID_CPF_FMT not in result.sanitized_text
    assert VALID_CPF_RAW not in result.sanitized_text
    assert "99999-8888" not in result.sanitized_text
    assert "98765-4321" not in result.sanitized_text

    assert result.counts_by_kind["secret_token"] == 3
    assert result.counts_by_kind["email"] == 1
    assert result.counts_by_kind["credit_card"] == 1
    assert result.counts_by_kind["cnpj"] == 2
    assert result.counts_by_kind["cpf"] == 2
    assert result.counts_by_kind["phone"] == 2
    assert result.total_redactions == 11
    # Never expose raw secrets in RedactionResult repr/counts.
    assert "sk-1234567890" not in repr(result)


def test_false_positive_guards_preserve_invalid_ids_prices_and_dates() -> None:
    raw = (
        f"cpf_invalido={INVALID_CPF} cnpj_invalido={INVALID_CNPJ} "
        f"pedido={INVALID_LUHN_CARD} preco=R$ 119,80 data=2026-12-18 "
        f"rep=000.000.000-00"
    )
    result = redact_text(raw)
    assert result.sanitized_text == raw
    assert result.total_redactions == 0
    assert result.counts_by_kind == {}
