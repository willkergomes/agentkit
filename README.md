# agentkit

Lightweight, zero-framework, stdlib-first Python 3.11+ toolkit for production AI-agent infrastructure.

Core modules have **zero mandatory third-party runtime dependencies** (Python 3.11+ stdlib + `sqlite3` in WAL mode). Optional integrations (`tiktoken`, `pydantic`, `tzdata`) live strictly in `pyproject.toml` extras.

## Module Matrix

| Subpackage | Status | Responsibility |
| --- | --- | --- |
| `agentkit.budget` | **Wave 1 (Implemented)** | Pre-flight token estimation, SQLite WAL quota ledger, EWMA/quantile self-calibration, circuit breaker, admission control & multi-account/model routing, stdlib Gemini REST adapter |
| `agentkit.structured` | Wave 2 (Stub) | `PipeTableSerializer`, `Normalize -> Verify -> Repair` pipeline |
| `agentkit.batch` | Wave 2 (Stub) | `BatchRunner`, fingerprint checkpointing, `FlightRecorder` |
| `agentkit.media` | Wave 2 (Stub) | SHA-256 `MediaPreIndexer` |
| `agentkit.evals` | Wave 3 (Stub) | `DualLayerEvaluator`, trace-based `UsageReport` |

## Documentation

- [docs/architecture.md](docs/architecture.md) — Module boundaries, PEP 544 protocols, SQLite WAL schema, and configurable trade-offs.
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
- `pip install -e ".[pydantic]"` — optional schema integration for Wave 2 `structured`.
