Execute **Wave 10A — `agentkit.prompts` Isolated Subpackage (7th Subpackage), Spec 005, ADR-007 & Governance** for `D:\Projects\api\agentkit` (baseline `v0.5.1`).

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-10a-prompts-subpackage.md` — save this exact 3-block wave prompt verbatim.
2. `specs/005-prompts-spec.md`
3. `src/agentkit/prompts/__init__.py`
4. `src/agentkit/prompts/models.py` (`<= 200` lines)
5. `src/agentkit/prompts/protocols.py` (`<= 80` lines)
6. `src/agentkit/prompts/registry.py` (`<= 220` lines)
7. `src/agentkit/prompts/router.py` (`<= 220` lines)
8. `src/agentkit/prompts/compiler.py` (`<= 220` lines)
9. `tests/prompts/test_registry.py`
10. `tests/prompts/test_router.py`
11. `tests/prompts/test_compiler.py`

### Files to Update
1. `specs/000-architecture-and-modules.md` (update 6 -> 7 subpackages, add `agentkit.prompts` -> `005-prompts-spec.md`)
2. `docs/ARCHITECTURE_DECISIONS.md` (add `ADR-007 — Prefix-Cache-Stable Persona & Skill Compilation`)
3. `docs/roadmap.md` (document `agentkit.prompts` future evolutions e.g. optional semantic/embedding `SkillRouter` in `v0.6.x+`)
4. `AGENTS.md`, `.agents/ORCHESTRATOR_ARCHITECT.md`, `.agents/EXECUTOR.md` (update subpackage count/list from 6 -> 7 including `prompts`)
5. `tools/vendor.py` (add `"prompts"` to `AVAILABLE_MODULES`)
6. `.github/workflows/ci.yml` (add `agentkit.prompts` to the wheel smoke import check)
7. `tests/test_architecture_health.py` (add `"prompts"` to `SUBPACKAGES` and `specs/005-prompts-spec.md` to `required_docs`)
8. `tests/test_vendor.py` (add isolated `python -I` vendoring smoke test for `"prompts"`)
9. `docs/SYNC_CONTEXT.md` (update subpackages count to 7 and mark Wave 10A `[x]`)

### Out of Scope (DO NOT TOUCH)
- Do NOT touch `budget/`, `structured/`, `safety/`, `batch/`, `media/`, `evals/`, `pyproject.toml`, `src/agentkit/__init__.py` (keep version `0.5.1` until Wave 10B), `CITATION.cff`, `examples/`.
- Do NOT run `git push` and do NOT create Git tags.

---

## Block 2 — Exact Contracts & Edge Cases

1. **Zero Dependencies & Strict Horizontal Isolation:**
   - Pure Python 3.11+ stdlib only (`dataclasses`, `re`, `hashlib`, `math`, `string`, `threading`, `time`, `collections`, `pathlib`, `typing`).
   - ZERO imports from `budget`, `structured`, `safety`, `batch`, `media`, or `evals`.

2. **`src/agentkit/prompts/models.py` (`<= 200` lines):**
   - Slug validation regex: `^[a-z0-9][a-z0-9._-]*$` (raises `ValueError` on invalid `skill_id` or `persona_id`).
   - `SkillSource = Literal["default", "explicit", "routed"]`.
   - `SkillSpec` (`@dataclass(frozen=True)`):
     - `skill_id: str`
     - `summary: str` (non-empty stripped)
     - `instructions: str` (non-empty stripped)
     - `version: str = "1.0"`
     - `priority: int = 100`
     - `tags: tuple[str, ...] = ()`
     - `keywords: tuple[str, ...] = ()`
     - `task_types: tuple[str, ...] = ()`
     - `token_hint: int | None = None` (if provided, must be `> 0`)
     - `metadata: Mapping[str, Any] = field(default_factory=dict)`
     - Method `estimated_tokens(self) -> int`: returns `self.token_hint` if set, else `max(1, math.ceil(len(self.instructions) / 4))`.
   - `PersonaProfile` (`@dataclass(frozen=True)`):
     - `persona_id: str`
     - `role: str` (non-empty stripped)
     - `system_preamble: str` (non-empty stripped)
     - `version: str = "1.0"`
     - `output_contract: str = ""`
     - `default_skills: tuple[str, ...] = ()`
     - `allowed_skills: tuple[str, ...] | None = None` (`None` = all registered skills allowed; tuple = strict allowlist)
     - `default_thinking_level: str = "NONE"`
     - `max_skills: int = 3` (validate `>= 0`)
     - `max_skill_tokens: int | None = None` (validate `> 0` if not `None`)
     - `metadata: Mapping[str, Any] = field(default_factory=dict)`
   - `SkillSelectionRequest` (`@dataclass(frozen=True)`):
     - `persona_id: str`
     - `user_input: str`
     - `task_type: str = ""`
     - `tags: tuple[str, ...] = ()`
     - `explicit_skills: tuple[str, ...] = ()`
     - `context_blocks: Mapping[str, str] = field(default_factory=dict)`
     - `variables: Mapping[str, str] = field(default_factory=dict)`
     - `include_skill_index: bool = False`
   - `SkillMatch` (`@dataclass(frozen=True)`):
     - `skill_id: str`
     - `score: float`
     - `reasons: tuple[str, ...] = ()`
     - `source: SkillSource = "routed"`
   - `CompiledPrompt` (`@dataclass(frozen=True)`):
     - `persona_id: str`
     - `persona_version: str`
     - `system_text: str`
     - `user_text: str`
     - `static_prefix: str`
     - `cache_prefix_chars: int`
     - `cache_key: str`
     - `prompt_fingerprint: str`
     - `selected_skills: tuple[SkillMatch, ...]`
     - `unselected_skill_ids: tuple[str, ...]`
     - `estimated_static_tokens: int`
     - `cache_hit: bool = False`

3. **`src/agentkit/prompts/protocols.py` (`<= 80` lines):**
   - `@runtime_checkable class PromptRegistry(Protocol)`: `get_persona(persona_id: str) -> PersonaProfile`, `get_skill(skill_id: str) -> SkillSpec`, `list_personas() -> tuple[PersonaProfile, ...]`, `list_skills() -> tuple[SkillSpec, ...]`.
   - `@runtime_checkable class SkillRouter(Protocol)`: `select(persona: PersonaProfile, candidates: Sequence[SkillSpec], request: SkillSelectionRequest) -> tuple[SkillMatch, ...]`.
   - `@runtime_checkable class PromptPrefixCache(Protocol)`: `get(key: str) -> str | None`, `put(key: str, prefix: str) -> None`, `invalidate(key: str | None = None) -> None`.

4. **`src/agentkit/prompts/registry.py` (`<= 220` lines):**
   - `InMemoryPromptRegistry`: `threading.RLock`, `register_persona(persona, *, overwrite=False)`, `register_skill(skill, *, overwrite=False)` (raises `ValueError` on duplicate unless `overwrite=True`), `get_persona(id)` / `get_skill(id)` (raises `KeyError` if missing), `list_personas()` / `list_skills()` (returned sorted by ID for determinism).
   - `load_skill_markdown(path: Path) -> SkillSpec`: reads with `encoding="utf-8-sig"` (Windows BOM safe); parses `---` frontmatter block using pure stdlib (supports `key: value`, inline lists `[a, b]`, multiline `- item` lists, quoted strings, ints for `priority`/`token_hint`), body after closing `---` becomes `instructions`. Raises `ValueError` on missing frontmatter, unclosed frontmatter, missing required fields (`skill_id`, `summary`, non-empty body), or invalid integer values.
   - `load_skills_from_dir(directory: Path, *, pattern: str = "*.md") -> tuple[SkillSpec, ...]`: loads sorted matching files deterministically (raises `FileNotFoundError` if directory doesn't exist).

5. **`src/agentkit/prompts/router.py` (`<= 220` lines):**
   - `RuleBasedSkillRouter(min_score: float = 1.0)`:
     - Filters `candidates` strictly by `persona.allowed_skills` when not `None`.
     - Always includes `persona.default_skills` present in allowed candidates (`source="default"`, `reasons=("default",)`).
     - Includes `request.explicit_skills` present in allowed candidates and not already in defaults (`source="explicit"`, `reasons=("explicit",)`).
     - Scores remaining allowed candidates deterministically (0-token):
       - `task_type` match (case-insensitive exact): `+10.0`, reason `f"task_type:{t}"`
       - `tags` intersection (case-insensitive): `+5.0` per matched tag, reason `f"tag:{t}"`
       - `keywords` match (case-insensitive substring in `request.user_input`): `+2.0` per matched keyword, reason `f"keyword:{k}"`
     - Keeps dynamic matches with `score >= self._min_score`, ranked by `(-score, skill.priority, skill.skill_id)`.
     - Enforces `persona.max_skills` (cap on dynamically routed skills) and `persona.max_skill_tokens` (cumulative `estimated_tokens()` budget on dynamically routed skills).
     - Sorts final selected tuple canonically by `(0 if m.source == "default" else 1, skill.priority, m.skill_id)` so KV-cache prefix order is 100% deterministic regardless of input/registration order.
   - `LRUPromptPrefixCache(max_entries: int = 256, ttl_seconds: float | None = None, clock: Callable[[], float] | None = None)`:
     - Validate `max_entries > 0` and `ttl_seconds > 0` if set.
     - Thread-safe `RLock` over `OrderedDict[str, tuple[str, float]]`.
     - Tracks `hits`, `misses`, `evictions`, `size` properties; `invalidate(key=None)` clears single key or entire cache.

6. **`src/agentkit/prompts/compiler.py` (`<= 220` lines):**
   - `PromptCompiler(registry: PromptRegistry, *, router: SkillRouter | None = None, prefix_cache: PromptPrefixCache | None = None)`:
     - Defaults to `RuleBasedSkillRouter()` and `LRUPromptPrefixCache()` when omitted.
     - `compile(request: SkillSelectionRequest) -> CompiledPrompt`:
       - Fetches `persona = registry.get_persona(request.persona_id)`.
       - Gathers registered skills, runs `router.select(persona, all_skills, request)`.
       - Computes `unselected_skill_ids` (sorted IDs of allowed skills not in `selected_skills`).
       - Builds deterministic cache lookup key from `(persona.persona_id, persona.version, persona.system_preamble, persona.output_contract, tuple((s.skill_id, s.version) for s in selected), request.include_skill_index, unselected_skill_ids if request.include_skill_index else ())`.
       - Looks up Layer 1 `static_prefix` in `prefix_cache`; on miss, renders Layer 1 deterministically:
         - `[ROLE: <persona.role>]\n<persona.system_preamble>`
         - Optional `\n\n[OUTPUT CONTRACT]\n<persona.output_contract>` (if non-empty)
         - Optional `\n\n[ACTIVE SKILLS]\n` + `\n\n`.join(`## Skill: <skill_id> (v<version>)\n<instructions>`)
         - Optional `\n\n[AVAILABLE SKILLS]\n` + `\n`.join(`- <skill_id>: <summary>`) when `request.include_skill_index=True` and unselected allowed skills exist.
         - Stores in `prefix_cache`.
       - Renders Layer 2 (`context_blocks` in sorted key order, substituting `request.variables` via `string.Template(val).safe_substitute(request.variables)` if `variables` non-empty) and appends to `system_text` AFTER `static_prefix` without modifying `static_prefix`!
       - Renders Layer 3 (`user_text` = `string.Template(request.user_input).safe_substitute(request.variables)` if `variables` non-empty else `request.user_input`).
       - `cache_prefix_chars = len(static_prefix)`
       - `cache_key = hashlib.sha256(static_prefix.encode("utf-8")).hexdigest()[:16]`
       - `prompt_fingerprint = hashlib.sha256(...)` covering persona ID/version, selected `(skill_id, version)`, and `static_prefix`.
       - `estimated_static_tokens = max(1, math.ceil(cache_prefix_chars / 4))`.
   - Export all public symbols in `src/agentkit/prompts/__init__.py` with alphabetically sorted `__all__`.

7. **Specs, ADR-007 & Governance:**
   - Write `specs/005-prompts-spec.md` matching the exact contracts above.
   - Update `specs/000-architecture-and-modules.md`, `docs/ARCHITECTURE_DECISIONS.md` (`ADR-007`), `docs/roadmap.md`, `AGENTS.md`, `.agents/ORCHESTRATOR_ARCHITECT.md`, `.agents/EXECUTOR.md`, `tools/vendor.py`, `.github/workflows/ci.yml`, `tests/test_architecture_health.py`, `tests/test_vendor.py`, and `docs/SYNC_CONTEXT.md`.

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest -W default --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. Wheel `--no-deps` smoke check (standard PEP 517 `pip wheel . --no-deps`, install `--no-deps --target <tmp>\site`, verify in `python -I` importing all **7** subpackages including `agentkit.prompts` and its core symbols; clean up temp artifacts before committing).

Then create **1 atomic English Conventional Commit**:
- Message: `feat(prompts): add isolated agentkit.prompts subpackage with persona/skill routing, prefix caching, and Spec 005`
- Do NOT `git push` and do NOT create Git tags.

Report back with:
- **(a) Files**: modified and created files (with line counts of `src/agentkit/prompts/*.py`).
- **(b) Verification**: exact command outputs, test counts, warnings, coverage %, mypy, ruff, and wheel check results.
- **(c) Summary**: edge cases/fixes, commit hash, and `git status -sb`.
