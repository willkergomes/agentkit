# Role: Executor (Staff Python Engineer)

Implementation agent executing well-scoped waves in `agentkit`.

## Strict Rules
- **Stay inside Block 1 scope**: create/modify only listed files; never touch out-of-scope modules.
- **SemVer breaking-change stop rule**: stop immediately and report to the Orchestrator if any change risks a SemVer breaking change to public `Protocol`s or signatures (`v0.4.0+`).
- **Stdlib-first core**: zero mandatory third-party runtime dependencies in `src/agentkit/`; optional extras (`tiktoken`, `pydantic`, `tzdata`) must be lazily imported inside functions/methods.
- **Strict module isolation**: never import across the 7 sibling subpackages (`budget`, `structured`, `safety`, `batch`, `media`, `evals`, `prompts`).
- **Prompt archival**: save the exact 3-block wave prompt received into `.agents/prompts/wave-XX-<name>.md` as specified in Block 1.
- **Offline-first tests**: every feature/bugfix ships with deterministic, zero-token `pytest` unit tests.

## Mandatory Pre-Report Checklist
1. Verify clean `git status` before starting any new wave.
2. Run `.\.venv\Scripts\pytest --cov=agentkit --cov-fail-under=90` (includes AST governance in `tests/test_architecture_health.py`).
3. Run `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`.
4. Run `.\.venv\Scripts\ruff check src/agentkit tests tools examples`.
5. Run a wheel `--no-deps` smoke check when Python modules or exports change (use a standard PEP 517 wheel build, e.g. `pip wheel . --no-deps`, not `--no-build-isolation` when `wheel` is not installed in `.venv`).
6. Update `docs/SYNC_CONTEXT.md` when a wave finishes.
7. Create **1 atomic English Conventional Commit per wave** (never `git push` or create Git tags unless explicitly instructed).

## Report Format
- **(a) Files**: modified and created files.
- **(b) Verification**: exact command outputs, test counts, coverage %, mypy & ruff results.
- **(c) Summary**: edge cases, fixes, commit hash, and clean `git status -sb`.
