# agentkit

Lightweight, zero-framework, stdlib-first Python 3.11+ toolkit for production AI-agent infrastructure.

Core modules have **zero mandatory third-party runtime dependencies** (Python 3.11+ stdlib + `sqlite3` in WAL mode). Optional integrations (`tiktoken`, `pydantic`, `tzdata`) live strictly in `pyproject.toml` extras.

> **Positioning**: `agentkit` is an embedded, stdlib-first defensive infrastructure and FinOps toolkit (not an agent framework) designed to run standalone in-process or hybrid with Cloudflare AI Gateway / OpenRouter (`base_url` swap). Planned public PyPI distribution brand: **`wenna-agentkit`** — see [docs/market_positioning_and_strategy.md](docs/market_positioning_and_strategy.md).

## Module Matrix

| Subpackage | Status | Responsibility |
| --- | --- | --- |
| `agentkit.budget` | **Wave 1 + v0.5.0 + v0.6.0 (Implemented)** | Pre-flight token estimation, SQLite WAL quota ledger (`quota_group_id`), `ActorQuotaGuard` (`PlanRegistry`, `GuardedBudgetRouter`), `TieredBudgetRouter`, `RetrySamplingPolicy`, circuit breaker, Gemini, OpenAI-compat, Cloudflare AI Gateway helpers & `LlamaServerClient` adapters, `TimeoutExecutor` |
| `agentkit.structured` | **Wave 2A + v0.5.0 (Implemented)** | `extract_json` / `strip_thinking_and_fences`, `PipeTableSerializer`, zero-token immutable normalizers, `DefaultPayloadMerger` (`protected_keys`), `StructuredPipeline`, `ConversationalDraftEngine`, optional `PydanticVerifier` |
| `agentkit.batch` | **Wave 2B (Implemented)** | `RunFingerprint`, `BatchRunner` (`cache_key` grouping, original order preserved), `SQLiteCheckpointStore` WAL, `FlightRecorder`, atomic `FileTraceStore` & `RingBufferJsonlTraceStore` |
| `agentkit.media` | **Wave 2C (Implemented)** | Streaming SHA-256 discovery, `MediaPreIndexer`, `SQLiteMediaCacheStore` WAL, `AtomicJsonMediaCacheStore`, `prune_directory_lru` |
| `agentkit.evals` | **Wave 3 (Implemented)** | `DualLayerEvaluator` (L1 deterministic + L2 degradable judge), event-sourced `UsageReportBuilder` (peak 60s RPM/TPM & mock filter), Markdown report renderers |
| `agentkit.safety` | **Wave 6B + v0.5.0 (Implemented)** | 0-token `InputGuard` (size/spam/EN+PT-BR injection + XML fence escaping), checksum-validated PII/secret redactors, and `CodeAndEnvRedactor` (`sanitize_for_cloud`) |
| `agentkit.prompts` | **Wave 10A–10C + v0.6.0 (Implemented)** | Prefix-cache-stable `InMemoryPromptRegistry` & `ScopedPromptRegistry`, stdlib Markdown skill/bundle loaders (`load_skill_markdown` / `load_skills_from_dir` / `load_skill_bundles`), 0-token `RuleBasedSkillRouter`, `LRUPromptPrefixCache`, and 3-layer `PromptCompiler` |

## What's New in `v0.6.0`

- **`agentkit.prompts` (7th isolated subpackage)**: stdlib-only persona/skill registry (`InMemoryPromptRegistry`, `ScopedPromptRegistry` with `project > global > builtin` shadowing and `<scope>:<id>` lookup), BOM-safe Markdown frontmatter & `SKILL.md` bundle loaders (`load_skill_markdown` with `name`/`description` aliases, `load_skills_from_dir`, `load_skill_bundles`), deterministic 0-token `RuleBasedSkillRouter`, thread-safe `LRUPromptPrefixCache`, and 3-layer KV-cache-stable `PromptCompiler`.
- **Cloudflare AI Gateway helper (`agentkit.budget.providers.cloudflare`)**: stdlib anti-SSRF `CloudflareGatewayConfig`, `resolve_cf_gateway_url`, `is_cf_gateway_url`, `cf_gateway_headers_for_url`, and `make_cf_gateway_opener` (`add_unredirected_header` scoped strictly to `gateway.ai.cloudflare.com`).
- **Content-aware prefix cache invalidation**: `PromptCompiler` lookup keys include `persona.role`, active `skill.instructions`, and (when `include_skill_index=True`) unselected `skill.summary`, preventing stale cache hits on `overwrite=True` without version bumps.
- **E2E cross-module composition**: offline tests validate zero-token flow across `prompts` -> `safety` -> `budget` -> `batch` while preserving strict horizontal isolation.
- **PEP 561 typing & PEP 639 packaging**: ships `agentkit/py.typed` and standard `license = "MIT"` metadata (zero `project.license` deprecation warnings).

## What's New in `v0.5.0`

- **`LlamaServerClient` (`agentkit.budget`)**: stdlib-first `llama.cpp` server client (`/health`, `/models`, `/props`, `/tokenize`, `/slots`, `/infill`, `chat()`) with duck-typed `HttpTransport` (`urllib` default, `httpx.Client` compatible) and KV-cache telemetry.
- **`RetrySamplingPolicy` (`agentkit.budget`)**: deterministic `SamplingParams` temperature/seed progression across bounded retry attempts.
- **`TieredBudgetRouter` (`agentkit.budget`)**: strict per-tier routing (`TierLaneConfig`) over a shared `QuotaLedger` with fail-closed `PromptSanitizer` gate.
- **`CodeAndEnvRedactor` (`agentkit.safety`)**: `sanitize_for_cloud` code/env secret and path redaction for cloud escalation.
- **`strip_thinking_and_fences` (`agentkit.structured`)**: clean `<think>` block and markdown code fence stripping (`strip_thinking_and_outer_fences`).

## How Applications Compose `agentkit`

Each subpackage stays strictly isolated (zero cross-subpackage imports). Host applications compose them via thin glue:

```mermaid
flowchart LR
    Safety["InputGuard (0-token sanitize + XML wrap)"] --> Prompts["PromptCompiler (3-layer prefix cache)"]
    Media["MediaPreIndexer (SHA-256 cache)"] --> Batch["BatchRunner (checkpoint + cache_key group)"]
    Prompts --> Batch
    Batch --> Budget["BudgetRouter (pre-flight + SQLite WAL)"]
    Budget --> Structured["StructuredPipeline (Normalize -> Verify -> Repair)"]
    Structured --> Evals["UsageReportBuilder / DualLayerEvaluator"]
```

## Documentation

- [docs/SYNC_CONTEXT.md](docs/SYNC_CONTEXT.md) — Live project state, locked decisions, and wave checklist (SSoT).
- [specs/000-architecture-and-modules.md](specs/000-architecture-and-modules.md) — Executable specs (`000`–`005`): [budget](specs/001-budget-spec.md), [structured](specs/002-structured-spec.md), [safety](specs/003-safety-spec.md), [batch / media / evals](specs/004-batch-media-evals-spec.md), [prompts](specs/005-prompts-spec.md).
- [docs/ARCHITECTURE_DECISIONS.md](docs/ARCHITECTURE_DECISIONS.md) — Architecture Decision Records (`ADR-001`–`ADR-007`).
- [docs/architecture.md](docs/architecture.md) — High-level architectural overview and cross-module composition flows.
- [docs/roadmap.md](docs/roadmap.md) — Forward-looking `v0.5.0+` candidate evolutions.
- [docs/market_positioning_and_strategy.md](docs/market_positioning_and_strategy.md) — Market comparison, 2-adapter discipline, 3-stage hybrid API map, and `wenna-agentkit` branding.
- [LICENSE](LICENSE) — MIT License.

## Quick Setup

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

Optional extras:

- `pip install -e ".[tiktoken]"` — exact tokenizer counts when available (otherwise calibrated char/token ratio).
- `pip install -e ".[tzdata]"` — full IANA timezone database on Windows (e.g., for non-US provider reset zones).
- `pip install -e ".[pydantic]"` — optional Pydantic v2 `PydanticVerifier` adapter in `agentkit.structured`.

## Zero-Token Simulation

Run the end-to-end simulation composing `budget`, `structured`, `batch`, and `evals` (uses a temporary directory, zero API calls, leaves no files behind):

```powershell
.\.venv\Scripts\python.exe examples/simulate_routing.py
```

## Selective Vendoring CLI

Copy only the subpackages you need into any standalone project (writes `VENDOR_MANIFEST.json` with SHA-256 checksums):

```powershell
# Single module
.\.venv\Scripts\python.exe tools/vendor.py --dest path\to\project --modules structured

# Multiple modules (or 'all')
.\.venv\Scripts\python.exe tools/vendor.py --dest path\to\project --modules budget batch --dry-run
.\.venv\Scripts\python.exe tools/vendor.py --dest path\to\project --modules all --force
```
