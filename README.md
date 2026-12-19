# agentkit

Lightweight, zero-framework, stdlib-first Python 3.11+ toolkit for production AI-agent infrastructure.

Core modules have **zero mandatory third-party runtime dependencies** (Python 3.11+ stdlib + `sqlite3` in WAL mode). Optional integrations (`tiktoken`, `pydantic`, `tzdata`) live strictly in `pyproject.toml` extras.

> **Positioning**: `agentkit` is an embedded, stdlib-first defensive infrastructure and FinOps toolkit (not an agent framework) designed to run standalone in-process or hybrid with Cloudflare AI Gateway / OpenRouter (`base_url` swap). Planned public PyPI distribution brand: **`wenna-agentkit`** — see [docs/market_positioning_and_strategy.md](docs/market_positioning_and_strategy.md).

## Module Matrix

| Subpackage | Status | Responsibility |
| --- | --- | --- |
| `agentkit.budget` | **Wave 1 + v0.4.0 (Implemented)** | Pre-flight token estimation, SQLite WAL quota ledger (`quota_group_id`), `ActorQuotaGuard` (`PlanRegistry`, `GuardedBudgetRouter`), circuit breaker, Gemini & OpenAI-compat REST adapters (inline base64), `TimeoutExecutor` |
| `agentkit.structured` | **Wave 2A + v0.4.0 (Implemented)** | `extract_json` (`<think>` stripping), `PipeTableSerializer`, zero-token immutable normalizers, `DefaultPayloadMerger` (`protected_keys`), `StructuredPipeline`, `ConversationalDraftEngine`, optional `PydanticVerifier` |
| `agentkit.batch` | **Wave 2B (Implemented)** | `RunFingerprint`, `BatchRunner` (`cache_key` grouping, original order preserved), `SQLiteCheckpointStore` WAL, `FlightRecorder`, atomic `FileTraceStore` & `RingBufferJsonlTraceStore` |
| `agentkit.media` | **Wave 2C (Implemented)** | Streaming SHA-256 discovery, `MediaPreIndexer`, `SQLiteMediaCacheStore` WAL, `AtomicJsonMediaCacheStore`, `prune_directory_lru` |
| `agentkit.evals` | **Wave 3 (Implemented)** | `DualLayerEvaluator` (L1 deterministic + L2 degradable judge), event-sourced `UsageReportBuilder` (peak 60s RPM/TPM & mock filter), Markdown report renderers |
| `agentkit.safety` | **Wave 6B (Implemented)** | 0-token `InputGuard` (size/spam/EN+PT-BR injection + XML fence escaping) and checksum-validated PII/secret redactors (CPF, CNPJ, Luhn card, email, phone, tokens) |

## How Applications Compose `agentkit`

Each subpackage stays strictly isolated (zero cross-subpackage imports). Host applications compose them via thin glue:

```mermaid
flowchart LR
    Media["MediaPreIndexer (SHA-256 cache)"] --> Batch["BatchRunner (checkpoint + FlightRecorder)"]
    Batch --> Budget["BudgetRouter (pre-flight + SQLite WAL)"]
    Budget --> Structured["StructuredPipeline (Normalize -> Verify -> Repair)"]
    Structured --> Evals["UsageReportBuilder / DualLayerEvaluator"]
```

## Documentation

- [docs/architecture.md](docs/architecture.md) — Module boundaries, PEP 544 protocols, SQLite WAL schemas, and configurable trade-offs.
- [docs/market_positioning_and_strategy.md](docs/market_positioning_and_strategy.md) — Market comparison, 2-adapter discipline, 3-stage hybrid API map, and `wenna-agentkit` branding.
- [docs/lessons_and_roadmap.md](docs/lessons_and_roadmap.md) — Empirical lessons, comparative references, and wave status checklist.
- [docs/roadmap.md](docs/roadmap.md) — Evolution roadmap, candidate tweaks, and decision log for future iterations.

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
