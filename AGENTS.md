# AgentKit — Engineering Rules

Read `docs/lessons_and_roadmap.md` for architecture lessons, live wave status (SSoT), and reference files.
See `.agents/` (`ORCHESTRATOR_ARCHITECT.md`, `EXECUTOR.md`) for multi-agent workflow profiles.

## Non-Negotiable Constraints
- **Python 3.11+ & Stdlib-First Core**: Zero mandatory third-party runtime dependencies in `src/agentkit/` (`stdlib` + built-in `sqlite3` WAL only). Optional integrations (`tiktoken`, `pydantic`, `httpx`, provider SDKs) belong strictly in `pyproject.toml` extras.
- **Module Isolation**: Keep `budget`, `structured`, `batch`, `media`, and `evals` decoupled via `Protocol` interfaces (PEP 544). Never leak domain-specific schemas or business logic into `agentkit`.
- **Security**: Never hardcode secrets or pass API keys in URL query strings (always use headers such as `x-goog-api-key` and read keys from environment variables).
- **Resilience & Cost Safety**: Always classify transient vs. fatal errors (never blindly retry spend-cap/quota-exhausted errors). Never rely solely on in-memory usage counters across resumable runs.
- **Offline-First Testing**: Every new feature or bugfix must ship with deterministic, zero-token `pytest` unit tests (mocked providers/HTTP).

## Workflow & Verification
- Before implementing a new wave or changing public `Protocol` signatures, present a concise plan and wait for approval.
- Run `pytest` (including `tests/test_architecture_health.py`), `mypy`, and `ruff` before marking any task complete.
- Update the wave status checklist in `docs/lessons_and_roadmap.md` when a wave finishes.

## Git Hygiene
- Create **1 atomic Conventional Commit per wave** and verify a clean `git status` before starting the next wave.

## Documentation Tiering (Token Economy)
- **Hot** (load first): `AGENTS.md`, `docs/lessons_and_roadmap.md` (constraints + live wave SSoT).
- **Warm** (load on demand): `docs/architecture.md`, `docs/roadmap.md`, `docs/market_positioning_and_strategy.md` (deep contracts + ADRs/backlog + positioning).