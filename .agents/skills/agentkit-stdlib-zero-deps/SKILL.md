---
skill_id: agentkit-stdlib-zero-deps
title: AgentKit Stdlib Zero-Deps Guard
description: Enforce agentkit Python 3.11+ stdlib-only core, horizontal subpackage isolation via PEP 544 Protocols, header-only API key auth, and >=90% offline pytest coverage.
task_types: [context, bugfix, refactor, coverage-tests]
recommended_max_tier: 2
override_llm_chain: []
max_context_tokens: 16384
min_context_tokens: 0
requires_vision: false
temperature: 0.1
---

# AgentKit Stdlib Zero-Deps Guard

Protect `agentkit`'s reusable stdlib-first library architecture.

## Rules
1. **Zero Mandatory Dependencies:** `src/agentkit/` uses Python 3.11+ stdlib + `sqlite3` WAL only; optional extras (`tiktoken`, `pydantic`, `tzdata`) must be lazily imported inside functions.
2. **Horizontal Isolation:** Keep `budget`, `structured`, `safety`, `batch`, `media`, and `evals` decoupled via PEP 544 `Protocol`s with zero cross-subpackage imports.
3. **Security & Resilience:** Pass API keys only via headers (`x-goog-api-key` or `Authorization: Bearer`), never store raw secrets in `RedactionResult`/`GuardResult`, and never trip `CircuitBreaker` on `DENY_ACTOR_QUOTA`.
4. **Gates:** Maintain `>= 90%` offline `pytest` coverage (`tests/test_architecture_health.py`), `mypy --strict`, `ruff`, and wheel `--no-deps` smoke checks.
