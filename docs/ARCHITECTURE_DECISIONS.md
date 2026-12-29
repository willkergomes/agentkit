# Architecture Decision Records (ADRs)

This log preserves the locked architectural decisions governing `agentkit`. Live project state lives in [SYNC_CONTEXT.md](SYNC_CONTEXT.md); authoritative module contracts live in [../specs/000-architecture-and-modules.md](../specs/000-architecture-and-modules.md).

## ADR-001 — Stdlib-First Core + SQLite WAL

- **Status**: Accepted (2026-12-18)
- **Context**: `agentkit` targets embedded execution inside hackathons, standalone scripts, CLI tools, and web backends without forcing dependency conflicts or external infrastructure (Redis/Postgres) at startup.
- **Decision**: Core `src/agentkit/` relies strictly on Python 3.11+ standard library plus built-in `sqlite3` in WAL mode (`PRAGMA journal_mode=WAL`, `PRAGMA synchronous=NORMAL`, `BEGIN IMMEDIATE` under `RLock`). Optional integrations (`tiktoken`, `pydantic`, `tzdata`) live in `pyproject.toml` extras and are lazily imported inside functions.
- **Consequences**: Zero mandatory runtime dependencies (`dependencies = []`), deterministic Ctrl+C/restart durability, and enforcement via AST tests in `tests/test_architecture_health.py`.

## ADR-002 — Parameterizable Trade-Offs with Safe Conservative Defaults

- **Status**: Accepted (2026-12-18)
- **Context**: Different workloads prioritize either free-tier cost preservation or tail latency, and provider APIs differ on midnight vs. rolling 24h resets and header trust.
- **Decision**: Expose explicit configuration knobs with conservative defaults: `rate_limit_policy="same_tier_fallback_then_wait"`, `header_mode="conservative"`, `quota_reset_tz="UTC"`, `daily_window_mode="calendar_day"`, `safety_margin=0.85`, `reserve_on_allow=True`, and `enable_thinking_downgrade=True`.
- **Consequences**: Callers tune cost vs. latency explicitly without rewriting routing or ledger logic.

## ADR-003 — Windows Timezone Resilience

- **Status**: Accepted (2026-12-18)
- **Context**: On Windows without the optional `tzdata` package installed, `zoneinfo.ZoneInfo("America/Los_Angeles")` raises `ZoneInfoNotFoundError`, breaking daily Pacific midnight resets.
- **Decision**: `resolve_timezone()` uses `zoneinfo.ZoneInfo` when available and falls back to exact stdlib US-DST math (`_USPacificTZ`, handling PEP 495 `fold`) for `"America/Los_Angeles"` / `"US/Pacific"`. Other non-UTC IANA zones raise a clear `ValueError` instructing users to install `agentkit[tzdata]`.
- **Consequences**: Zero-dependency Pacific reset accuracy across Windows, Linux, and macOS.

## ADR-004 — Scope Discipline & Hybrid API Composition

- **Status**: Accepted (2026-12-18)
- **Context**: Supporting 50+ provider SDKs or duplicating SaaS observability/gateway infrastructure inside core would explode maintenance cost.
- **Decision**: Cap core REST support strictly at 2 stdlib adapters (`GeminiRESTProvider` and `OpenAICompatibleRESTProvider`) and compose with external gateways/APIs (Cloudflare AI Gateway, OpenRouter, Langfuse, Lakera, Presidio) via `base_url` and PEP 544 `Protocol`s. See [market_positioning_and_strategy.md](market_positioning_and_strategy.md).
- **Consequences**: Near-zero maintenance surface while retaining full hybrid upgrade paths.

## ADR-005 — Public Distribution Brand (`wenna-agentkit`)

- **Status**: Accepted (2026-12-18)
- **Context**: Generic `AgentKit` suffers heavy ecosystem namespace collision across multiple vendor SDKs and packages.
- **Decision**: Keep the internal Python package name `agentkit` stable for existing consumers and selective vendoring, while targeting the scoped distribution name `wenna-agentkit` for any future public PyPI release under MIT.
- **Consequences**: Zero breaking import changes for existing adopters and collision-free public packaging.

## ADR-006 — Spec-Oriented Documentation & Versioned Wave Prompts

- **Status**: Accepted (2026-12-21)
- **Context**: As `agentkit` grew to 6 subpackages (`v0.4.0`), combining historical empirical lessons, live wave checklists, ADRs, and full API contracts in the same files increased token overhead and risked spec drift during multi-agent waves.
- **Decision**: Split documentation into tiered layers:
  - **Hot context**: `AGENTS.md`, `docs/SYNC_CONTEXT.md`, `.agents/ORCHESTRATOR_ARCHITECT.md`, `.agents/EXECUTOR.md`.
  - **Executable module specs**: `specs/000`–`specs/004` (verified against `src/agentkit/`).
  - **Historical & prompt archive (Cold)**: `docs/lessons_and_roadmap.md` and `.agents/prompts/wave-XX-<name>.md`.
- **Consequences**: Both orchestrator and executor agents load minimal Hot context first, validate changes against `specs/*.md`, archive every wave prompt deterministically, and keep `docs/SYNC_CONTEXT.md` concise and drift-free.

## ADR-007 — Prefix-Cache-Stable Persona & Skill Compilation

- **Status**: Accepted (2026-12-29)
- **Context**: Naively injecting all skills into every system prompt wastes input tokens, while dynamically reordering active skills or mixing per-turn context into the top of the prompt invalidates LLM provider KV/prefix caches (`cache_n` / prompt caching).
- **Decision**: Introduce `agentkit.prompts` as an isolated 7th stdlib-only subpackage compiling requests into 3 strict layers:
  - **Layer 1 (`static_prefix`)**: persona role/preamble, optional output contract, canonically ordered active skills (`(0 if default else 1, priority, skill_id)`), and optional unselected allowed-skill index. Cached in `LRUPromptPrefixCache` keyed by persona/skill identity and versions.
  - **Layer 2 (`context_blocks`)**: sorted dynamic context sections with `string.Template.safe_substitute` appended strictly after `static_prefix`.
  - **Layer 3 (`user_text`)**: templated per-turn user message.
  - Default routing (`RuleBasedSkillRouter`) runs deterministically at 0 tokens under strict `allowed_skills`, `max_skills`, and `max_skill_tokens` budgets.
- **Consequences**: Maximizes provider prefix-cache hit rates and keeps skill selection deterministic across runs and candidate orderings, while leaving semantic/embedding routers pluggable behind the PEP 544 `SkillRouter` protocol.
