# Spec 002 — `agentkit.structured`

Zero-token JSON extraction, compact pipe-table serialization, immutable normalizers, protected-key merging, stateless repair pipelines, and bounded multi-turn draft dialogue.

## 1. JSON & Reasoning Extraction (`extractor.py`)

- `strip_thinking_blocks(text: str) -> str`: strips closed `<think>...</think>` blocks and any trailing unclosed `<think>` reasoning block (case-insensitive).
- `strip_thinking_and_fences(text: str, *, languages: Sequence[str] | None = None) -> str` (`v0.5.0`): calls `strip_thinking_blocks(text).strip()`, extracts the inner body of a matching fenced markdown block (any `[A-Za-z0-9_+-]*` language tag when `languages=None`, or case-insensitive `languages` / unlabeled fence when provided), and falls back to stripping outer opening/closing ```` ``` ```` lines.
- `strip_thinking_and_outer_fences(text: str) -> str` (`v0.5.0`): calls `strip_thinking_blocks(text).strip()` and strips ONLY outer markdown fences (`len(lines) >= 2`, opening ` ```... `, closing ` ``` `), preserving inner fenced code blocks for Markdown documentation outputs.
- `extract_json(raw_text: str, *, expect_object: bool = True, strip_thinking: bool = True) -> Any`:
  - Strips UTF-8 BOM (`\ufeff`), optional `<think>` blocks (`strip_thinking=True` by default), and markdown code fences.
  - Fast path via `json.loads()`, fallback scan via `json.JSONDecoder.raw_decode()` handling surrounding prose and nested braces inside JSON string values.
  - Raises `ExtractionError(reason, raw_excerpt)` on empty, non-`str`, missing JSON, or non-object payload when `expect_object=True`.

## 2. Compact Prompt Serialization (`pipe_table.py`)

- `PipeTableSerializer.serialize(rows, *, columns=None, title=None, max_rows=None, omit_empty_columns=False, null_repr="") -> str`:
  - Emits compact single-line `|`-delimited tables (`ADR-018`) to minimize prompt tokens.
  - Normalizes floats (up to 4 decimals, stripping trailing zeros), flattens embedded newlines to spaces, escapes literal `|` as `\|`, serializes nested `dict`/`list` compactly, and appends truncation footer when `max_rows` is exceeded.

## 3. Zero-Token Immutable Normalizers (`normalizers.py`)

All normalizers return deep-copied dicts and never mutate caller input:
- `strip_strings(payload, *, recursive=True)`
- `coerce_list_fields(payload, fields)` (supports dot/wildcard paths such as `"items.*.arms"`; wraps scalars, turns `None` into `[]`)
- `coerce_numeric_fields(payload, fields, *, as_int=())` (converts numeric strings to `float`/`int`; leaves `bool` and unparseable strings untouched for `Verifier`)
- `apply_defaults(payload, defaults, *, replace_none=True)`
- `drop_unknown_keys(payload, allowed_keys)`
- Composers: `FunctionNormalizer`, `CompositeNormalizer`, `chain_normalizers(*steps)`.

## 4. Protocols & Pipeline (`protocols.py`, `models.py`, `pipeline.py`)

- **Protocols**:
  - `Normalizer`: `normalize(payload: dict[str, Any]) -> dict[str, Any]`
  - `PayloadMerger`: `merge(base, delta, *, protected_keys=frozenset()) -> dict[str, Any]`
  - `Verifier`: `verify(payload: Mapping[str, Any]) -> VerificationResult`
  - `RepairClient`: `repair(prompt: str, *, thinking_level: str = "LOW") -> RepairResponse`
  - `IntentRouter`: `route(user_message: str, current_draft: Mapping[str, Any]) -> LocalIntentResult | None`
  - `DraftModelClient`: `complete(prompt: str, *, thinking_level: str = "LOW") -> RepairResponse`
- `DefaultPayloadMerger(deep: bool = False)`: merges `base` + `delta` and restores every key in `protected_keys` present in `base` so deterministic authoritative fields cannot be overwritten by LLM output.
- `StructuredPipeline`: executes **`Extract -> Normalize -> Merge -> Verify`**. Only when extraction or verification fails and `repair_client` is provided (`RepairConfig.max_attempts > 0`), runs a **stateless** targeted repair loop sending only bullet validation errors + serialized payload (or bounded raw excerpt on `"extract"` failure) at `thinking_level="LOW"` with zero conversation history, re-running the full deterministic chain each attempt. Returns `PipelineResult` (`payload`, `verification`, `repair_attempts`, `normalized`, `merged`, `extraction_error`, `succeeded`).

## 5. Optional Pydantic v2 Adapter (`pydantic_adapter.py`)

- `PydanticVerifier(model_cls)`: lazily imports `pydantic` inside `verify()` via `_load_validation_error()`. Raises `ImportError("Install optional extra: pip install 'agentkit[pydantic]'")` when absent, and maps `ValidationError` locations/messages into `VerificationResult(passed=False, errors=...)`.

## 6. Bounded Multi-Turn Dialogue (`dialogue.py`)

- `ConversationalDraftEngine(pipeline=..., model_client=..., intent_router=None, config=None)`:
  - Models: `ChatMessage`, `LocalIntentResult`, `DialogueConfig` (`max_turns=6`, `history_window=4`, `max_message_chars=500`, `thinking_level="LOW"`, `required_fields`, `protected_keys`), `DialogueState` (`turn_count`, `current_draft`, `recent_messages`, `status: DialogueStatus`), `DialogueTurnResult`.
  - `DialogueStatus`: `"collecting" | "draft_ready" | "max_turns_reached" | "handled_locally"`.
  - **Execution order in `step(state, user_message)`**:
    1. Hard turn cap (`state.turn_count >= cfg.max_turns`): returns `status="max_turns_reached"`, `used_llm=False`.
    2. 0-token `IntentRouter` bypass: if `LocalIntentResult.handled` is `True`, applies `draft_patch` via `DefaultPayloadMerger` respecting `protected_keys`, appends bounded history, increments `turn_count`, returns `status="handled_locally"`, `used_llm=False`.
    3. Compressed LLM turn: sends compact `current_draft`, missing required fields, bounded `history_window` (`max_message_chars`), and `user_message` to `DraftModelClient`, passes output through `StructuredPipeline.run(..., base_payload=state.current_draft, protected_keys=cfg.protected_keys)`, aggregates repair tokens, and sets `status="draft_ready"` when `pipe_res.succeeded` and no required fields remain missing.
  - **Filled-field semantics (`_is_field_present`)**: `0` and `False` count as present/filled; `None`, whitespace-only `str`, and empty collections (`[]`, `{}`, `()`, `set()`) count as missing.
