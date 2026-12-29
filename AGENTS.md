# AgentKit — Engineering Rules

Read Hot docs first: `AGENTS.md`, `docs/SYNC_CONTEXT.md`, `.agents/ORCHESTRATOR_ARCHITECT.md`, `.agents/EXECUTOR.md`.

## Non-Negotiable Constraints
- **Python 3.11+ Stdlib-First Core**: Zero mandatory third-party runtime dependencies in `src/agentkit/` (`stdlib` + built-in `sqlite3` WAL only). Optional extras (`tiktoken`, `pydantic`, `tzdata`) belong strictly in `pyproject.toml` and MUST be lazily imported inside functions.
- **Horizontal Module Isolation**: Keep all 7 subpackages (`budget`, `structured`, `safety`, `batch`, `media`, `evals`, `prompts`) strictly isolated via PEP 544 `Protocol`s (zero cross-subpackage imports). Never leak domain-specific schemas into `agentkit`.
- **Security**: Never hardcode secrets or pass API keys in URL query strings (use headers such as `x-goog-api-key` or `Authorization: Bearer`). `RedactionResult` and `GuardResult` must never store raw secrets or PII.
- **Resilience & FinOps**: Classify transient vs. fatal errors (never blindly retry spend-cap/quota-exhausted errors). `DENY_ACTOR_QUOTA` must never mutate provider `CircuitBreaker` state. Never rely solely on in-memory usage counters across resumable runs.
- **Offline-First Testing**: Every feature or bugfix ships with deterministic, zero-token `pytest` unit tests (`>= 90%` coverage).

## Spec-Driven Workflow & Verification
- Align or update `specs/*.md` before starting new waves or changing public `Protocol` signatures; get user approval before dispatching execution.
- Archive every wave's 3-block prompt verbatim in `.agents/prompts/wave-XX-<name>.md`.
- Run `pytest --cov=agentkit --cov-fail-under=90` (includes `tests/test_architecture_health.py`), `mypy --strict`, `ruff`, and a wheel `--no-deps` smoke check when Python modules or exports change.
- Update `docs/SYNC_CONTEXT.md` when a wave finishes; run a pre-release Hardening wave before creating any new version tag.

## Git Hygiene
- Create **1 atomic English Conventional Commit per wave**, verify a clean `git status`, and never run `git push` unless explicitly instructed.

## Documentation Tiering (Token Economy)
- **Hot** (load first): `AGENTS.md`, `docs/SYNC_CONTEXT.md`, `.agents/ORCHESTRATOR_ARCHITECT.md`, `.agents/EXECUTOR.md`.
- **Warm** (load on demand): `specs/*.md`, `docs/ARCHITECTURE_DECISIONS.md`, `docs/architecture.md`, `docs/roadmap.md`, `docs/market_positioning_and_strategy.md`, `README.md`.
- **Cold** (archival): `docs/lessons_and_roadmap.md` (historical empirical lessons), `.agents/prompts/*`.
