# Roadmap (Future Backlog `v0.5.0+`)

> **Live Status & ADRs**: Live wave completion status lives in [SYNC_CONTEXT.md](SYNC_CONTEXT.md). Locked architecture decision records (`ADR-001`–`ADR-007`) live in [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md).

This document tracks forward-looking candidate evolutions and trade-offs for `v0.5.0+`.

## Candidate Evolutions — `agentkit.safety` (`v0.5.0+`)

| # | Evolution | Benefit | Trade-Off / Cost | Target |
| --- | --- | --- | --- | --- |
| 1 | **`OutputGuard`** | Post-LLM PII, secret, and policy check before returning responses to end users | Small extra latency per reply | v0.5.0 |
| 2 | **Unicode / homoglyph NFKC normalization** | Neutralizes zero-width chars and look-alike spoofing before regex detectors | Must preserve legitimate multilingual characters | v0.5.0 |
| 3 | **Canary Token leakage detection** | Detects system-prompt extraction immediately via unique sentinel tokens | Requires caller to inject sentinel per session | v0.5.0 |
| 4 | **Indirect Prompt Injection sanitizer** | Isolates untrusted retrieved documents/tool outputs from privileged instructions | Slight prompt token overhead for XML delimiters | v0.5.x |
| 5 | **Reversible PII pseudonymization** | Replaces PII with session tokens (`[EMAIL_1]`) for safe round-trip workflows | Requires encrypted/ephemeral mapping store | v0.5.x |
| 6 | **Tool-Call / Agency Policy Gate** | Enforces allow-lists and argument bounds before LLM tool execution | Caller must declare tool capability schema | v0.6.0 |
| 7 | **Optional ML classifier adapters** | Higher recall on obfuscated/adversarial injections via opt-in extra | Third-party/API dependency (strictly optional) | v0.6.0+ |

## Candidate Evolutions — `agentkit.budget` & Core (`v0.5.0+`)

| # | Tweak | Benefit | Trade-Off / Cost | Target |
| --- | --- | --- | --- | --- |
| 1 | **Dynamic `safety_margin`** | Tightens margin automatically as `calibration_samples` grows (e.g., `0.75` cold-start -> `0.92` calibrated) | Must guard against sudden prompt distribution shifts | v0.5.0 |
| 2 | **Reservation heartbeat / renew** | Prevents long streaming or multi-turn tool calls from expiring reservations mid-flight | Adds a tiny write call on long executions | v0.5.x |
| 3 | **Equal-priority load balancing** (round-robin / weighted / EWMA latency) | Smooths load across multiple free-tier keys instead of hammering account #1 until saturation | Less deterministic decision traces unless seeded/persisted | v0.5.x |
| 4 | **Cost-aware model downgrade ladder** | Explicit fallback mapping (e.g. `reasoning-model -> fast-model`) alongside `thinking_level` downgrade | Callers must declare task quality tolerance (`allow_model_downgrade`) | v0.5.x |
| 5 | **Token calibration drift alerts** | Flags when `input_ratio_ewma` shifts beyond threshold (e.g. after tokenizer/model update) | Minor callback/hook API surface on `BudgetRouter` | v0.5.x |
| 6 | **Distributed `QuotaLedger` backend** (Postgres / Redis) | Multi-pod / multi-host admission control sharing global quotas | External runtime dependency (strictly an optional extra) | v0.6.0+ |
| 7 | **Async provider/router wrapper** (`httpx` extra) | High-concurrency non-blocking I/O | Dual sync/async surface area to keep in parity | v0.6.0+ |

## Candidate Evolutions — `agentkit.prompts` (`v0.6.x+`)

| # | Evolution | Benefit | Trade-Off / Cost | Target |
| --- | --- | --- | --- | --- |
| 1 | **Optional semantic/embedding `SkillRouter`** | Higher recall on paraphrased user intents beyond rule/tag/keyword matching | Requires optional embedding client/extra behind `SkillRouter` protocol | v0.6.x+ |
| 2 | **Skill-usage telemetry hooks** | Feeds selection hit/miss & token-savings metrics into `agentkit.evals` via host glue | Caller wires event sink to preserve horizontal isolation | v0.6.x+ |
| 3 | **Hierarchical persona inheritance** | Composes shared org preamble/contracts with role-specific overrides cleanly | Must keep cache-key canonicalization transparent | v0.6.x+ |
| 4 | **Persistent disk/SQLite `PromptPrefixCache`** | Shares compiled Layer 1 prefixes across short-lived CLI invocations | Minor disk I/O overhead vs. in-process `OrderedDict` LRU | v0.6.x+ |
