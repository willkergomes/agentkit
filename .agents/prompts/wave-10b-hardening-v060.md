Execute **Wave 10B — Pre-Release Hardening, E2E Composition Tests & `v0.6.0` Release Bump** for `D:\Projects\api\agentkit`.

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-10b-hardening-v060.md` — save this exact 3-block wave prompt verbatim.
2. `tests/prompts/test_composition.py` — E2E offline composition test (`prompts` -> `safety` -> `budget` -> `batch`) proving zero cross-subpackage imports in `src/` while validating real cross-module data flow.

### Files to Update
1. `src/agentkit/prompts/compiler.py` (keep `<= 175` lines)
2. `specs/005-prompts-spec.md`
3. `tests/prompts/test_compiler.py`
4. `pyproject.toml` (bump `version = "0.6.0"`, keep `name = "agentkit"`)
5. `src/agentkit/__init__.py` (`__version__ = "0.6.0"`)
6. `CITATION.cff` (`version: "0.6.0"`)
7. `specs/000-architecture-and-modules.md` (update baseline to `v0.6.0`)
8. `docs/SYNC_CONTEXT.md` (update current state to `v0.6.0` and mark Wave 10B `[x]`)
9. `README.md` (add `agentkit.prompts` to the module matrix, Mermaid composition diagram, and `What's New in v0.6.0` highlights)

### Out of Scope (DO NOT TOUCH)
- Do NOT touch `budget/`, `structured/`, `safety/`, `batch/`, `media/`, `evals/`, `tools/`, `examples/`, `.github/`.
- Do NOT stage or touch pre-existing local working tree items (`src/agentkit/py.typed` or `.agents/skills/`). Stage ONLY the explicit Block 1 files when committing!
- Do NOT run `git push` and do NOT create Git tags yet.

---

## Block 2 — Exact Contracts & Hardening Checklist

1. **Stale-Cache Invalidation Hardening (`src/agentkit/prompts/compiler.py` & `specs/005-prompts-spec.md`):**
   - In `PromptCompiler.compile()`, include `persona.role`, `tuple((skill.skill_id, skill.version, skill.instructions) for skill in selected_skills)`, and `tuple((skill.skill_id, skill.summary) for skill in unselected_skills)` (when `request.include_skill_index` is `True`, else `()`) inside `lookup_key`.
   - This guarantees that updating a persona's `role` or a skill's `instructions`/`summary` via `overwrite=True` WITHOUT bumping `version` always produces a cache miss and a fresh `static_prefix`/`cache_key`.
   - Update `specs/005-prompts-spec.md` Section 6 to reflect this exact lookup key.
   - Add regression tests in `tests/prompts/test_compiler.py` covering `overwrite=True` with unchanged `version` for: (a) `persona.role`, (b) active `skill.instructions`, and (c) unselected `skill.summary` with `include_skill_index=True`.

2. **E2E Multi-Subpackage Composition Test (`tests/prompts/test_composition.py`):**
   - Demonstrate realistic zero-token composition across 4 isolated subpackages (`prompts` + `safety` + `budget` + `batch`):
     - Register a persona + 2 skills in `InMemoryPromptRegistry` and compile with `PromptCompiler`.
     - Sanitize untrusted user input with `InputGuard` (`agentkit.safety`) and pass `wrapped_text` into `SkillSelectionRequest(user_input=...)`.
     - Feed `compiled.system_text`, `compiled.user_text`, and `cache_prefix_chars=compiled.cache_prefix_chars` into `CallSpec` (`agentkit.budget`) and run `DefaultTokenEstimator.estimate(...)`, verifying `estimate.cached_input_tokens > 0` and cached cost discount vs. `cache_prefix_chars=0`.
     - Feed `BatchItem(item_id=..., payload=..., cache_key=compiled.cache_key)` into `BatchRunner` (`agentkit.batch`, `group_by_cache_key=True`), verifying items sharing the same persona+skills prefix are grouped consecutively by `compiled.cache_key` while preserving original output order.

3. **Version Bump `0.5.1` -> `0.6.0` & Docs Sync:**
   - Update `pyproject.toml`, `src/agentkit/__init__.py`, `CITATION.cff`, `specs/000-architecture-and-modules.md`, `docs/SYNC_CONTEXT.md`, and `README.md`.

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest -W default --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. `.\.venv\Scripts\python.exe examples/simulate_routing.py`
5. Wheel `--no-deps` smoke check (standard PEP 517 `pip wheel . --no-deps`):
   - Verify zero `project.license` deprecation warnings;
   - Verify `agentkit/py.typed` is inside `agentkit-0.6.0-py3-none-any.whl`;
   - Install `--no-deps --target <tmp>\site` and verify in `python -I` that `agentkit.__version__ == "0.6.0"` and all **7** subpackages (`budget`, `structured`, `batch`, `media`, `evals`, `safety`, `prompts`) import cleanly;
   - Clean up all temp artifacts before committing.

Then stage ONLY the Block 1 files (do NOT use `git add -A` because of untracked `.agents/skills/` and pre-existing `py.typed` stat) and create **1 atomic English Conventional Commit**:
- Message: `chore(release): harden agentkit.prompts cache key, add E2E composition tests, and bump to v0.6.0`
- Do NOT `git push` and do NOT create Git tags.

Report back with:
- **(a) Files**: modified and created files.
- **(b) Verification**: exact command outputs, test counts, warnings, coverage %, mypy, ruff, simulation, and wheel/`py.typed` check results.
- **(c) Summary**: edge cases/fixes, commit hash, and `git status -sb`.
