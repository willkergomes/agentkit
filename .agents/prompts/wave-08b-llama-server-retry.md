Execute **Wave 08B — `LlamaServerClient`, `RetrySamplingPolicy`, and `OpenAICompatibleRESTProvider` KV-Cache / Fallback Enhancements** for `D:\Projects\api\agentkit` (baseline `v0.4.0`).

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-08b-llama-server-retry.md` — save this exact 3-block wave prompt verbatim.
2. `src/agentkit/budget/retry.py` (`<= 120` lines)
3. `src/agentkit/budget/providers/llama_server.py` (`<= 450` lines)
4. `tests/budget/test_retry.py`
5. `tests/budget/test_llama_server.py`

### Files to Update
1. `src/agentkit/budget/providers/openai_compat_rest.py`
2. `src/agentkit/budget/providers/__init__.py`
3. `src/agentkit/budget/__init__.py`
4. `tests/budget/test_openai_compat_rest.py`
5. `docs/SYNC_CONTEXT.md`

### Out of Scope (DO NOT TOUCH)
- Do NOT create `src/agentkit/budget/tiered.py` yet (that is Wave 08C).
- Do NOT touch `pyproject.toml`, `src/agentkit/__init__.py` (keep version `0.4.0` until Wave 08C), `safety/`, `structured/`, `batch/`, `media/`, `evals/`, `tools/`, `examples/`, `.github/`, or any other test files.
- Do NOT run `git push` and do NOT create Git tags.

---

## Block 2 — Exact Contracts & Edge Cases

1. **`src/agentkit/budget/retry.py`** (pure stdlib, `<= 120` lines):
   - `SamplingParams` (`@dataclass(frozen=True)`):
     - `temperature: float`
     - `seed: int | None = None`
   - `RetrySamplingPolicy` (`@dataclass(frozen=True)`):
     - `base_temperature: float = 0.1`
     - `temperature_step: float = 0.1`
     - `max_temperature: float = 0.35`
     - `base_seed: int | None = 42`
     - `seed_step: int = 1`
     - `__post_init__`: validate `0.0 <= base_temperature <= max_temperature` and `temperature_step >= 0.0` (raise `ValueError` otherwise).
     - `for_attempt(self, attempt_no: int) -> SamplingParams`:
       - `attempt = max(1, int(attempt_no))`
       - If `attempt == 1`: `SamplingParams(temperature=self.base_temperature, seed=self.base_seed)`
       - Else (`attempt >= 2`):
         - `temp = round(min(self.max_temperature, self.base_temperature + self.temperature_step * (attempt - 1)), 4)`
         - `seed = None if self.base_seed is None else self.base_seed + self.seed_step * attempt`
         - Return `SamplingParams(temperature=temp, seed=seed)`

2. **`src/agentkit/budget/providers/openai_compat_rest.py`** (100% backwards-compatible, stdlib-only):
   - Add optional keyword arg to `OpenAICompatibleRESTProvider.__init__`: `fallback_on_response_format_error: bool = False`.
   - In `build_payload()`:
     - Support optional keys in `spec.metadata`:
       - `"cache_prompt"`: if present and not `None`, set `payload["cache_prompt"] = bool(meta["cache_prompt"])`.
       - `"seed"`: if present and not `None`, set `payload["seed"] = int(meta["seed"])`.
       - `"stop"`: if present and non-empty (`isinstance(stop, Sequence) and not isinstance(stop, (str, bytes))`), set `payload["stop"] = [str(s) for s in stop]`.
   - In `invoke()`:
     - When `self._fallback_on_response_format_error` is `True` and `"response_format"` is in the payload, if the initial request raises `urllib.error.HTTPError` with `exc.code in (400, 422)`, perform **exactly 1** retry with `"response_format"` popped from the payload. If that retry also fails, classify and raise `ProviderCallError` normally.
   - In `_parse_response()`:
     - Keep existing `prompt_tokens_details.cached_tokens` logic; when that value is `0`/absent, fall back to `int(timings["cache_n"])` if `isinstance(raw.get("timings"), Mapping)` and `timings.get("cache_n") is not None` (clamped `>= 0`, and `uncached_input = max(0, prompt_tokens - cached_tokens)`).

3. **`src/agentkit/budget/providers/llama_server.py`** (pure Python 3.11+ stdlib — **ZERO** `httpx` import anywhere in `src/agentkit/`, `<= 450` lines):
   - Constants:
     - `DEFAULT_LLAMA_BASE_URL = "http://127.0.0.1:8080/v1"`
     - `DEFAULT_UNATTENDED_TIMEOUT_SECONDS = 180.0`
     - `DEFAULT_UNATTENDED_MAX_TOKENS = 1536`
   - Transport contracts:
     - `HttpResponse` (`@dataclass(frozen=True)`): `status_code: int`, `body: bytes`, `headers: Mapping[str, str] = field(default_factory=dict)` with helper `.json() -> Any` decoding UTF-8 JSON.
     - `@runtime_checkable class HttpTransport(Protocol)`: `request(self, method: str, url: str, *, json_body: Mapping[str, Any] | None = None, headers: Mapping[str, str] | None = None, timeout: float = 30.0) -> HttpResponse`.
     - Internal stdlib `urllib.request` transport used by default when `http_client is None`, and duck-typed adapter when `http_client` is provided:
       - If `isinstance(http_client, HttpTransport)`: call `http_client.request(...)`.
       - Else (duck-typed `httpx.Client` / compatible object with `.get(url, ...)` and `.post(url, json=..., ...)`): call `.get(url, headers=..., timeout=timeout)` or `.post(url, json=json_body, headers=..., timeout=timeout)` and wrap `.status_code`, `.content` (or `.text.encode("utf-8")`), `.headers` into `HttpResponse`. Catch `OSError` / `TimeoutError` / non-stdlib client exceptions cleanly without importing `httpx`!
   - Frozen dataclasses:
     - `ServerProps(n_ctx: int, total_slots: int = 1, model_path: str = "")`
     - `SlotTelemetry(slot_id: int, state: str, n_ctx: int, kv_cached_tokens: int, tokens_per_sec: float | None = None)`
     - `ServerLiveTelemetry(online: bool, model: str = "", n_ctx: int = 0, total_slots: int = 0, busy_slots: int = 0, kv_cached_tokens: int = 0, tokens_per_sec: float | None = None, slots: tuple[SlotTelemetry, ...] = ())`
     - `LlmInvocationResult(ok: bool, text: str, model: str, input_tokens: int = 0, cached_input_tokens: int = 0, output_tokens: int = 0, tokens_per_sec: float | None = None, latency_ms: int = 0, error: str | None = None)`
   - `LlamaServerClient`:
     - `__init__(self, *, base_url=DEFAULT_LLAMA_BASE_URL, model="local-model", timeout_seconds=DEFAULT_UNATTENDED_TIMEOUT_SECONDS, api_key: str | None = None, http_client: Any | None = None, default_temperature: float = 0.1, default_seed: int | None = None, cache_prompt: bool = True)`.
     - Security invariant: send `Authorization: Bearer <api_key>` header ONLY when `api_key` is non-empty; never put keys in URLs.
     - `with_sampling(self, params: SamplingParams) -> LlamaServerClient`: returns a lightweight clone with `default_temperature=params.temperature`, `default_seed=params.seed` reusing the same `base_url`, `model`, `timeout_seconds`, `api_key`, `http_client`, `cache_prompt`.
     - `check_health(self, *, timeout_seconds: float = 5.0) -> bool`: tries `{base_url}/models` then `{origin}/health`; returns `True` on 2xx, `False` on any error.
     - `get_props(self, *, timeout_seconds: float = 3.0) -> ServerProps | None`: fetches `{origin}/props`; parses `default_generation_settings.n_ctx` (fallback top-level `n_ctx`), `total_slots` (>= 1), `model_path` (fallback `default_generation_settings.model`); returns `None` on any error or invalid/non-positive `n_ctx`.
     - `count_tokens(self, text: str, *, timeout_seconds: float = 5.0) -> int | None`: POST `{origin}/tokenize` with `{"content": text}`; returns `len(data["tokens"])` or `None` on error.
     - `get_live_telemetry(self, *, timeout_seconds: float = 2.0) -> ServerLiveTelemetry`: fetches `get_props()` + `{origin}/slots`; degrades safely when `/slots` fails (`online=True` if props or `check_health()` succeeds, `online=False` if all fail); aggregates `busy_slots`, `kv_cached_tokens`, average `tokens_per_sec`, `n_ctx`, `total_slots`, `slots`.
     - `infill(self, prefix: str, suffix: str, *, max_tokens: int = 256, temperature: float | None = None, stop: Sequence[str] | None = None, timeout_seconds: float | None = None) -> LlmInvocationResult`: POST `{origin}/infill` with `input_prefix`, `input_suffix`, `n_predict`, `temperature`, `cache_prompt=True`, optional `stop`; never raises on network/HTTP/parse errors (returns `LlmInvocationResult(ok=False, error=...)`).
     - `chat(self, system_prompt: str, user_prompt: str, *, max_tokens: int = DEFAULT_UNATTENDED_MAX_TOKENS, timeout_seconds: float | None = None, temperature: float | None = None, cache_prompt: bool | None = None, response_format: Mapping[str, Any] | None = None, seed: int | None = None, stop: Sequence[str] | None = None) -> LlmInvocationResult`: POST `{base_url}/chat/completions`; sends `cache_prompt: true` when enabled, optional `seed`, `stop`, `response_format`; performs **exactly 1** fallback retry without `response_format` on HTTP `400` or `422`; extracts `prompt_tokens`, `completion_tokens`, `cached_input_tokens` (`timings.cache_n` or `usage.prompt_tokens_details.cached_tokens`), `tokens_per_sec` (`timings.predicted_per_second` or fallback `out_tok / (latency_ms / 1000.0)`), `latency_ms`; never raises on network/timeout/HTTP/parse errors.

4. **Re-exports & `docs/SYNC_CONTEXT.md`:**
   - Export `DEFAULT_LLAMA_BASE_URL`, `DEFAULT_UNATTENDED_MAX_TOKENS`, `DEFAULT_UNATTENDED_TIMEOUT_SECONDS`, `HttpResponse`, `HttpTransport`, `LlamaServerClient`, `LlmInvocationResult`, `ServerLiveTelemetry`, `ServerProps`, `SlotTelemetry` in `src/agentkit/budget/providers/__init__.py` (sorted `__all__`).
   - Export `RetrySamplingPolicy`, `SamplingParams` (and `LlamaServerClient` or keep provider exports consistent with `budget/__init__.py` — export `RetrySamplingPolicy`, `SamplingParams` in `src/agentkit/budget/__init__.py`, sorted `__all__`).
   - Update `docs/SYNC_CONTEXT.md` marking Wave 08B `[x]`.

5. **Offline Unit Tests (`>= 90%` coverage):**
   - `tests/budget/test_retry.py`: attempt 1 deterministic, attempts 2..N temperature progression & cap, seed progression & `base_seed=None`, invalid config `ValueError`, `attempt <= 0` clamped to 1.
   - `tests/budget/test_openai_compat_rest.py`: test `cache_prompt`, `seed`, `stop` metadata, `timings.cache_n` fallback, `fallback_on_response_format_error=True` single retry on 400/422 (and failure if retry also fails, and no retry when `False`).
   - `tests/budget/test_llama_server.py`: test `check_health` (`/models` and `/health` fallback and offline), `get_props` (nested/top-level/invalid/offline), `count_tokens`, `get_live_telemetry` (full slots, degraded `/slots` 404 with props online, fully offline), `infill` (success + offline error), `chat` (`cache_prompt`, `timings.cache_n`, `tokens_per_sec`, `seed`, `stop`, single 400/422 `response_format` fallback, connection/timeout/parse errors, `Authorization` header only when `api_key` set, `with_sampling`), AND test BOTH `HttpTransport` fake AND a duck-typed `httpx.Client`-shaped fake (`.get`/`.post`) AND default stdlib `urllib` path (via monkeypatched `urllib.request.urlopen`).

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. Wheel `--no-deps` smoke check in `python -I` verifying zero deps and importing `RetrySamplingPolicy`, `SamplingParams` from `agentkit.budget` and `LlamaServerClient`, `HttpTransport`, `ServerLiveTelemetry` from `agentkit.budget.providers` (clean up temp artifacts before committing).

Then create **1 atomic English Conventional Commit**:
- Message: `feat(budget): add LlamaServerClient, RetrySamplingPolicy, and OpenAI-compat KV-cache/fallback support`
- Do NOT `git push` and do NOT create tags.

Report back with:
- **(a) Files**: modified and created files (with line counts of new `src/` files).
- **(b) Verification**: exact command outputs, test counts, coverage %, mypy, ruff, and wheel check results.
- **(c) Summary**: edge cases/fixes, commit hash, and `git status -sb`.
