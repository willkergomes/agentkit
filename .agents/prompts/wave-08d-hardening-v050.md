Execute **Wave 08D — Pre-Release Hardening & Audit (`v0.5.0`)** for `D:\Projects\api\agentkit`.

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-08d-hardening-v050.md` — save this exact 3-block wave prompt verbatim.

### Files to Update (Hardening, Regression Tests & Governance Notes Only)
1. `tests/test_vendor.py` — extend isolated `python -I` vendoring smoke checks to also import `v0.5.0` symbols (`LlamaServerClient`, `RetrySamplingPolicy`, `TieredBudgetRouter`, `CodeAndEnvRedactor`, `sanitize_for_cloud`, `strip_thinking_and_fences`, `strip_thinking_and_outer_fences`).
2. `tests/budget/test_llama_server.py`, `tests/budget/test_tiered.py`, and/or `tests/safety/test_code_redactor.py` — add targeted hardening/regression tests for any uncovered edge cases from Block 2 (including an end-to-end composition test connecting `sanitize_for_cloud` via a thin adapter to `TieredBudgetRouter`'s `PromptSanitizer` protocol).
3. `.agents/EXECUTOR.md` — add a concise note under the wheel smoke check reminding executors to use standard PEP 517 wheel build (not `--no-build-isolation` when `wheel` is not installed in `.venv`).
4. `docs/SYNC_CONTEXT.md` — mark Wave 08D (`Pre-Release Hardening v0.5.0`) `[x]`.
5. *(Only if the audit uncovers a real defect in `v0.5.0` code: surgical fix in the affected `src/agentkit/` file while keeping all line caps `<= 450`/`500` and zero breaking changes.)*

### Out of Scope (DO NOT TOUCH)
- No new features; do NOT change version (`0.5.0`); do NOT touch `pyproject.toml`, `src/agentkit/__init__.py`, `tools/vendor.py`, `examples/simulate_routing.py`, or `.github/`.
- Do NOT run `git push` and do NOT create Git tags.

---

## Block 2 — Audit & Hardening Checklist

1. **Backwards Compatibility (`wenna-web` `v0.4.0` -> `v0.5.0`):**
   - Verify all `v0.4.0` public exports and signatures used by `wenna-web` (`GuardedBudgetRouter`, `ActorQuotaGuard`, `PlanRegistry`, `OpenAICompatibleRESTProvider`, `GeminiRESTProvider`, `InputGuard`, `extract_json`, `DefaultPayloadMerger`) remain 100% compatible, and `OpenAICompatibleRESTProvider` defaults to `fallback_on_response_format_error=False`.
2. **Security & Resilience Edge Cases (`v0.5.0`):**
   - `LlamaServerClient`: verify `api_key` never leaks into request URLs or `LlmInvocationResult.error`; verify `base_url` with/without `/v1` or trailing `/` resolves `_origin_url` cleanly; verify `chat()` and `infill()` never raise on malformed/empty/non-dict JSON responses.
   - `CodeAndEnvRedactor` & `sanitize_for_cloud`: verify raw secrets never appear in `CloudSanitizationResult` and closing tags `</repo_source>` / `</untrusted_external>` are escaped.
   - `TieredBudgetRouter`: add an end-to-end test in `tests/budget/test_tiered.py` (or a dedicated test function) wiring `agentkit.safety.sanitize_for_cloud` into `TieredBudgetRouter` through a thin `PromptSanitizer` adapter — proving zero cross-subpackage imports in `src/` while validating real composition.
3. **Quality, Warnings & Packaging:**
   - Run `pytest -W default` to check for any unexpected deprecation/resource warnings.
   - Verify `tools/vendor.py` smoke test (`budget`+`safety`+`structured`), `examples/simulate_routing.py`, and isolated wheel `--no-deps` install for `agentkit-0.5.0-py3-none-any.whl` across all 6 subpackages.

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest -W default --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. `.\.venv\Scripts\python.exe examples/simulate_routing.py`
5. Wheel `--no-deps` smoke check in `python -I` for `agentkit-0.5.0-py3-none-any.whl` importing all 6 subpackages + `v0.5.0` symbols (clean up temp artifacts before committing).

Then create **1 atomic English Conventional Commit**:
- Message: `chore(release): harden v0.5.0 edge cases, vendoring smoke tests, and executor notes`
- Do NOT `git push` and do NOT create tags.

Report back with:
- **(a) Files**: modified and created files.
- **(b) Verification**: exact command outputs, test counts, warnings check, coverage %, mypy, ruff, simulation, and wheel check results.
- **(c) Summary**: audit findings, fixes (if any), commit hash, and `git status -sb`.
