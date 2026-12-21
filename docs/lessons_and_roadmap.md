> **Historical Archive (Cold)**: Live wave status has moved to [SYNC_CONTEXT.md](SYNC_CONTEXT.md), locked ADRs to [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md), and authoritative module contracts to [../specs/000-architecture-and-modules.md](../specs/000-architecture-and-modules.md). This file preserves the original empirical lessons and comparative reference map.

# AgentKit — Lições Aprendidas, Trade-offs e Referências de Extração

Este documento preserva o contexto arquitetural de dois projetos anteriores (`cow-vision-agent` e o agente híbrido do desafio HackerRank Orchestrate) para guiar as Ondas 1–3 do `agentkit` sem repetir erros operacionais.

## 1. Princípios Arquiteturais Travados
- **Core stdlib-first (Python 3.11+):** zero dependência obrigatória de terceiros no núcleo (`stdlib` + `sqlite3` WAL). `tiktoken`, `pydantic`, `httpx` e SDKs entram apenas como `extras` opcionais no `pyproject.toml`.
- **Desacoplamento por `Protocol` (PEP 544):** cada subpacote (`budget`, `structured`, `batch`, `media`, `evals`) funciona isoladamente; zero lógica de domínio dentro da biblioteca.
- **Consumo duplo:** instalável via `uv`/`pip` (tag SemVer) para projetos contínuos **e** exportável via `tools/vendor.py` para entregas autocontidas (`code.zip`).
- **Rule of Three:** extrair apenas padrões já comprovados em 2+ projetos; não abstrair camadas de domínio específico (ex.: SQLite bi-temporal `as_of`).

## 2. Sete Lições Empíricas (Incidentes Reais que o `agentkit` Deve Prevenir)
1. **Prefetch Determinístico + Output Enxuto (`structured` / `batch`):**
   - *Incidente:* O LLM ecoou dados determinísticos (~1.800 tokens de output + ~2.541 thinking/caso, 4×–8× mais caro que input).
   - *Regra:* Python executa/registra ferramentas obrigatórias, envia tabelas compactas `|` (ADR-018) e o LLM retorna apenas o delta qualitativo; Python faz o merge.
2. **Ordem `Extract -> Normalize (0 tokens) -> Verify (0 tokens) -> Stateless Targeted Repair` (`structured`):**
   - *Incidente:* 73/198 casos (37%) foram reparados em modelo caro (`HIGH`, reenviando histórico inteiro) só por formato (`str` vs `list[str]`, `status=None`), queimando ~48% do orçamento.
   - *Regra:* Normalizar antes de verificar; se precisar reparar, usar o mesmo modelo barato em `LOW`, *stateless* (apenas JSON + lista de erros, sem histórico).
3. **Telemetria *Event-Sourced* nos Traces (`budget` / `batch` / `evals`):**
   - *Incidente:* `UsageTracker` em memória zerou em `Ctrl+C` e `--resume`; chamada `agent_final_json` ficou fora de `model_turns`.
   - *Regra:* Toda chamada LLM (inclusive reparo/finalização) entra no trace do item; `usage_report.md` é sempre reconstruído agregando os traces + ledger SQLite WAL.
4. **Classificação de Erro + Circuit Breaker + Segurança (`budget`):**
   - *Incidente:* HTTP 429 de `monthly spending cap` (compartilhado pelo projeto inteiro) disparou retries em paralelo (4 workers × 4 tentativas), desperdiçando tokens; API key ia na query string; import morto de `google-genai`.
   - *Regra:* Separar `TRANSIENT_RATE_LIMIT` (RPM/TPM → backoff/WAIT) de `FATAL_QUOTA_DAILY` / `FATAL_SPEND_CAP` (→ Circuit Breaker imediato + FALLBACK/DENY). Sempre enviar chave via header (`x-goog-api-key`).
5. **Previsão Pré-Chamada + Calibração Estimado × Efetivo (`budget`):**
   - *Fato técnico:* Input é previsível (95%+); `output` e `thinking_tokens` são estocásticos.
   - *Regra:* Estimar com `p90` histórico por `(provider, model, task_type, thinking_level)` + `safety_margin` (0.85) e calibrar continuamente com `actual / estimated` (EWMA). Reconciliar com headers `x-ratelimit-*` para mitigar drift em contas compartilhadas.
6. **Checkpoint com `run_fingerprint` + Implicit Context Caching (`batch`):**
   - *Incidente:* Avaliação `37/37 PASS` na amostra avaliou silenciosamente o checkpoint determinístico anterior (`resumed=37`).
   - *Regra:* Todo checkpoint valida `run_fingerprint` (`mode + model + prompt_hash + schema_version`). Ordenar fila por `cache_key` (ex.: `campaign_id`) com prefixo estático idêntico para Implicit Caching, mantendo **1 chamada isolada por item** (nunca empilhar casos com cutoffs diferentes no mesmo prompt; para desconto de 50%, usar **Batch API JSONL**).
7. **Cache Multimodal com Hash e Escrita Atômica (`media`):**
   - *Incidente:* `media_index.json` chaveava apenas por caminho relativo e reescrevia o arquivo inteiro a cada item (`O(N²)`).
   - *Regra:* Chavear por `path + sha256` (invalida se arquivo mudar) e persistir com escrita atômica (`tmp + os.replace`) ou SQLite WAL.

## 3. Mapa de Referência Comparativa (Projeto Anterior — Somente Leitura)
Base de referência: `C:\Users\Will\antigravity\hackerrank-orchestrate-december26-2026-12-12-a967b\`

| Onda | Módulo `agentkit` | Arquivos de referência no projeto anterior (para comparar o que melhorar) |
| --- | --- | --- |
| Onda 1 | `agentkit.budget` | `code/agent/llm_client.py`, `code/agent/config.py`, `docs/architecture_review.md` |
| Onda 2A | `agentkit.structured` | `code/agent/schemas.py`, `code/agent/verifier.py`, loop de reparo em `code/agent/runner.py` |
| Onda 2B | `agentkit.batch` | `run_batch` e tracing em `code/agent/runner.py` |
| Onda 2C | `agentkit.media` | `code/agent/media_indexer.py`, `code/agent/prompts.py` (prompts de mídia) |
| Onda 3 | `agentkit.evals` | `code/evaluation/auditor.py`, `code/evaluation/main.py` |

## 4. Status das Ondas

- [x] **Onda 1 — `agentkit.budget`** (modelos, protocolos, estimador, ledger SQLite WAL + calibração EWMA/p50/p90, circuit breaker, router, adaptador Gemini REST stdlib, 34 testes offline `pytest`, `mypy --strict` e `ruff` limpos)
- [x] **Onda 2A — `agentkit.structured`** (`extract_json`, `PipeTableSerializer`, normalizadores imutáveis zero-token, `DefaultPayloadMerger` com `protected_keys`, `StructuredPipeline` com reparo *stateless*, `PydanticVerifier` opcional, 22 testes offline `pytest`, `mypy --strict` e `ruff` limpos)
- [x] **Onda 2B — `agentkit.batch`** (`RunFingerprint`, `BatchRunner` com agrupamento por `cache_key` e ordem preservada, `SQLiteCheckpointStore` WAL ACID, `FlightRecorder`, `FileTraceStore` atômico `tmp + os.replace`, 11 testes offline `pytest`, `mypy --strict` e `ruff` limpos)
- [x] **Onda 2C — `agentkit.media`** (`compute_file_sha256` em streaming, `discover_media_assets`, `MediaPreIndexer`, `SQLiteMediaCacheStore` WAL e `AtomicJsonMediaCacheStore` atômico `tmp + os.replace`, 7 testes offline `pytest`, `mypy --strict` e `ruff` limpos)
- [x] **Onda 3 — `agentkit.evals`** (`DualLayerEvaluator` L1 determinístico + L2 judge degradável, `UsageReportBuilder` *event-sourced* via traces e SQLite read-only, renderizadores Markdown, 9 testes offline `pytest`, `mypy --strict` e `ruff` limpos)
- [x] **Fase 4 — Closeout `v0.1.0`** (`tools/vendor.py` para vendoring seletivo com `VENDOR_MANIFEST.json`, `examples/simulate_routing.py` zero-token compondo `budget`/`structured`/`batch`/`evals`, `README.md` sincronizado, 4 testes offline `pytest`, `mypy --strict` e `ruff` limpos)
- [x] **Wave 4B — `v0.2.0` Live-Agent Capabilities** (roteamento por modalidade, pacer global com rollback em 404, `TimeoutExecutor`, `RingBufferJsonlTraceStore`, métricas de pico 60s + filtro de mock em `evals`, `prune_directory_lru` em `media`)
- [x] **Wave 5 — `v0.3.0` Adapters, Safety & CI Parity** (`strip_thinking_blocks` em `structured`, `OpenAICompatibleRESTProvider` stdlib cloud/local em `budget`, GitHub Actions CI com `pytest-cov>=85%` e wheel check, `.gitattributes`, `.editorconfig`, Hot/Warm docs tiering)
- [x] **Wave 6 — `v0.4.0` Multi-Tenant Quotas, Safety & Dialogue** (`ActorQuotaGuard`/`GuardedBudgetRouter`, `quota_group_id`, inline base64 multimodal REST, `agentkit.safety` com `InputGuard` + redatores validados, `ConversationalDraftEngine` com `IntentRouter` zero-token, CI `--cov-fail-under=90`)
