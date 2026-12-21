# Spec 004 — `agentkit.batch`, `agentkit.media` & `agentkit.evals`

## 1. `agentkit.batch`

### Models & Protocols (`batch/models.py`, `batch/protocols.py`)
- `RunFingerprint(mode, model, prompt_hash, schema_version, extra={})`: computes deterministic SHA-256 `digest` over canonical JSON (`sort_keys=True`). Helper: `hash_text(text)`.
- `BatchItem[T](item_id, payload, cache_key=None)`: validates non-empty `item_id`.
- `TraceEvent` (`kind: Literal["llm_call", "tool_call", "repair", "error", "custom"]`), `ItemTrace` (`status: Literal["succeeded", "failed"]`), `ItemOutcome` (`status: Literal["succeeded", "failed", "resumed"]`), `BatchConfig` (`concurrency=4`, `resume=True`, `fingerprint_mismatch_policy: Literal["ignore_stale", "error"]`, `group_by_cache_key=True`, `fail_fast=False`), `BatchResult`.
- **Protocols**: `TraceRecorder`, `CheckpointStore`, `TraceStore`, `ItemProcessor[T]`.

### Checkpointing, Tracing & Execution (`batch/checkpoint.py`, `batch/recorder.py`, `batch/runner.py`)
- `SQLiteCheckpointStore`: SQLite WAL with `PRIMARY KEY (run_fingerprint, item_id)`, `RLock` + `BEGIN IMMEDIATE`. Raises `FingerprintMismatchError` when `fingerprint_mismatch_policy="error"` and stale fingerprints exist.
- `FlightRecorder`: thread-safe per-item event capture (`record_llm_call`, `record_tool_call`, `record_repair`, `record_error`, `record_event`, `finalize`).
- `FileTraceStore`: atomic per-item JSON writes (`<stem>.<uuid>.tmp` + `flush()` + `os.fsync()` + `os.replace()`) with sanitized filenames (`_safe_trace_filename`).
- `RingBufferJsonlTraceStore`: bounded JSONL trace file rotating atomically to newest `max_lines` via `tmp + fsync + os.replace`.
- `BatchRunner.run(items, *, fingerprint)`:
  - Rejects duplicate `item_id`s.
  - Loads completed items matching `fingerprint.digest` when `resume=True`.
  - Orders pending items by first-seen `cache_key` (`group_by_cache_key=True`) to maximize provider Implicit Context Caching while preserving **1 isolated processor call per item**.
  - Executes via `ThreadPoolExecutor`, supports `fail_fast`, and always returns `BatchResult.outcomes` in **exact original input order**.

---

## 2. `agentkit.media`

### Models, Discovery & Protocols (`media/models.py`, `media/protocols.py`, `media/indexer.py`)
- `DEFAULT_MEDIA_EXTENSIONS`: images (`.jpg`, `.jpeg`, `.png`, `.webp`, `.gif`), video (`.mp4`, `.mov`, `.webm`), audio (`.mp3`, `.wav`, `.m4a`), document (`.pdf`).
- `MediaAsset`, `MediaCacheEntry` (keyed by `(rel_path, sha256, analyzer_fingerprint)`), `MediaIndexConfig`, `MediaIndexResult`.
- `compute_file_sha256(path, *, chunk_bytes=65_536)`: bounded streaming SHA-256.
- `discover_media_assets(media_dir, *, extensions=..., hash_chunk_bytes=65_536) -> list[MediaAsset]` (POSIX `rel_path`, sorted).
- **Protocols**: `MediaAnalyzer`, `MediaCacheStore`.

### Cache Backends, Pre-Indexer & Retention (`media/cache.py`, `media/indexer.py`, `media/retention.py`)
- `SQLiteMediaCacheStore`: SQLite WAL (`PRIMARY KEY (rel_path, sha256, analyzer_fingerprint)`), `RLock` + `BEGIN IMMEDIATE`, `O(1)` upsert, `prune_missing(valid_rel_paths)`.
- `AtomicJsonMediaCacheStore`: single-file JSON persisted via `<stem>.<uuid>.tmp` + `flush()` + `os.fsync()` + `os.replace()`.
- `MediaPreIndexer`: hits cache on `(rel_path, sha256, analyzer_fingerprint)` unless `config.force=True`; changing file bytes or `analyzer_fingerprint` invalidates automatically; isolates per-asset failures into `failed_paths`.
- `prune_directory_lru(directory, *, max_files, suffixes=(), protected_names=()) -> int`: pure-stdlib LRU deletion by `(mtime, name)` skipping protected filenames or stems.

---

## 3. `agentkit.evals`

### Models & Protocols (`evals/models.py`, `evals/protocols.py`)
- `Verdict = Literal["PASS", "WARN", "FAIL"]`; `JudgeFailPolicy = Literal["downgrade_to_warn", "fail"]`.
- `EvalCase`, `CheckResult`, `JudgeResult`, `CaseEvaluation`, `EvalSummary`, `ModelUsageStats`, `UsageReport`.
- **Protocols**: `DeterministicCheck` (`name: str`, `check(case) -> CheckResult`), `RubricJudge` (`judge(case, checks) -> JudgeResult`).

### Evaluation, Event-Sourced Reporting & Renderers (`evals/evaluator.py`, `evals/usage_report.py`, `evals/reports.py`)
- `DualLayerEvaluator`:
  - Fails immediately if `case.output_data is None`.
  - Runs Layer 1 `DeterministicCheck`s (0 tokens). Short-circuits Layer 2 `RubricJudge` when Layer 1 is `FAIL` unless `run_judge_on_layer1_fail=True`.
  - Degrades exceptions raised by `RubricJudge` to `WARN` (`L2=ERROR`) instead of crashing evaluation runs.
- `UsageReportBuilder`:
  - `from_traces(traces, *, exclude_mock_models=False)` & `from_trace_dir(traces_dir, *, exclude_mock_models=False)`: aggregates `llm_call` and `repair` events; when `exclude_mock_models=True`, filters `"mock"`, `"fake"`, `"stub"`, `"dummy"` and `"mock_*"`, `"fake_*"`, `"stub_*"`, `"dummy_*"`, `"test_*"`.
  - `from_ledger_db(db_path)`: opens SQLite via read-only URI (`?mode=ro`).
  - Computes sliding 60-second `peak_rpm_60s` and `peak_tpm_60s`, plus `projected_rpd_24h` (`total_calls * 86_400 / span_sec` when `len >= 2` and `span_sec >= 60s`).
- `render_evaluation_markdown(summary, ...)` and `render_usage_report_markdown(report, ...)`: GitHub-flavored Markdown reports.
