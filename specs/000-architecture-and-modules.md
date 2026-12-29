# Spec 000 — Architecture, Module Topology & Governance

**Baseline**: `agentkit v0.6.0` (`pyproject.toml` and `agentkit.__version__`)

## 1. Subpackage Topology (7 Isolated Subpackages)

`src/agentkit/` comprises exactly **7** horizontally isolated subpackages:

| Subpackage | Core Responsibility | Spec |
| --- | --- | --- |
| `agentkit.budget` | Pre-flight token estimation, SQLite WAL quota ledger, circuit breaker, routing, actor quotas, stdlib REST adapters | [001-budget-spec.md](001-budget-spec.md) |
| `agentkit.structured` | JSON/`<think>` extraction, `PipeTableSerializer`, zero-token normalizers, `DefaultPayloadMerger`, `StructuredPipeline`, `ConversationalDraftEngine` | [002-structured-spec.md](002-structured-spec.md) |
| `agentkit.safety` | 0-token `InputGuard`, EN/PT-BR injection detection, XML envelope escaping, checksum-validated PII/secret redactors | [003-safety-spec.md](003-safety-spec.md) |
| `agentkit.batch` | `RunFingerprint`, `BatchRunner`, `SQLiteCheckpointStore`, `FlightRecorder`, `FileTraceStore`, `RingBufferJsonlTraceStore` | [004-batch-media-evals-spec.md](004-batch-media-evals-spec.md) |
| `agentkit.media` | Streaming SHA-256 discovery, `MediaPreIndexer`, `SQLiteMediaCacheStore`, `AtomicJsonMediaCacheStore`, `prune_directory_lru` | [004-batch-media-evals-spec.md](004-batch-media-evals-spec.md) |
| `agentkit.evals` | `DualLayerEvaluator` (L1 deterministic + L2 degradable judge), event-sourced `UsageReportBuilder`, Markdown renderers | [004-batch-media-evals-spec.md](004-batch-media-evals-spec.md) |
| `agentkit.prompts` | Prefix-cache-stable persona/skill registry, stdlib Markdown loader, zero-token `RuleBasedSkillRouter`, LRU prefix cache, 3-layer `PromptCompiler` | [005-prompts-spec.md](005-prompts-spec.md) |

## 2. PEP 544 Horizontal Isolation & Stdlib-First Rules

- **Zero cross-subpackage imports**: No module inside `src/agentkit/<subpkg>/` may import from any sibling subpackage (neither via absolute `import agentkit.<other>` / `from agentkit.<other>` nor relative `from ..<other>`). Host applications compose subpackages via thin glue and PEP 544 `@runtime_checkable` `Protocol`s.
- **Stdlib-first core**: `pyproject.toml` has `dependencies = []`. Core code uses Python 3.11+ stdlib (`sqlite3` WAL, `dataclasses`, `enum`, `typing`, `urllib`, `zoneinfo`, `threading`, `json`, `hashlib`, `concurrent.futures`) only.
- **Strict lazy optional extras**: Only `tiktoken`, `pydantic`, and `tzdata` are permitted optional imports, and they MUST be imported lazily inside function/method bodies (never at module top-level or inside `TYPE_CHECKING` blocks).

## 3. Automated AST Governance (`tests/test_architecture_health.py`)

Every test run enforces repository invariants via Python `ast` inspection:
1. `test_zero_cross_subpackage_imports_via_ast()`: fails on any absolute or relative import crossing between `budget`, `structured`, `batch`, `media`, `evals`, `safety`, and `prompts`.
2. `test_zero_third_party_imports_in_core_via_ast()`: fails on any non-stdlib import at top-level (or `TYPE_CHECKING`) and restricts lazy imports strictly to `{"tiktoken", "pydantic", "tzdata"}`.
3. `test_module_line_ceilings()`: enforces `DEFAULT_LINE_CAP = 500` lines per `.py` file under `src/agentkit/`, with explicit exception `EXPLICIT_LINE_CAPS = {"src/agentkit/budget/ledger.py": 820}`.
4. `test_version_consistency_and_governance_docs()`: verifies `pyproject.toml` version matches `agentkit.__version__` and required governance/spec/OSS files exist and are non-empty.

## 4. Dual Consumption (`pip` & Selective Vendoring)

- **Package install**: `pip install -e ".[dev]"` (or extras `[tiktoken]`, `[pydantic]`, `[tzdata]`).
- **Selective vendoring**: `tools/vendor.py` (`AVAILABLE_MODULES = ("budget", "structured", "batch", "media", "evals", "safety", "prompts")`) copies `agentkit/__init__.py` and selected subpackages into `<dest>/agentkit/`, writing `VENDOR_MANIFEST.json` with version, sorted module list, and POSIX relative path -> SHA-256 checksums.

## 5. Mandatory Verification Gates

1. `.\.venv\Scripts\pytest --cov=agentkit --cov-fail-under=90`
2. `.\.venv\Scripts\mypy src/agentkit tools/vendor.py examples/simulate_routing.py` (`strict = true`)
3. `.\.venv\Scripts\ruff check src/agentkit tests tools examples`
4. Wheel `--no-deps` installation/import smoke test whenever Python modules or exports change.
