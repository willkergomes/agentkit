Execute **Wave 09 — `agentkit v0.5.1` Patch Release (`httpx.Client` `HttpTransport` Signature Fix, PEP 561 `py.typed`, PEP 639 License, Error Prefix)** for `D:\Projects\api\agentkit`.

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-09-v051-patch.md` — save this exact 3-block wave prompt verbatim.
2. `src/agentkit/py.typed` — empty PEP 561 marker file.

### Files to Update
1. `src/agentkit/budget/providers/llama_server.py` (keep `<= 465` lines `<= 500`)
2. `tests/budget/test_llama_server.py`
3. `pyproject.toml`
4. `src/agentkit/__init__.py`
5. `CITATION.cff`
6. `specs/000-architecture-and-modules.md`
7. `docs/SYNC_CONTEXT.md`

### Out of Scope (DO NOT TOUCH)
- Do NOT touch any other modules under `src/agentkit/`, `tools/`, `examples/`, `.github/`, or any other test files.
- Keep `name = "agentkit"` in `pyproject.toml`.
- Do NOT run `git push` and do NOT create Git tags yet.

---

## Block 2 — Exact Contracts & Edge Cases

1. **Bug 1 Fix in `src/agentkit/budget/providers/llama_server.py`:**
   - Import `inspect` (stdlib).
   - Add helper:
     ```python
     def _is_native_transport(client: Any) -> bool:
         req = getattr(client, "request", None)
         if not callable(req):
             return False
         try:
             return "json_body" in inspect.signature(req).parameters
         except (TypeError, ValueError):
             return False
     ```
   - In `LlamaServerClient.__init__`: replace `isinstance(http_client, HttpTransport)` with `_is_native_transport(http_client)` so `httpx.Client` (which has `.request(method, url, *, json=...)` without `json_body`) is routed through `_DuckClientTransport(http_client)` instead of falsely matching `HttpTransport`.
   - Ensure `with_sampling()` continues to pass `http_client=self._http_client` so cloned clients also adapt `httpx.Client` cleanly.

2. **Improvement 4 in `src/agentkit/budget/providers/llama_server.py`:**
   - In `_safe_request()`:
     ```python
     except Exception as exc:
         msg = str(exc).strip()
         cls_name = exc.__class__.__name__
         detail = f"{cls_name}: {msg}" if msg and not msg.startswith(cls_name) else (msg or cls_name)
         raise OSError(detail) from exc
     ```
   - Preserves `self._redact_secret(...)` in `_fail()` and keeps all existing substring assertions passing.

3. **PEP 561 & PEP 639 Packaging (`src/agentkit/py.typed` & `pyproject.toml`):**
   - Create empty `src/agentkit/py.typed`.
   - In `pyproject.toml`:
     - Update `[build-system]` `requires = ["setuptools>=77.0"]`
     - Update `version = "0.5.1"` (keep `name = "agentkit"`)
     - Replace `license = { text = "MIT" }` with `license = "MIT"`
     - Add:
       ```toml
       [tool.setuptools.package-data]
       agentkit = ["py.typed"]
       ```
   - Bump version to `0.5.1` in `src/agentkit/__init__.py`, `CITATION.cff`, `specs/000-architecture-and-modules.md`, and `docs/SYNC_CONTEXT.md` (marking Wave 09 `[x]`).

4. **Unit Tests (`tests/budget/test_llama_server.py`):**
   - Add `_FakeHttpxClient` that implements `.request(self, method, url, *, json=None, headers=None, timeout=30.0)` (raising `TypeError` if unexpected `json_body` is passed, just like real `httpx.Client`) PLUS `.get()` and `.post()`.
   - Verify `LlamaServerClient(http_client=_FakeHttpxClient(...))` succeeds for `check_health()`, `get_props()`, `count_tokens()`, `get_live_telemetry()`, `infill()`, `chat()`, and `with_sampling()`.
   - Verify exception class prefix in `LlmInvocationResult.error` (e.g. custom `ReadTimeout("timed out")` -> `"ReadTimeout: timed out"`, custom `ConnectError("refused for secret-key")` -> `"ConnectError: refused for [REDACTED]"`).

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest -W default --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. Wheel `--no-deps` smoke check (standard PEP 517 build via `pip wheel . --no-deps`):
   - Verify NO `project.license` deprecation warning during wheel build;
   - Verify `agentkit/py.typed` is present inside `agentkit-0.5.1-py3-none-any.whl` (via Python `zipfile`);
   - Install `--no-deps --target <tmp>\site` and verify in `python -I` that `agentkit.__version__ == "0.5.1"` and `LlamaServerClient` imports cleanly;
   - Clean up all temp artifacts before committing.

Then create **1 atomic English Conventional Commit**:
- Message: `fix(budget,packaging): fix httpx.Client HttpTransport detection, add py.typed, and release v0.5.1`
- Do NOT `git push` and do NOT create Git tags yet.

Report back with:
- **(a) Files**: modified and created files (with line count of `llama_server.py`).
- **(b) Verification**: exact command outputs, test counts, warnings, coverage %, mypy, ruff, and wheel/`py.typed` check results.
- **(c) Summary**: edge cases/fixes, commit hash, and `git status -sb`.

## Scope Amendment
- Orchestrator approved adding `tests/test_vendor.py` to scope (updating `assert manifest["version"] == "0.5.0"` to `assert manifest["version"] == agentkit.__version__` so future version bumps do not break the vendoring test).
