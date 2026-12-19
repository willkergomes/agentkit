# Market Positioning & Hybrid API Strategy

## 1. Purpose & Positioning

`agentkit` is an **embedded, zero-framework, stdlib-first Python 3.11+ defensive infrastructure and FinOps toolkit** for LLM applications. It is **not** an agent orchestration framework (such as LangChain, CrewAI, or Google ADK), and it does not require running external proxy servers or mandatory third-party dependencies. It runs in-process (installable via Git/`pip` or selectively vendored via `tools/vendor.py`) to protect budgets, enforce multi-tenant quotas, sanitize inputs, and guarantee structured outputs.

## 2. Market Comparison Matrix

| Pillar | `agentkit` Module | Established Ecosystem Tools | `agentkit` Sweet Spot |
| --- | --- | --- | --- |
| **Gateway, Quotas & Routing** | `budget` | LiteLLM, Bifrost, Cloudflare AI Gateway (Free BYOK), OpenRouter, Portkey | Zero-infra in-process execution; per-actor `ActorQuotaGuard` + `quota_group_id` + pre-flight EWMA calibration |
| **Structured Output & Dialogue** | `structured` | Instructor, PydanticAI, Outlines | 0-token `Normalize -> Verify -> Stateless LOW Repair`, `PipeTableSerializer`, `protected_keys` merge, `IntentRouter` |
| **Safety & PII** | `safety` | Microsoft Presidio, DataFog, Guardrails AI, Lakera Guard, OpenAI Moderation | 0-token deterministic `InputGuard` + Brazil-ready checksum redactors (CPF/CNPJ/Luhn) + XML fence escaping |
| **Batch, Media & Evals** | `batch`, `media`, `evals` | Langfuse, Promptfoo, Braintrust, Helicone | ACID SQLite WAL checkpoints (`run_fingerprint`), SHA-256 media cache, event-sourced `UsageReportBuilder` |

## 3. Maintenance Cost & Scope Discipline

- **Near-zero maintenance**: zero mandatory third-party runtime dependencies (enforced by AST tests in `tests/test_architecture_health.py`).
- **2-Adapter Cap**: core REST support is intentionally capped at **2 stdlib adapters**: `GeminiRESTProvider` and `OpenAICompatibleRESTProvider` (which covers OpenAI, Groq, OpenRouter, Ollama, `llama-server`, vLLM, and Cloudflare AI Gateway via `base_url`).
- **Rule of Three**: evolve strictly from real consumer needs (e.g., `wenna-web`), never chasing 50+ proprietary SDKs or SaaS-scale ML guardrails inside the stdlib core.

## 4. 3-Stage Hybrid API Evolution Map

Because `agentkit` decouples capabilities via PEP 544 `Protocol`s (`LLMProvider`, `TextRedactor`, `InjectionDetector`, `QuotaLedger`), applications can compose external APIs without rewriting core logic:

1. **Stage 1 (MVP / Free-Tier R\$ 0)**: Embedded `agentkit v0.4.0` + optional **Cloudflare AI Gateway (Free BYOK)** or **OpenRouter (`:free`)** via `base_url` swap (zero code change, free edge exact-match cache and fallback).
2. **Stage 2 (Traction / Paid Tiers)**: Add **Langfuse** (observability), **Promptfoo** (CI prompt evals), and optional **OpenAI Moderation** / **Lakera Guard** behind the `InjectionDetector` Protocol.
3. **Stage 3 (Enterprise / High-Scale)**: Dedicated gateway (**Portkey** / **LiteLLM** / **Bifrost**) + **Microsoft Presidio** behind `TextRedactor` Protocol, while keeping `agentkit.structured` for deterministic domain/merge/repair guarantees.

## 5. Open-Source & Naming Strategy

The generic name `AgentKit` has heavy ecosystem collision (OpenAI AgentKit, Coinbase `coinbase-agentkit`, Inngest `@inngest/agent-kit`, BCG X, `agentkit-llm`, Volcengine). Any future public PyPI release or broad open-source distribution under MIT will use the scoped brand **`wenna-agentkit`** (portfolio + build-in-public, without commercial SLA).
