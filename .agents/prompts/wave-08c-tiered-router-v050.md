Execute **Wave 08C — `TieredBudgetRouter` + `v0.5.0` Version Bump & Docs Sync** for `D:\Projects\api\agentkit`.

---

## Block 1 — Scope & Files

### Files to Create
1. `.agents/prompts/wave-08c-tiered-router-v050.md` — save this exact 3-block wave prompt verbatim.
2. `src/agentkit/budget/tiered.py` (`<= 250` lines)
3. `tests/budget/test_tiered.py`

### Files to Update
1. `src/agentkit/budget/__init__.py`
2. `pyproject.toml` (bump `version = "0.5.0"`, keep `name = "agentkit"`)
3. `src/agentkit/__init__.py` (`__version__ = "0.5.0"`)
4. `CITATION.cff` (`version: "0.5.0"`)
5. `specs/000-architecture-and-modules.md` (update baseline to `v0.5.0`)
6. `docs/SYNC_CONTEXT.md` (update current state to `v0.5.0` and mark Wave 08C `[x]`)
7. `README.md` (add concise `v0.5.0` highlights: `LlamaServerClient`, `RetrySamplingPolicy`, `TieredBudgetRouter`, `CodeAndEnvRedactor`, `strip_thinking_and_fences`)

### Out of Scope (DO NOT TOUCH)
- Do NOT touch `safety/`, `structured/`, `batch/`, `media/`, `evals/`, `tools/`, `examples/`, `.github/`, `src/agentkit/budget/ledger.py`, `src/agentkit/budget/router.py`, or any other test files.
- Keep `name = "agentkit"` in `pyproject.toml`.
- Do NOT run `git push` and do NOT create Git tags (tags are only created after Wave 08D Hardening).

---

## Block 2 — Exact Contracts & Edge Cases

1. **`src/agentkit/budget/tiered.py`** (pure stdlib, **ZERO** imports from `agentkit.safety` or any sibling subpackage, `<= 250` lines):
   - `SanitizationDecision` (`@dataclass(frozen=True)`):
     - `allowed: bool`
     - `text: str`
     - `redactions_count: int = 0`
     - `rejection_reason: str | None = None`
   - `@runtime_checkable class PromptSanitizer(Protocol)`:
     - `def sanitize(self, text: str, *, tier: str, external_untrusted: bool = False) -> SanitizationDecision: ...`
   - `TierLaneConfig` (`@dataclass(frozen=True)`):
     - `tier: str`
     - `profile: AccountProfile`
     - `provider: LLMProvider`
     - `require_sanitizer: bool = False`
     - `router_config: RouterConfig | None = None`
     - Validate in `__post_init__`: `tier.strip()` must be non-empty (else `ValueError`).
   - `TieredCallResult` (`@dataclass(frozen=True)`):
     - `ok: bool`
     - `tier: str`
     - `action: RoutingAction`
     - `profile_id: str = ""`
     - `model: str = ""`
     - `text: str = ""`
     - `usage: ActualUsage | None = None`
     - `error: ProviderError | None = None`
     - `rejection_reason: str | None = None`
     - `redactions_count: int = 0`
     - `wait_seconds: float | None = None`
     - `decision: RoutingDecision | None = None`
   - `TieredBudgetRouter`:
     - `__init__(self, ledger: QuotaLedger, lanes: Sequence[TierLaneConfig], *, estimator: TokenEstimator | None = None, sanitizer: PromptSanitizer | None = None, default_router_config: RouterConfig | None = None) -> None`:
       - Raise `ValueError` if `lanes` is empty or if duplicate `profile.profile_id` appears across lanes.
       - Group lanes by normalized `tier = lane.tier.strip()`.
       - For each tier, build one isolated `BudgetRouter(profiles, ledger, estimator=estimator, config=tier_router_config)` where `tier_router_config` is the first non-`None` `lane.router_config` in that tier or `default_router_config`. All tier routers share the exact same `ledger`.
       - Track whether a tier requires sanitization (`any(lane.require_sanitizer for lane in tier_lanes)`).
     - Properties/helpers:
       - `tiers -> tuple[str, ...]` (ordered tuple of configured tier names)
       - `router_for(tier: str) -> BudgetRouter | None`
     - `plan_call(self, tier: str, spec: CallSpec) -> RoutingDecision`:
       - Strict per-tier routing (NEVER falls over to another tier).
       - If `tier.strip()` is not configured, return `RoutingDecision(action=RoutingAction.DENY, reason=f"unknown_tier:{tier}")`.
       - Otherwise delegate to `self._routers[key].plan_call(spec)`.
     - `invoke(self, tier: str, spec: CallSpec, *, external_untrusted: bool = False) -> TieredCallResult`:
       1. Normalize `key = tier.strip()`. If not in `self._routers`, return `TieredCallResult(ok=False, tier=key, action=RoutingAction.DENY, rejection_reason=f"unknown_tier:{tier}")`.
       2. Sanitization gate: if `self._requires_sanitizer[key]` is `True`:
          - If `self._sanitizer is None`: **fail-closed** — return `TieredCallResult(ok=False, tier=key, action=RoutingAction.DENY, rejection_reason="sanitizer_required")` without touching `BudgetRouter` or `CircuitBreaker`.
          - Run `san = self._sanitizer.sanitize(spec.prompt_text, tier=key, external_untrusted=external_untrusted)`.
          - If `not san.allowed`: return `TieredCallResult(ok=False, tier=key, action=RoutingAction.DENY, rejection_reason=san.rejection_reason or "safety_rejected", redactions_count=san.redactions_count)` **without touching `BudgetRouter` or `CircuitBreaker`**.
          - Else replace prompt cleanly via `dataclasses.replace(spec, prompt_text=san.text)` and record `redactions_count = san.redactions_count`.
       3. Call `decision = router.plan_call(eff_spec)`.
       4. If `decision.action not in (RoutingAction.ALLOW, RoutingAction.FALLBACK, RoutingAction.DOWNGRADE)` or `decision.profile is None` or `decision.estimate is None`:
          - Return `TieredCallResult(ok=False, tier=key, action=decision.action, profile_id=decision.profile.profile_id if decision.profile else "", model=decision.profile.model if decision.profile else "", rejection_reason=decision.reason, redactions_count=redactions_count, wait_seconds=decision.wait_seconds, decision=decision)`.
       5. Invoke `provider = self._providers[profile.profile_id]`:
          - On `ProviderCallError as exc`: call `router.record_error(profile.profile_id, exc.error, reservation_id=decision.reservation_id)` and return `TieredCallResult(ok=False, tier=key, action=decision.action, profile_id=profile.profile_id, model=profile.model, error=exc.error, rejection_reason=exc.error.message, redactions_count=redactions_count, decision=decision)`.
          - On success: call `router.record_outcome(profile.profile_id, eff_spec, estimate, resp.usage, rate_limits=resp.rate_limits, reservation_id=decision.reservation_id, effective_thinking_level=decision.effective_thinking_level)` and return `TieredCallResult(ok=True, tier=key, action=decision.action, profile_id=profile.profile_id, model=profile.model, text=resp.text, usage=resp.usage, redactions_count=redactions_count, decision=decision)`.
   - Re-export `PromptSanitizer`, `SanitizationDecision`, `TierLaneConfig`, `TieredBudgetRouter`, `TieredCallResult` in `src/agentkit/budget/__init__.py` (sorted `__all__`).

2. **Offline Unit Tests (`tests/budget/test_tiered.py`):**
   - Strict tier isolation: when `"local"` provider hits `FATAL_QUOTA_DAILY` / `PROVIDER_5XX` and breaker opens, calling `invoke("local", ...)` returns `ok=False` (`DENY`) and **NEVER** invokes `"paid"` provider.
   - Shared `QuotaLedger` across tiers (usage recorded in both tiers visible on the same `SQLiteQuotaLedger`).
   - `require_sanitizer=True` fail-closed when `sanitizer=None` (`rejection_reason="sanitizer_required"`).
   - `PromptSanitizer` rejection returns `ok=False`, `action=DENY`, `rejection_reason`, and **never** mutates provider `CircuitBreaker` or invokes provider.
   - `PromptSanitizer` allow rewrites `prompt_text` sent to provider and reports `redactions_count`.
   - `ProviderCallError` updates breaker and releases reservation cleanly.
   - `WAIT` decision returns `ok=False`, `action=WAIT`, `wait_seconds`.
   - `unknown_tier`, empty `lanes`, blank `tier`, and duplicate `profile_id` validation.

3. **Version Bump (`0.4.0` -> `0.5.0`) & Docs Sync:**
   - Update `pyproject.toml` (`version = "0.5.0"`, keep `name = "agentkit"`), `src/agentkit/__init__.py` (`__version__ = "0.5.0"`), `CITATION.cff` (`version: "0.5.0"`), `specs/000-architecture-and-modules.md`, `docs/SYNC_CONTEXT.md`, and `README.md`.

---

## Block 3 — Verification Gate

Run in Windows PowerShell 5.1 (using `;`, not `&&`):
1. `.\.venv\Scripts\pytest --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py`
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. Wheel `--no-deps` smoke check in `python -I` building `agentkit-0.5.0-py3-none-any.whl` and verifying `agentkit.__version__ == "0.5.0"` plus importing `TieredBudgetRouter`, `TierLaneConfig`, `PromptSanitizer` from `agentkit.budget` (clean up temp artifacts before committing).

Then create **1 atomic English Conventional Commit**:
- Message: `feat(budget): add TieredBudgetRouter and bump agentkit to v0.5.0`
- Do NOT `git push` and do NOT create tags.

Report back with:
- **(a) Files**: modified and created files (with line count of `tiered.py`).
- **(b) Verification**: exact command outputs, test counts, coverage %, mypy, ruff, and wheel check results.
- **(c) Summary**: edge cases/fixes, commit hash, and `git status -sb`.
