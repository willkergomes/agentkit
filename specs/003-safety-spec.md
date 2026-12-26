# Spec 003 — `agentkit.safety`

Deterministic, zero-token input validation, prompt-injection detection, defensive XML envelope escaping, and checksum-validated PII/secret redaction.

## 1. Protocols (`protocols.py`)

- `TextRedactor`: `name: str`, `redact(text: str) -> tuple[str, int]` (returns `(sanitized_text, redaction_count)`).
- `InjectionDetector`: `detect(text: str) -> tuple[str, ...]` (returns matched signal flag names).

## 2. Models & Rejection Reasons (`models.py`)

- `GuardRejectionReason`: `Literal["empty_input", "max_chars_exceeded", "max_lines_exceeded", "spam_repetition", "prompt_injection"]`.
- `RedactionResult`: `sanitized_text: str`, `counts_by_kind: Mapping[str, int]`, property `total_redactions -> int`.
- `GuardConfig`:
  - `max_chars: int = 4_000` (`> 0`)
  - `max_lines: int = 80` (`> 0`)
  - `allow_empty: bool = False`
  - `max_repeated_char_run: int = 24` (`>= 4`)
  - `max_duplicate_line_ratio: float = 0.7` (`0.0 < ratio <= 1.0`)
  - `min_lines_for_duplicate_check: int = 4` (`>= 2`)
  - `block_prompt_injection: bool = True`
  - `redact_pii: bool = True`
  - `wrap_untrusted_envelope: bool = True`
  - `envelope_tag: str = "untrusted_input"` (validated against `^[A-Za-z][A-Za-z0-9_]*$`)
- `GuardResult`: `allowed`, `sanitized_text`, `wrapped_text`, `rejection_reason`, `rejection_detail`, `redactions: RedactionResult`, `flags: tuple[str, ...]`.

## 3. Injection Detection & XML Envelope (`guard.py`)

- `RegexInjectionDetector`: 0-token regex detector covering EN and PT-BR prompt-injection and exfiltration markers:
  - `ignore_instructions`, `ignore_instructions_pt`, `disregard_system_prompt`, `reveal_system_prompt`, `reveal_system_prompt_pt`, `exfiltrate`, `jailbreak`, `developer_mode`.
- `wrap_untrusted_text(text: str, *, tag: str = "untrusted_input") -> str`:
  - Escapes any literal closing tag `</tag>` (case-insensitive, allowing optional inner whitespace) to `&lt;/...>` so untrusted input cannot break out of `<tag>\n...\n</tag>`.
- `InputGuard.inspect(raw_text: str) -> GuardResult`:
  1. Empty/whitespace check (`empty_input` unless `allow_empty=True`).
  2. `max_chars` check (`max_chars_exceeded`).
  3. `max_lines` check (`max_lines_exceeded`).
  4. Repeated-character run and duplicate-line ratio spam checks (`spam_repetition`).
  5. `InjectionDetector.detect()` (`prompt_injection` when `block_prompt_injection=True` and flags are non-empty).
  6. PII/secret redaction (`redact_text()` when `redact_pii=True`).
  7. Defensive XML envelope wrapping (`wrap_untrusted_text()` when `wrap_untrusted_envelope=True`).

## 4. Validated PII & Secret Redactors (`redactors.py`)

Ordered via `default_redactors()` (longer structured tokens before phone patterns):
1. `SecretTokenRedactor` (`name="secret_token"`): OpenAI `sk-...`, Google `AIza...`, GitHub `ghp_...`/`github_pat_...`, `Bearer ...` -> `[REDACTED_SECRET]`.
2. `EmailRedactor` (`name="email"`) -> `[REDACTED_EMAIL]`.
3. `CreditCardRedactor` (`name="credit_card"`): 13–19 digits passing Luhn checksum -> `[REDACTED_CARD]`.
4. `CnpjRedactor` (`name="cnpj"`): 14-digit Brazilian CNPJ passing check-digit validation -> `[REDACTED_CNPJ]`.
5. `CpfRedactor` (`name="cpf"`): 11-digit Brazilian CPF passing check-digit validation (rejecting repeated-digit sequences) -> `[REDACTED_CPF]`.
6. `PhoneRedactor` (`name="phone"`): 10–15 digit international/BR phone numbers without matching prices or dates -> `[REDACTED_PHONE]`.

Helpers: `default_redactors()`, `redact_text(text, redactors=None) -> RedactionResult`.

## 5. Zero-Raw-Secret Security Invariant

`RedactionResult` and `GuardResult` MUST NEVER store or return raw secrets or matched PII substrings—only `sanitized_text`, `wrapped_text`, and aggregate integer counts in `counts_by_kind`.

## 6. Code & Environment Redaction (`code.py`, `v0.5.0`)

- `CodeAndEnvRedactor` (`name="code_and_env_secret"`, satisfies `TextRedactor`):
  - Applies deterministic regex redactions in safe order and returns `(sanitized_text, total_redactions)` without storing raw secrets:
    1. PEM private key blocks (`-----BEGIN ... PRIVATE KEY-----...-----END ... PRIVATE KEY-----`) -> `[REDACTED_PEM_KEY]`
    2. Database DSNs with credentials (`postgres`/`postgresql`/`mysql`/`mariadb`/`redis`/`rediss`/`mongodb`/`mongodb+srv`) -> `[REDACTED_DSN]`
    3. AWS access keys (`AKIA...` / `ASIA...`) -> `[REDACTED_AWS_KEY]`
    4. Windows user home paths (`<drive>:\Users\<user>...`) -> `[REDACTED_LOCAL_PATH]`
    5. POSIX user home paths (`/(home|Users)/<user>...`) -> `[REDACTED_LOCAL_PATH]`
    6. `.env` secret assignments (`SECRET`/`PASSWORD`/`TOKEN`/`API_KEY`/`PRIVATE_KEY`, optional `export`) -> `\1[REDACTED_SECRET]` (preserving variable name and trailing `#` inline comments).
- `CloudSanitizationResult` (`@dataclass(frozen=True)`): `allowed`, `sanitized_text`, `wrapped_text`, `redactions_count`, `rejection_reason: str | None = None`.
- `build_code_input_guard(*, external_untrusted: bool = False, max_chars: int = 32_000, max_lines: int = 600) -> InputGuard`:
  - Uses `GuardConfig` tuned for source code (`max_repeated_char_run=120`, `max_duplicate_line_ratio=0.90`, `min_lines_for_duplicate_check=4`, `block_prompt_injection=external_untrusted`, `envelope_tag="untrusted_external"` if `external_untrusted` else `"repo_source"`) with `redactors=(CodeAndEnvRedactor(), *default_redactors())`.
- `sanitize_for_cloud(text: str, *, external_untrusted: bool = False, max_chars: int = 32_000, max_lines: int = 600) -> CloudSanitizationResult`:
  - Runs `build_code_input_guard(...).inspect(text)` and returns a `CloudSanitizationResult` (with empty text and `redactions_count=0` on rejection).
