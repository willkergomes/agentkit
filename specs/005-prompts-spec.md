# Spec 005 — `agentkit.prompts`

Prefix-cache-stable persona registry, deterministic zero-token skill routing, thread-safe LRU static-prefix cache, and 3-layer prompt compiler.

## 1. Isolation & Zero Dependencies

- Pure Python 3.11+ stdlib (`dataclasses`, `re`, `hashlib`, `math`, `string`, `threading`, `time`, `collections`, `pathlib`, `typing`).
- Zero imports from sibling subpackages (`budget`, `structured`, `safety`, `batch`, `media`, `evals`).

## 2. Protocols (`protocols.py`)

- `PromptRegistry`: `get_persona(persona_id: str) -> PersonaProfile`, `get_skill(skill_id: str) -> SkillSpec`, `list_personas() -> tuple[PersonaProfile, ...]`, `list_skills() -> tuple[SkillSpec, ...]`.
- `SkillRouter`: `select(persona: PersonaProfile, candidates: Sequence[SkillSpec], request: SkillSelectionRequest) -> tuple[SkillMatch, ...]`.
- `PromptPrefixCache`: `get(key: str) -> str | None`, `put(key: str, prefix: str) -> None`, `invalidate(key: str | None = None) -> None`.

## 3. Models (`models.py`)

Slug regex: `^[a-z0-9][a-z0-9._-]*$` (validated via `fullmatch` on `skill_id` and `persona_id`).
`SkillSource = Literal["default", "explicit", "routed"]`.

- `SkillSpec`: `skill_id`, `summary` (non-empty stripped), `instructions` (non-empty stripped), `version = "1.0"`, `priority = 100`, `tags = ()`, `keywords = ()`, `task_types = ()`, `token_hint: int | None = None` (`> 0` if set), `metadata = {}`.
  - `estimated_tokens() -> int`: returns `token_hint` when set, else `max(1, math.ceil(len(instructions) / 4))`.
- `PersonaProfile`: `persona_id`, `role` (non-empty stripped), `system_preamble` (non-empty stripped), `version = "1.0"`, `output_contract = ""`, `default_skills = ()`, `allowed_skills: tuple[str, ...] | None = None`, `default_thinking_level = "NONE"`, `max_skills = 3` (`>= 0`), `max_skill_tokens: int | None = None` (`> 0` if set), `metadata = {}`.
- `SkillSelectionRequest`: `persona_id`, `user_input`, `task_type = ""`, `tags = ()`, `explicit_skills = ()`, `context_blocks = {}`, `variables = {}`, `include_skill_index = False`.
- `SkillMatch`: `skill_id`, `score: float`, `reasons: tuple[str, ...] = ()`, `source: SkillSource = "routed"`.
- `CompiledPrompt`: `persona_id`, `persona_version`, `system_text`, `user_text`, `static_prefix`, `cache_prefix_chars`, `cache_key` (16-char SHA-256 hex of `static_prefix`), `prompt_fingerprint` (SHA-256 hex covering persona ID/version, selected `(skill_id, version)`, and `static_prefix`), `selected_skills`, `unselected_skill_ids`, `estimated_static_tokens`, `cache_hit = False`.

## 4. Registry & Markdown Skill Loader (`registry.py`)

- `InMemoryPromptRegistry`: `threading.RLock`-guarded store; `register_persona(..., overwrite=False)` and `register_skill(..., overwrite=False)` raise `ValueError` on duplicate unless `overwrite=True`; `get_*` raises `KeyError` on missing; `list_*` returns tuples sorted by ID.
- `load_skill_markdown(path: Path, *, fallback_id: str | None = None) -> SkillSpec`: reads with `encoding="utf-8-sig"` (Windows BOM safe); parses pure-stdlib `---` frontmatter supporting `key: value`, inline lists `[a, b]`, multiline `- item` lists, quoted strings, and integer parsing for `priority`/`token_hint`; body becomes `instructions`. Supports `SKILL.md` frontmatter aliases (`skill_id` -> `name` -> `fallback_id`; `summary` -> `description`) without duplicating consumed aliases into `metadata`. Unknown keys populate `metadata`. Raises `ValueError` on missing/unclosed frontmatter, missing required fields (`skill_id`, `summary`, non-empty body), or invalid types/integers.
- `load_skills_from_dir(directory: Path, *, pattern: str = "*.md") -> tuple[SkillSpec, ...]`: loads sorted matching files; raises `FileNotFoundError` if directory does not exist.
- `load_skill_bundles(directory: Path, *, filename: str = "SKILL.md") -> tuple[SkillSpec, ...]`: scans immediate subdirectories in case-insensitive sorted order and loads each `<subdir>/<filename>` via `load_skill_markdown(..., fallback_id=subdir.name)`; raises `FileNotFoundError` if `directory` does not exist or is not a directory.
- `ScopedPromptRegistry(scopes: Sequence[tuple[str, PromptRegistry]])`: implements `PromptRegistry` over ordered precedence scopes (e.g. `project > global > builtin`); validates non-empty unique scope names; supports optional `<scope>:<id>` namespaced lookup on `get_persona`, `get_skill`, and `resolve_skill_source(skill_id) -> tuple[str, SkillSpec]`; `list_personas()` and `list_skills()` deduplicate across scopes keeping highest-precedence definitions sorted by ID.

## 5. Router & LRU Prefix Cache (`router.py`)

- `RuleBasedSkillRouter(min_score: float = 1.0)`:
  - Strictly filters candidates by `persona.allowed_skills` when not `None`.
  - Always includes allowed `persona.default_skills` (`source="default"`, `reasons=("default",)`).
  - Includes allowed `request.explicit_skills` not already in defaults (`source="explicit"`, `reasons=("explicit",)`).
  - Scores remaining allowed candidates deterministically (0-token):
    - `task_type` match (case-insensitive exact): `+10.0`, `f"task_type:{t}"`
    - `tags` intersection (case-insensitive): `+5.0` per unique matched tag, `f"tag:{t}"`
    - `keywords` substring in `user_input` (case-insensitive): `+2.0` per unique matched keyword, `f"keyword:{k}"`
  - Keeps dynamic matches with `score >= min_score`, ranked by `(-score, skill.priority, skill.skill_id)`.
  - Enforces `persona.max_skills` and cumulative `persona.max_skill_tokens` on dynamically routed skills only (skipping oversized skills so smaller ranked candidates may fit).
  - Canonically sorts final selection by `(0 if m.source == "default" else 1, skill.priority, m.skill_id)` so KV-cache prefix order is deterministic regardless of registration/input order.
- `LRUPromptPrefixCache(max_entries: int = 256, ttl_seconds: float | None = None, clock: Callable[[], float] | None = None)`:
  - Validates `max_entries > 0` and finite `ttl_seconds > 0` when provided.
  - Thread-safe `RLock` over `OrderedDict[str, tuple[str, float]]`; exposes `hits`, `misses`, `evictions`, `size`, and `invalidate(key=None)`.

## 6. Three-Layer Compiler (`compiler.py`)

- `PromptCompiler(registry: PromptRegistry, *, router: SkillRouter | None = None, prefix_cache: PromptPrefixCache | None = None)`: defaults to `RuleBasedSkillRouter()` and `LRUPromptPrefixCache()`.
- Layer 1 (`static_prefix`, cached):
  - `[ROLE: <persona.role>]\n<persona.system_preamble>`
  - Optional `\n\n[OUTPUT CONTRACT]\n<persona.output_contract>`
  - Optional `\n\n[ACTIVE SKILLS]\n` + `\n\n`.join(`## Skill: <skill_id> (v<version>)\n<instructions>`)
  - Optional `\n\n[AVAILABLE SKILLS]\n` + `\n`.join(`- <skill_id>: <summary>`) when `include_skill_index=True` and unselected allowed skills exist.
- Cache lookup key hashes `(persona_id, version, role, system_preamble, output_contract, tuple((skill_id, version, instructions) for skill in selected), include_skill_index, tuple((skill_id, summary) for skill in unselected) if include_skill_index else ())`.
- Layer 2 (`context_blocks`, sorted by key): formatted as `[CONTEXT: <key>]\n<value>` with `string.Template.safe_substitute(variables)` when `variables` is non-empty, appended after `static_prefix` so `system_text.startswith(static_prefix)` holds and `static_prefix` is never mutated.
- Layer 3 (`user_text`): `string.Template(user_input).safe_substitute(variables)` when `variables` is non-empty, else `user_input`.
