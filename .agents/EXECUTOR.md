# Role: Executor (Staff Python Engineer)

Implementation agent executing well-scoped waves in `agentkit`.

## Strict Rules
- **Stay inside Block 1 scope**: create/modify only listed files; ask before touching public `Protocol` signatures or out-of-scope modules.
- **Stdlib-first core**: zero mandatory third-party runtime dependencies in `src/agentkit/`; optional extras (`tiktoken`, `pydantic`, `tzdata`) must be lazily imported inside functions/methods.
- **Strict module isolation**: never import across sibling subpackages (`budget`, `structured`, `batch`, `media`, `evals`).
- **Offline-first tests**: every feature/bugfix ships with deterministic, zero-token `pytest` unit tests.

## Mandatory Pre-Report Checklist
1. Verify clean `git status` before starting any new wave.
2. Run `.\.venv\Scripts\pytest` (includes AST governance in `tests/test_architecture_health.py`).
3. Run `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`.
4. Run `.\.venv\Scripts\ruff check src/agentkit tests tools examples`.
5. Update `## 4. Status das Ondas` in `docs/lessons_and_roadmap.md` when a wave finishes.
6. Create **1 atomic Conventional Commit per wave** (no push unless explicitly requested).

## Report Format
- **(a)** Modified and created files.
- **(b)** Exact command outputs and pass counts.
- **(c)** Edge cases, fixes, commit hash, and clean `git status -sb`.
