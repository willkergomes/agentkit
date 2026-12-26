Execute **Wave 08A — `v0.5.0` Specs, `agentkit.safety.code`, and `agentkit.structured` Fence Strippers** for `D:\Projects\api\agentkit` (baseline `v0.4.0`).

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-08a-specs-safety-structured.md` — save this exact 3-block wave prompt verbatim.
2. `src/agentkit/safety/code.py`
3. `tests/safety/test_code_redactor.py`

### Files to Update
1. `specs/001-budget-spec.md`
2. `specs/002-structured-spec.md`
3. `specs/003-safety-spec.md`
4. `src/agentkit/safety/__init__.py`
5. `src/agentkit/structured/extractor.py`
6. `src/agentkit/structured/__init__.py`
7. `tests/structured/test_extractor.py`
8. `docs/SYNC_CONTEXT.md`

### Out of Scope (DO NOT TOUCH)
- Do NOT touch `src/agentkit/budget/`, `src/agentkit/batch/`, `src/agentkit/media/`, `src/agentkit/evals/`, `pyproject.toml`, `src/agentkit/__init__.py` (keep version at `0.4.0` until Wave 08C), `tools/`, `examples/`, `.github/`, or any other test files.
- Do NOT run `git push` and do NOT create Git tags.

---

## Block 2 — Exact Contracts & Edge Cases

1. **`src/agentkit/safety/code.py`** (pure Python 3.11+ stdlib, zero cross-subpackage imports, `<= 200` lines):
   - `CodeAndEnvRedactor` (satisfies `TextRedactor` protocol):
     - `name: str = "code_and_env_secret"`
     - `redact(self, text: str) -> tuple[str, int]`: applies deterministic regex redactions in safe order and returns `(sanitized_text, total_redactions)` without storing raw secrets:
       1. PEM private key blocks: `-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----` (`re.DOTALL`) -> `[REDACTED_PEM_KEY]`
       2. DB DSNs with credentials: `\b(?:postgres(?:ql)?|mysql|mariadb|redis|rediss|mongodb(?:\+srv)?)://[^:\s/@]+:[^@\s]+@[^\s'\")\]>]+` (`re.IGNORECASE`) -> `[REDACTED_DSN]`
       3. AWS access keys: `\b(?:AKIA|ASIA)[0-9A-Z]{16}\b` -> `[REDACTED_AWS_KEY]`
       4. Windows user home paths: `[A-Za-z]:\\Users\\[^\\\s'"`]+(?:\\[^\s'"`]+)*` -> `[REDACTED_LOCAL_PATH]`
       5. POSIX user home paths: `/(?:home|Users)/[^/\s'"`]+(?:/[^\s'"`]+)*` -> `[REDACTED_LOCAL_PATH]`
       6. `.env` secret assignments: `(?im)^(\s*(?:export\s+)?[A-Z0-9_]*(?:SECRET|PASSWORD|TOKEN|API_KEY|PRIVATE_KEY)[A-Z0-9_]*\s*=\s*)([^\r\n#]+)` -> `\1[REDACTED_SECRET]` (preserves variable name and trailing inline `#` comment if any).
   - `CloudSanitizationResult` (`@dataclass(frozen=True)`):
     - `allowed: bool`
     - `sanitized_text: str`
     - `wrapped_text: str`
     - `redactions_count: int`
     - `rejection_reason: str | None = None`
   - `build_code_input_guard(*, external_untrusted: bool = False, max_chars: int = 32_000, max_lines: int = 600) -> InputGuard`:
     - Uses `GuardConfig(max_chars=max_chars, max_lines=max_lines, max_repeated_char_run=120, max_duplicate_line_ratio=0.90, min_lines_for_duplicate_check=4, block_prompt_injection=external_untrusted, redact_pii=True, wrap_untrusted_envelope=True, envelope_tag="untrusted_external" if external_untrusted else "repo_source")`
     - Passes `redactors=(CodeAndEnvRedactor(), *default_redactors())`.
   - `sanitize_for_cloud(text: str, *, external_untrusted: bool = False, max_chars: int = 32_000, max_lines: int = 600) -> CloudSanitizationResult`:
     - Runs `build_code_input_guard(...).inspect(text)`.
     - On rejection: returns `CloudSanitizationResult(allowed=False, sanitized_text="", wrapped_text="", redactions_count=0, rejection_reason=res.rejection_reason or "rejected")`.
     - On allow: returns `CloudSanitizationResult(allowed=True, sanitized_text=res.sanitized_text, wrapped_text=res.wrapped_text, redactions_count=res.redactions.total_redactions)`.
   - Re-export `CloudSanitizationResult`, `CodeAndEnvRedactor`, `build_code_input_guard`, `sanitize_for_cloud` in `src/agentkit/safety/__init__.py` (keep `__all__` alphabetically sorted for `ruff` `RUF022`).

2. **`src/agentkit/structured/extractor.py`** (100% additive, zero breaking changes to `extract_json` / `strip_thinking_blocks`):
   - `strip_thinking_and_fences(text: str, *, languages: Sequence[str] | None = None) -> str`:
     - Calls `strip_thinking_blocks(text).strip()` (handles both closed `<think>...</think>` and trailing unclosed `<think>`).
     - Searches for a fenced markdown block (` ```<lang>\n...``` `). When `languages` is `None`, matches any optional language label (`[A-Za-z0-9_+-]*`); when `languages` is provided, matches only those language tags (case-insensitive, escaped with `re.escape`) or an unlabeled fence.
     - If matched, returns the inner block `.strip()`.
     - Otherwise falls back to stripping leading opening fence line (`lines[0].strip().startswith("```")`) and trailing closing fence line (`lines[-1].strip() == "```"`), returning `"\n".join(lines).strip()`.
   - `strip_thinking_and_outer_fences(text: str) -> str`:
     - Calls `strip_thinking_blocks(text).strip()`.
     - Strips ONLY outer markdown fences when `len(lines) >= 2 and lines[0].strip().startswith("```") and lines[-1].strip() == "```"`, preserving inner fenced code blocks (ideal for Markdown documentation outputs).
   - Re-export `strip_thinking_and_fences` and `strip_thinking_and_outer_fences` in `src/agentkit/structured/__init__.py` (keep `__all__` sorted).

3. **Spec-Driven Updates (`specs/001`, `specs/002`, `specs/003`):**
   - `specs/001-budget-spec.md`: add concise `v0.5.0` contract sections for:
     - `OpenAICompatibleRESTProvider` enhancements (`cache_prompt`, `seed`, `stop` in `spec.metadata`, `timings.cache_n` fallback, optional single retry without `response_format` on HTTP `400`/`422`);
     - `agentkit.budget.providers.llama_server` (`HttpResponse`, `HttpTransport` duck-typed stdlib `urllib` + `httpx.Client`/`MockTransport`, `ServerProps`, `SlotTelemetry`, `ServerLiveTelemetry`, `LlmInvocationResult`, `LlamaServerClient` with `/health`, `/models`, `/props`, `/tokenize`, `/slots`, `/infill`, `chat()`);
     - `agentkit.budget.retry` (`SamplingParams`, `RetrySamplingPolicy`);
     - `agentkit.budget.tiered` (`TierLaneConfig`, `PromptSanitizer` protocol, `TieredBudgetRouter` strict per-tier routing over shared `QuotaLedger`).
   - `specs/002-structured-spec.md`: add `strip_thinking_and_fences` and `strip_thinking_and_outer_fences` under Section 1.
   - `specs/003-safety-spec.md`: add Section 6 documenting `CodeAndEnvRedactor`, `CloudSanitizationResult`, `build_code_input_guard`, and `sanitize_for_cloud`.

4. **Offline Unit Tests:**
   - `tests/safety/test_code_redactor.py`: cover PEM keys, Postgres/Redis/Mongo DSNs, AWS `AKIA`/`ASIA` keys, `.env` `export` and regular secrets (preserving key names + inline `#` comments), Windows & POSIX home paths, `TextRedactor` protocol conformance, zero raw secrets in result, `build_code_input_guard(external_untrusted=False)` allowing repo source with code patterns while redacting secrets, `sanitize_for_cloud(external_untrusted=True)` blocking prompt injection and escaping `</untrusted_external>`, and `max_chars` rejection.
   - `tests/structured/test_extractor.py`: add tests for `strip_thinking_and_fences` (closed `<think>`, unclosed `<think>`, python/generic fence, `languages=("python", "py")` filter, bare outer fence fallback, plain text without fences) and `strip_thinking_and_outer_fences` (preserving inner code blocks inside outer ` ```markdown ... ``` `).

5. **`docs/SYNC_CONTEXT.md`:**
   - Add Wave 08A marked `[x]` to `## Wave Checklist`.

---

## Block 3 — Verification Gate

Run all checks in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. Wheel `--no-deps` smoke check: build/install wheel in a temp venv or `python -I` verifying zero deps and importing `CodeAndEnvRedactor`, `sanitize_for_cloud` from `agentkit.safety` and `strip_thinking_and_fences`, `strip_thinking_and_outer_fences` from `agentkit.structured` (clean up temp artifacts before committing).

Then create **1 atomic English Conventional Commit**:
- Message: `feat(safety,structured): add CodeAndEnvRedactor, code fence strippers, and v0.5.0 specs`
- Do NOT `git push` and do NOT create tags.

Report back with:
- **(a) Files**: modified and created files.
- **(b) Verification**: exact command outputs, test counts, coverage %, mypy, ruff, and wheel check results.
- **(c) Summary**: any edge cases/fixes, commit hash, and `git status -sb`.
