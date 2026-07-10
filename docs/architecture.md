# Arquitetura do ArchGuard-AI

Este documento descreve a arquitetura **atual** do projeto após o pipeline multi-agente, integração com Vault e RAG por fingerprint de embedding.

---

## Visão geral

O ArchGuard-AI é uma aplicação **Streamlit** que analisa **diagramas de arquitetura** (PNG, JPG, SVG ou XML) e produz um `StrideReport` (Pydantic) com modelagem de ameaças STRIDE, diagrama Mermaid DFD, pontuação de risco híbrida e exportação em PDF/JSON/Markdown.

**Escopo estrito:** apenas diagramas de arquitetura — nunca código-fonte de sistemas.

---

## Diagrama de camadas

```mermaid
flowchart TB
    subgraph UI["app/ui — Streamlit"]
        MAIN[main.py<br/>abas + sidebar]
        RAG_PAGE[page_rag_setup]
        ANALYZE[page_analyze]
        DASH[page_dashboard]
        REPORTS[page_reports]
        SIDEBAR[sidebar + modais LLM/embedding]
        MAIN --> RAG_PAGE & ANALYZE & DASH & REPORTS
        MAIN --> SIDEBAR
    end

    subgraph CORE["app/core — pipeline puro"]
        ENGINE[stride_engine.run_pipeline]
        FUSION[detection_fusion]
        RAG[rag_store + rag_ingest]
        MERMAID[mermaid_generator]
        RUBRIC[risk_rubric]
        AGENTS[agents/]
        SCHEMAS[schemas.py]
        ENGINE --> FUSION --> AGENTS
        ENGINE --> RAG
        ENGINE --> MERMAID
        ENGINE --> RUBRIC
        SCHEMAS -. contrato .-> ENGINE
    end

    subgraph LLM["app/llm"]
        FACTORY[factory.get_provider]
        CATALOG[model_catalog]
        PROV[providers/]
        ADAPTER[langchain_adapter]
        FACTORY --> PROV
        ADAPTER --> AGENTS
    end

    subgraph SECRETS["app/secrets"]
        RESOLVER[resolver]
        VAULT[vault_secrets]
        RESOLVER --> VAULT
    end

    subgraph EXT["Infra externa"]
        CHROMA[(ChromaDB)]
        VAULT_SVC[(HashiCorp Vault)]
        NTFY[ntfy.sh]
        CLOUD[APIs LLM cloud]
    end

    subgraph OUT["Saída"]
        EXP[exporters/]
        NTFY_CLIENT[notifications/]
    end

    ANALYZE --> ENGINE
    RAG_PAGE --> RAG
    SIDEBAR --> RESOLVER
    RESOLVER --> VAULT_SVC
    ENGINE -. LLMProvider .-> FACTORY
    FACTORY --> CLOUD
    RAG <--> CHROMA
    ANALYZE --> NTFY_CLIENT --> NTFY
    REPORTS --> EXP
    ENGINE --> StrideReport[(StrideReport)]
    StrideReport --> DASH & REPORTS
```

---

## Módulos e responsabilidades

| Caminho | Responsabilidade |
|---------|------------------|
| `app/main.py` | Entrypoint Streamlit; roteamento por abas; imports absolutos `from app.*` |
| `app/config.py` | `APP_ENV`, logging, thresholds RAG/YOLO/risco via env |
| `app/ui/` | Páginas, sidebar, modais de provider, tema — **side-effects de rede (ntfy) ficam aqui** |
| `app/core/stride_engine.py` | Orquestração do pipeline; entrada diagrama + provider → `StrideReport` |
| `app/core/detection_fusion.py` | YOLO primeiro + LLM Vision complementar; merge e `DetectionFusionMeta` |
| `app/core/agents/` | Agentes LangChain (RAG query, STRIDE, criticidade, diagrama hardened) |
| `app/core/rag_store.py` | ChromaDB: collections por fingerprint `{provider}__{model}`, multi-query |
| `app/core/rag_ingest.py` | Ingestão idempotente dos 12 artigos em `RAG/*.md` |
| `app/core/risk_rubric.py` | Rubrica determinística + blend com score do LLM (`RISK_BLEND_MODE`) |
| `app/core/schemas.py` | Contratos Pydantic — fonte única de verdade entre módulos |
| `app/core/prompts.py` | System/user prompts; guardrail de escopo; instrução pt-BR |
| `app/llm/` | `LLMProvider` (ABC), factory, catálogo de modelos — **único lugar com SDKs** |
| `app/secrets/` | Resolução Vault → manual → env (`resolve_secret_with_meta`) |
| `app/exporters/` | PDF, JSON, Markdown a partir de `StrideReport` |
| `app/notifications/` | Cliente ntfy — falhas nunca propagam ao pipeline |
| `models/archguard-v1.onnx` | YOLOv8 ONNX (6 classes) — **não retreinar** |
| `RAG/*.md` | Corpus STRIDE (12 artigos) |
| `tests/unit/` | pytest com mocks; sem chamadas de rede reais |

---

## Pipeline de análise (`run_pipeline`)

Fases instrumentadas por `PipelineTrace` (útil para debug em `docs/debug/`):

```
1. image_load      → load_diagram (PNG/JPG/SVG/XML)
2. detection_fusion → YOLO + LLM Vision complementar
3. rag             → RagQueryAgent + query_multi no ChromaDB
4. stride_llm      → StrideAnalysisAgent → JSON STRIDE
5. risk            → rubrica + CriticalityAgent → RiskAssessment
6. report          → montagem do StrideReport + Mermaid DFD
```

**Fora do pipeline principal** (opt-in na UI, não bloqueia a análise):

- `generate_improved_diagram_svg()` — SVG hardened para comparação visual
- `generate_improved_mermaid_diagram()` — Mermaid hardened (agente ou determinístico)
- `notify_report()` — chamado em `page_analyze`, não no engine

---

## Detecção visual

| Modo | Quando |
|------|--------|
| YOLO puro | Detecções com confiança ≥ threshold e cobertura suficiente |
| Complemento LLM | YOLO detectou algo, mas tipos/classes faltantes ou baixa confiança |
| LLM full | Sem imagem utilizável ou YOLO sem detecções |

Classes YOLO (cloud-agnósticas): `actor`, `gateway`, `compute`, `database`, `storage`, `message_bus`.

Env relevante: `YOLO_CONFIDENCE_THRESHOLD`, `YOLO_LOCK_THRESHOLD`.

---

## RAG (ChromaDB)

- **Uma collection por fingerprint de embedding:** `{provider}__{model}` (ex. `openai__text-embedding-3-small`).
- Ingestão pela aba **Base RAG**; análise só liberada quando a collection do embedding ativo existe.
- Consulta multi-query com quota por label (`RAG_CHUNKS_PER_TYPE`) e cap global (`RAG_MAX_CHUNKS`).
- Falha de RAG não aborta o pipeline — contexto vazio + warning.

---

## Multi-LLM e credenciais

Providers: **OpenAI**, **Anthropic**, **Bedrock**, **Ollama**, **LM Studio**.

```
Sidebar → dropdown LLM + modal "Configurar LLM"
Sidebar → dropdown embedding + modal "Configurar Embeddings"
```

Ordem de resolução de credenciais (cloud):

1. Vault (`archguard/<provider>`)
2. Token manual na sessão Streamlit
3. Variável de ambiente (ex. `OPENAI_API_KEY`)

Chaves de sessão **não são gravadas em disco**. O Vault local (docker-compose) usa token de desenvolvimento documentado em `.env.example`.

---

## Agentes LangChain

Habilitados por padrão (`AGENTS_ENABLED=true`). Com `false`, o engine usa fallbacks determinísticos.

| Agente | Função |
|--------|--------|
| `RagQueryAgent` | Normaliza queries e labels `per_type:*` antes da busca |
| `StrideAnalysisAgent` | Análise STRIDE estruturada em JSON |
| `CriticalityAgent` | Refina achados críticos e ações prioritárias |
| `HardenedDiagramAgent` | Enriquece Mermaid hardened (fallback determinístico se inválido) |

Adaptador: `app/llm/langchain_adapter.py` — converte `LLMProvider` para modelo LangChain.

---

## Infraestrutura Docker

Serviços em `docker-compose.yml`:

| Serviço | Função |
|---------|--------|
| `app` | Streamlit na porta 8501; volume `./app` em modo `--dev` |
| `chromadb` | Vector store (imagem pinada `0.6.3`, alinhada ao cliente Python) |
| `vault` + `vault-init` | Secrets Manager local para dev |

Scripts: `./scripts/docker-{build,up,down,logs}.sh` e atalhos no `Makefile`.

---

## Testes

```bash
pytest tests/ -v --cov=app --cov-report=term-missing
```

- Core, LLM, exporters e notifications: cobertura alvo ≥ 96%.
- UI validada via `streamlit run` / AppTest, não via pytest unitário extensivo.
- Mocks obrigatórios para SDKs e Vault — nenhuma chamada de rede real nos testes.

---

## Documentação relacionada

- [Decisões de fluxo](./flow-decisions.md) — porquês arquiteturais e regras de orquestração
- [workflow.md](./workflow.md) — guia histórico do MVP (referência de implementação inicial)
- [AGENTS.md](../AGENTS.md) — instruções para agentes de código (Cursor)
- [build_state.json](../build_state.json) — histórico de fases, bugfixes e gotchas
