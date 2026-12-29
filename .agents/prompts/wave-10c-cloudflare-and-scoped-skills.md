Execute **Wave 10C — Cloudflare AI Gateway Helper (`budget.providers.cloudflare`) & `SKILL.md` Bundles / `ScopedPromptRegistry` (`prompts.registry`)** for `D:\Projects\api\agentkit` (version stays `0.6.0`, pre-tag).

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-10c-cloudflare-and-scoped-skills.md` — save this exact 3-block wave prompt verbatim.
2. `src/agentkit/budget/providers/cloudflare.py` (`<= 160` lines)
3. `tests/budget/test_cloudflare.py`

### Files to Update
1. `src/agentkit/budget/providers/__init__.py` (re-export `cloudflare.py` symbols, sorted `__all__`)
2. `src/agentkit/prompts/registry.py` (keep `<= 340` lines `<= 500`)
3. `src/agentkit/prompts/__init__.py` (re-export `ScopedPromptRegistry`, `load_skill_bundles`, sorted `__all__`)
4. `tests/prompts/test_registry.py`
5. `specs/001-budget-spec.md`
6. `specs/005-prompts-spec.md`
7. `docs/SYNC_CONTEXT.md`
8. `README.md`

### Out of Scope (DO NOT TOUCH)
- Do NOT touch `pyproject.toml`, `src/agentkit/__init__.py` (keep `0.6.0`), `CITATION.cff`, `safety/`, `structured/`, `batch/`, `media/`, `evals/`, `tools/`, `examples/`, `.github/`, or any other files.
- Do NOT run `git push` and do NOT create Git tags.

---

## Block 2 — Exact Contracts & Edge Cases

1. **`src/agentkit/budget/providers/cloudflare.py`** (pure stdlib, zero cross-subpackage imports, `<= 160` lines):
   - Constants:
     - `CF_GATEWAY_HOST = "gateway.ai.cloudflare.com"`
     - `CF_GATEWAY_COMPAT_SCHEME = "cf-gateway://compat"`
     - `DEFAULT_CF_PROVIDER_SLUGS: Mapping[str, str]` = `{"gemini": "google-ai-studio/v1beta", "gemini_openai": "google-ai-studio/v1beta/openai", "groq": "groq", "openrouter": "openrouter/v1", "openai": "openai"}`
   - `CloudflareGatewayConfig` (`@dataclass(frozen=True)`):
     - `account_id: str`
     - `gateway_name: str`
     - `token: str = ""`
     - `transparent_proxy: bool = False`
     - Validate `account_id` and `gateway_name` in `__post_init__` using `re.compile(r"^[A-Za-z0-9_-]{1,64}$").fullmatch(...)` (raise `ValueError` on invalid segments — anti-SSRF / anti-path-traversal).
     - Property `base_prefix -> str`: `f"https://{CF_GATEWAY_HOST}/v1/{self.account_id}/{self.gateway_name}"`.
     - Property `compat_url -> str`: `f"{self.base_prefix}/compat"`.
   - Helper functions:
     - `is_cf_gateway_url(url: str) -> bool`: `(urlparse(url.strip()).hostname or "").strip().lower() == CF_GATEWAY_HOST`.
     - `resolve_cf_gateway_url(config: CloudflareGatewayConfig, provider_slug: str) -> str`:
       - Strip `provider_slug`; if lowercased key is in `DEFAULT_CF_PROVIDER_SLUGS`, use the mapped path.
       - Otherwise validate it is a clean relative path (non-empty, no `..`, no scheme `://`, no leading `/`, no whitespace, segments matching `^[A-Za-z0-9._-]+$`; raise `ValueError` otherwise).
       - Return `f"{config.base_prefix}/{resolved}"`.
     - `cf_gateway_headers_for_url(url: str, config: CloudflareGatewayConfig | None) -> dict[str, str]`:
       - Return `{"cf-aig-authorization": f"Bearer {config.token.strip()}"}` ONLY when `config is not None`, `config.token.strip()` is non-empty, AND `is_cf_gateway_url(url)` is `True`; otherwise `{}`.
     - `make_cf_gateway_opener(token: str, *, transport: Callable[..., Any] | None = None) -> Callable[..., Any]`:
       - Anti-SSRF opener compatible with `urllib.request.urlopen` (used by `GeminiRESTProvider(opener=...)` and `OpenAICompatibleRESTProvider(opener=...)`).
       - Uses `req.add_unredirected_header("cf-aig-authorization", f"Bearer {clean_token}")` ONLY when `clean_token` is non-empty, `isinstance(req, urllib.request.Request)`, AND `is_cf_gateway_url(req.full_url)` is `True` (never leaks token to redirects or non-Cloudflare hosts!).
   - Re-export `CF_GATEWAY_COMPAT_SCHEME`, `CF_GATEWAY_HOST`, `CloudflareGatewayConfig`, `DEFAULT_CF_PROVIDER_SLUGS`, `cf_gateway_headers_for_url`, `is_cf_gateway_url`, `make_cf_gateway_opener`, `resolve_cf_gateway_url` in `src/agentkit/budget/providers/__init__.py` (sorted `__all__`).

2. **`src/agentkit/prompts/registry.py`** (100% backwards-compatible, pure stdlib, `<= 340` lines):
   - Update `load_skill_markdown(path: Path, *, fallback_id: str | None = None) -> SkillSpec`:
     - Keep existing `skill_id` and `summary` behavior 100% intact.
     - Accept industry-standard `SKILL.md` frontmatter aliases:
       - Resolve `skill_id` as `frontmatter.get("skill_id") or frontmatter.get("name") or fallback_id` (and do NOT duplicate `name` or `description` into `metadata` when consumed as aliases!).
       - Resolve `summary` as `frontmatter.get("summary") or frontmatter.get("description")`.
   - Add `load_skill_bundles(directory: Path, *, filename: str = "SKILL.md") -> tuple[SkillSpec, ...]`:
     - Raise `FileNotFoundError` if `directory` does not exist or is not a directory.
     - Scan immediate subdirectories in case-insensitive sorted order (`sorted(directory.iterdir(), key=lambda p: p.name.lower())`); for each subdirectory containing `entry / filename` as a file, call `load_skill_markdown(skill_file, fallback_id=entry.name)` and return the tuple.
   - Add `ScopedPromptRegistry` (implements `PromptRegistry` protocol):
     - `__init__(self, scopes: Sequence[tuple[str, PromptRegistry]]) -> None`:
       - Validate `scopes` non-empty, each scope name non-empty stripped, and no duplicate scope names (`ValueError`).
       - Precedence order is the exact sequence order (e.g., `[("project", proj_reg), ("global", global_reg), ("builtin", builtin_reg)]`).
     - `scope_names -> tuple[str, ...]` property.
     - `get_persona(persona_id: str) -> PersonaProfile`:
       - Supports optional namespaced ref `"<scope>:<id>"` when `<scope>` matches a configured scope name; otherwise returns the first matching persona in precedence order; raises `KeyError` if not found.
     - `get_skill(skill_id: str) -> SkillSpec`:
       - Supports optional namespaced ref `"<scope>:<id>"` when `<scope>` matches a configured scope name; otherwise returns the first matching skill in precedence order; raises `KeyError` if not found.
     - `resolve_skill_source(skill_id: str) -> tuple[str, SkillSpec]`:
       - Returns `(winning_scope_name, skill)` (also supporting `"<scope>:<id>"`), raising `KeyError` if not found.
     - `list_personas() -> tuple[PersonaProfile, ...]` and `list_skills() -> tuple[SkillSpec, ...]`:
       - Deduplicate across scopes keeping the highest-precedence definition per ID, returning sorted tuples by ID.
   - Re-export `ScopedPromptRegistry` and `load_skill_bundles` in `src/agentkit/prompts/__init__.py` (sorted `__all__`).

3. **Specs & Docs:**
   - Update `specs/001-budget-spec.md` (document `providers/cloudflare.py` anti-SSRF helpers).
   - Update `specs/005-prompts-spec.md` (document `name`/`description` aliases, `load_skill_bundles`, and `ScopedPromptRegistry`).
   - Update `docs/SYNC_CONTEXT.md` (mark Wave 10C `[x]`).
   - Update `README.md` (`What's New in v0.6.0` mentioning Cloudflare AI Gateway helper + `SKILL.md` bundles & `ScopedPromptRegistry`).

4. **Offline Unit Tests:**
   - `tests/budget/test_cloudflare.py`: valid/invalid `CloudflareGatewayConfig` segments (rejects `../`, spaces, empty, >64 chars), `base_prefix`/`compat_url`, `is_cf_gateway_url` (case-insensitive, rejects spoofing like `gateway.ai.cloudflare.com.evil.com`), `resolve_cf_gateway_url` (known slugs + safe custom path + rejects traversal/schemes), `cf_gateway_headers_for_url`, `make_cf_gateway_opener` verifying `add_unredirected_header` ONLY for `gateway.ai.cloudflare.com` (never on `api.openai.com` or `127.0.0.1`), and integration with `OpenAICompatibleRESTProvider(base_url=..., opener=...)`.
   - `tests/prompts/test_registry.py`: `load_skill_markdown` with `name`/`description` aliases + `fallback_id` (and not polluting `metadata`), `load_skill_bundles` with nested `<dir>/*/SKILL.md` (including UTF-8 BOM), `ScopedPromptRegistry` (`project > global > builtin` shadowing, deduplicated sorted `list_*`, namespaced `"builtin:foo"` / `"project:foo"`, `resolve_skill_source`, `PromptRegistry` conformance, and working inside `PromptCompiler`).

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest -W default --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. `.\.venv\Scripts\python.exe examples/simulate_routing.py`
5. Wheel `--no-deps` smoke check (`pip wheel . --no-deps`, install `--no-deps --target <tmp>\site`, verify in `python -I` importing `CloudflareGatewayConfig`, `make_cf_gateway_opener` from `agentkit.budget.providers` and `ScopedPromptRegistry`, `load_skill_bundles` from `agentkit.prompts`; clean up temp artifacts before committing).

Then create **1 atomic English Conventional Commit**:
- Message: `feat(budget,prompts): add Cloudflare AI Gateway helper, SKILL.md bundle loader, and ScopedPromptRegistry`
- Do NOT `git push` and do NOT create Git tags.

Report back with:
- **(a) Files**: modified and created files (with line counts of `cloudflare.py` and `registry.py`).
- **(b) Verification**: exact command outputs, test counts, warnings, coverage %, mypy, ruff, simulation, and wheel check results.
- **(c) Summary**: edge cases/fixes, commit hash, and `git status -sb`.