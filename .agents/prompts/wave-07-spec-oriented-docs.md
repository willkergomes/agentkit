Execute **Wave 07 — Spec-Oriented Documentation, `specs/`, `SYNC_CONTEXT`, `.agents/` & OSS Governance** for `D:\Projects\api\agentkit` (baseline `v0.4.0`).

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-07-spec-oriented-docs.md` — save this exact 3-block wave prompt verbatim.
2. `specs/000-architecture-and-modules.md`
3. `specs/001-budget-spec.md`
4. `specs/002-structured-spec.md`
5. `specs/003-safety-spec.md`
6. `specs/004-batch-media-evals-spec.md`
7. `docs/SYNC_CONTEXT.md`
8. `docs/ARCHITECTURE_DECISIONS.md`
9. `LICENSE` — standard MIT License (`Copyright (c) 2026 Willker Gomes`).
10. `CITATION.cff` — valid CFF 1.2.0 metadata for `agentkit` (`version: 0.4.0`, `license: MIT`, `repository-code: https://github.com/willkergomes/agentkit`, author `Willker Gomes`).

### Files to Update
1. `AGENTS.md`
2. `.agents/ORCHESTRATOR_ARCHITECT.md`
3. `.agents/EXECUTOR.md`
4. `docs/architecture.md`
5. `docs/roadmap.md`
6. `docs/lessons_and_roadmap.md`
7. `README.md`
8. `tests/test_architecture_health.py`

### Out of Scope (DO NOT TOUCH)
- Do NOT modify any file under `src/agentkit/`, `pyproject.toml`, `tools/`, `examples/`, `.github/`, or any test file other than `tests/test_architecture_health.py`.
- Do NOT bump version (stay on `0.4.0`).
- Do NOT create Git tags and do NOT run `git push`.

---

## Block 2 — Exact Contracts & Edge Cases

1. **Ground-Truth Verification First:**
   - Before writing `specs/*.md`, read `src/agentkit/*/__init__.py` (and `protocols.py`/`models.py` as needed) plus existing `docs/architecture.md`, `docs/roadmap.md`, and `docs/lessons_and_roadmap.md`. Every exported symbol, `Protocol`, dataclass, `ErrorKind`, and invariant documented in `specs/` MUST match the actual `v0.4.0` implementation with zero invented names or drift.
   - Do NOT copy Java-specific concepts (no Maven, BOM, Spring, Quarkus, ArchUnit, Spotless); keep everything strictly native to Python 3.11+ `agentkit`.

2. **`AGENTS.md` (concise, English, ~30–45 lines):**
   - **Non-Negotiable Constraints**: Python 3.11+ stdlib-first core (`sqlite3` WAL only; optional extras `tiktoken`, `pydantic`, `tzdata` strictly lazy-imported); strict horizontal isolation across all **6** subpackages (`budget`, `structured`, `batch`, `media`, `evals`, `safety`) via PEP 544 `Protocol`s; security (API keys in headers only, never raw secrets in `RedactionResult`); resilience & FinOps (`DENY_ACTOR_QUOTA` never mutates `CircuitBreaker`, transient vs. fatal classification); offline-first deterministic tests (`>= 90%` coverage).
   - **Spec-Driven Workflow & Verification**: read Hot docs first; align/update `specs/*.md` before new waves or public `Protocol` changes; archive each wave prompt in `.agents/prompts/wave-XX-<name>.md`; run `pytest --cov=agentkit --cov-fail-under=90` (includes `tests/test_architecture_health.py`), `mypy --strict`, `ruff`, and wheel `--no-deps` check when Python modules/exports change; update `docs/SYNC_CONTEXT.md`; run a pre-release Hardening wave before any new version tag.
   - **Git Hygiene**: 1 atomic English Conventional Commit per wave, clean `git status`, never `git push` unless requested.
   - **Documentation Tiering (Hot / Warm / Cold)**:
     - **Hot**: `AGENTS.md`, `docs/SYNC_CONTEXT.md`, `.agents/ORCHESTRATOR_ARCHITECT.md`, `.agents/EXECUTOR.md`.
     - **Warm**: `specs/*.md`, `docs/ARCHITECTURE_DECISIONS.md`, `docs/architecture.md`, `docs/roadmap.md`, `docs/market_positioning_and_strategy.md`, `README.md`.
     - **Cold**: `docs/lessons_and_roadmap.md` (historical empirical lessons), `.agents/prompts/*`.

3. **`.agents/ORCHESTRATOR_ARCHITECT.md` & `.agents/EXECUTOR.md`:**
   - Update both to include all **6** subpackages (`budget`, `structured`, `batch`, `media`, `evals`, `safety`) and align with `AGENTS.md`.
   - `ORCHESTRATOR_ARCHITECT.md`: read-only boundary, Spec-Driven flow (`specs/*.md` + `docs/SYNC_CONTEXT.md`), 3-Block prompt format, subagent model policy (`flash` vs `pro`/`inherit`), approval gate before dispatching `python-executor`, pre-release Hardening wave requirement.
   - `EXECUTOR.md`: strict Block 1 scope, SemVer breaking-change stop rule (`v0.4.0+` public `Protocol`s/signatures), prompt archival in `.agents/prompts/wave-XX-<name>.md`, full verification checklist (`pytest --cov=agentkit --cov-fail-under=90`, `mypy --strict`, `ruff`, wheel `--no-deps` when applicable, `docs/SYNC_CONTEXT.md` update), 1 atomic English Conventional Commit (no `git push`), 3-part report `(a) Files`, `(b) Verification`, `(c) Summary`.

4. **`docs/SYNC_CONTEXT.md` (crisp live SSoT, ~30–40 lines):**
   - `## Current State`: `v0.4.0`, Python 3.11+ stdlib-first, 6 isolated subpackages, offline verification baseline (`>= 90%` coverage, `mypy --strict`, `ruff`, CI).
   - `## Locked Architectural Decisions`: stdlib-first core + lazy extras, PEP 544 horizontal isolation, `SQLite` WAL + pluggable external store protocols, dual consumption (`pip` + `tools/vendor.py`), `wenna-agentkit` public branding (`ADR-005`), spec-oriented docs (`ADR-006`).
   - `## Wave Checklist`: concise checklist from Wave 1 through Wave 6C (`v0.4.0`) plus **Wave 07 — Spec-Oriented Docs, `specs/`, `SYNC_CONTEXT`, & OSS Governance** marked `[x]`.

5. **`docs/ARCHITECTURE_DECISIONS.md`:**
   - Extract `ADR-001` through `ADR-005` from `docs/roadmap.md` cleanly (preserving full context and rationale).
   - Add `ADR-006: Spec-Oriented Documentation & Versioned Wave Prompts` (why `specs/*.md`, `docs/SYNC_CONTEXT.md`, and `.agents/prompts/` exist and how they reduce agent context drift).

6. **`docs/roadmap.md` & `docs/lessons_and_roadmap.md` & `docs/architecture.md`:**
   - `docs/roadmap.md`: keep strictly as future backlog (`v0.5.0+`, including `agentkit.safety` candidate evolutions) with links to `docs/SYNC_CONTEXT.md` and `docs/ARCHITECTURE_DECISIONS.md` (remove duplicated ADRs).
   - `docs/lessons_and_roadmap.md`: preserve empirical lessons and reference map intact as Cold historical record; add a concise banner at the top noting that live wave status moved to `docs/SYNC_CONTEXT.md` and module contracts moved to `specs/*.md`.
   - `docs/architecture.md`: keep concise high-level architectural overview and cross-module composition flows, linking to `specs/000`–`specs/004` as authoritative contracts (avoid duplicating detailed tables already in `specs/`).

7. **`specs/` (5 concise, executable Python-native contracts):**
   - `specs/000-architecture-and-modules.md`: 6-subpackage topology, PEP 544 isolation, stdlib-first + lazy extras (`tiktoken`, `pydantic`, `tzdata`), AST governance rules in `tests/test_architecture_health.py` (line ceilings `500` default / `820` `ledger.py`, zero cross-subpackage imports, zero core third-party imports), dual consumption (`pip` vs `tools/vendor.py`), verification gates.
   - `specs/001-budget-spec.md`: `ErrorKind` taxonomy, `AccountProfile` (`quota_group_id`, `Modality`, `modality_priorities`), `CallSpec`/`MediaItem` (inline base64 + `max_inline_media_bytes`), `TokenEstimator`/EWMA calibration, `SQLiteQuotaLedger` (WAL, Pacific DST, group quotas, idempotent migration), `CircuitBreaker`, `BudgetRouter` (`_QuotaPacer`, `TimeoutExecutor`), `ActorQuotaGuard`/`PlanRegistry`/`ActorQuotaStore`/`GuardedBudgetRouter` (`DENY_ACTOR_QUOTA` never mutates breaker), `GeminiRESTProvider` & `OpenAICompatibleRESTProvider`.
   - `specs/002-structured-spec.md`: `extract_json` + `strip_thinking_blocks`, `PipeTableSerializer`, zero-token normalizers, `DefaultPayloadMerger` (`protected_keys`), `StructuredPipeline`, `PydanticVerifier` (lazy extra), `ConversationalDraftEngine` (`IntentRouter`, compressed history window, `max_turns`, `0`/`False` filled-field semantics).
   - `specs/003-safety-spec.md`: `InputGuard`, `GuardConfig`, `GuardRejectionReason`, `RegexInjectionDetector` (EN + PT-BR), `wrap_untrusted_text` (closing-tag escape), validated PII/secret redactors (`SecretTokenRedactor`, `EmailRedactor`, `CreditCardRedactor` Luhn, `CnpjRedactor`, `CpfRedactor`, `PhoneRedactor`), zero-raw-secret invariant.
   - `specs/004-batch-media-evals-spec.md`: `batch` (`RunFingerprint`, `SQLiteCheckpointStore`, `FlightRecorder`, `FileTraceStore`, `RingBufferJsonlTraceStore`, `BatchRunner`), `media` (`compute_file_sha256`, `discover_media_assets`, `SQLiteMediaCacheStore`, `AtomicJsonMediaCacheStore`, `MediaPreIndexer`, `prune_directory_lru`), `evals` (`DualLayerEvaluator`, `UsageReportBuilder` incl. read-only SQLite URI + `peak_rpm_60s`/`peak_tpm_60s`/`projected_rpd_24h` + `exclude_mock_models`, Markdown renderers).

8. **`README.md`:**
   - Update `## Documentation` to link `docs/SYNC_CONTEXT.md`, `specs/` (`000`–`004`), `docs/ARCHITECTURE_DECISIONS.md`, `docs/architecture.md`, `docs/roadmap.md`, `docs/market_positioning_and_strategy.md`, and `LICENSE`.

9. **`tests/test_architecture_health.py`:**
   - Update `test_version_consistency_and_governance_docs()` to verify:
     - `docs/SYNC_CONTEXT.md`, `docs/ARCHITECTURE_DECISIONS.md`, `LICENSE`, `CITATION.cff`, and all 5 `specs/*.md` files exist and are non-empty;
     - `AGENTS.md` references `.agents/`, `docs/SYNC_CONTEXT.md`, and `specs/`.

10. **Git Hygiene Check:**
    - Check `git status -sb` first. If `docs/market_positioning_and_strategy.md` appears modified with an empty `git diff`, normalize/refresh it cleanly without altering its content.

---

## Block 3 — Verification Gate

Run all checks in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
*(Wheel `--no-deps` check is N/A for this wave because `src/agentkit/` and `pyproject.toml` are untouched.)*

Then create **1 atomic English Conventional Commit**:
- Message: `docs: adopt spec-oriented documentation, specs/, SYNC_CONTEXT, and updated governance`
- Do NOT `git push` and do NOT create tags.

Report back with:
- **(a) Files**: modified and created files.
- **(b) Verification**: exact command outputs, test counts, coverage %, mypy & ruff results.
- **(c) Summary**: any edge cases/fixes, commit hash, and `git status -sb`.
