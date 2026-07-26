# 🛡️ ArchGuard-AI

**Threat Modeling STRIDE via IA — Detecção de Diagramas + Multi-Agente + Multi-LLM + RAG + Auditoria + Alertas**

> FIAP Software Security Hackathon | v2.1.0

ArchGuard-AI é uma aplicação Streamlit que interpreta **diagramas de arquitetura de software**
(PNG/JPG/SVG/XML) e gera automaticamente uma **modelagem de ameaças STRIDE** completa: componentes
detectados via YOLO + LLM Vision, fronteiras de confiança, ameaças por categoria com referências CVE/CWE,
contramedidas (≥3 por vulnerabilidade), plano de ação priorizado, diagramas Mermaid DFD + SVG hardened,
e relatórios exportáveis (PDF/JSON/Markdown), com auditoria persistida e alertas opcionais via [ntfy.sh](https://ntfy.sh).

> ⚠️ **Escopo estrito:** esta ferramenta analisa exclusivamente **diagramas de arquitetura** (imagens ou
> XML de ferramentas como draw.io/diagrams.net). Ela **nunca** analisa ou gera código-fonte de sistemas.

**Documentação detalhada:** [Arquitetura](docs/architecture.md) · [Decisões de fluxo](docs/flow-decisions.md)

---

## ✨ Funcionalidades

### Detecção Visual Híbrida (YOLO + LLM Vision)

- Modelo YOLOv8 ONNX em **6 classes cloud-agnósticas**: `actor`, `gateway`, `compute`, `database`, `storage`, `message_bus`
- **3 modos de detecção** (automáticos):
  - **YOLO Pure** — confiança média ≥ threshold → usa apenas YOLO
  - **LLM Full** — YOLO não detectou nada → LLM Vision com a imagem completa
  - **Hybrid** — YOLO parcial/baixa confiança → fusão YOLO + LLM (detecções YOLO acima do `YOLO_LOCK_THRESHOLD` são preservadas)
- **YOLO Lock Threshold** — impede que o LLM sobrescreva detecções YOLO de alta confiança
- **DetectionFusionMeta** — metadados de rastreamento (yolo_count, vision_count, combined_count, confidence)
- Suporte a imagens (PNG/JPG/JPEG/BMP/WEBP), SVG (via libcairo) e XML draw.io (extração de rótulos textuais)

### Pipeline Multi-Agente (LangChain)

4 agentes estruturados com Pydantic schemas + fallbacks determinísticos (`AGENTS_ENABLED=false`):

| Agente | Função |
|--------|--------|
| **RagQueryAgent** | Planeja 3-8 queries STRIDE para RAG (global + per_type + trust_boundary) |
| **StrideAnalysisAgent** | Análise STRIDE principal → JSON com vulnerabilidades, boundaries, data flows, risk score |
| **CriticalityAgent** | Ajuste qualitativo de risco (-1.5 a +1.5) com confidence e warnings |
| **HardenedDiagramAgent** | Gera Mermaid endurecido com nós de mitigação |

- **LangChain Adapter** — bridge `LLMProvider` → `ArchGuardChatModel` / `ArchGuardEmbeddings` (funciona com qualquer provider)
- Tolerância a falhas: 2-pass JSON extraction (strict → `raw_decode`), padding de countermeasures, coerção de severidades inválidas

### Multi-LLM (5 Provedores)

Interface única `LLMProvider` com `chat()`, `vision()` e `embed()`:

| Provider | Modelos Default | Observações |
|----------|-----------------|-------------|
| **OpenAI** | gpt-4o-mini (chat), gpt-4o (vision), text-embedding-3-small | Mais testado; API completa |
| **Anthropic** | claude-sonnet-5 (chat/vision), sentence-transformers (embedding) | Seletor Haiku/Sonnet/Opus na sidebar; fallback de `temperature` para modelos novos |
| **AWS Bedrock** | Claude Sonnet, Titan Embed | Converse API; região configurável |
| **Ollama** | llama3.1 (chat), llava (vision), nomic-embed-text (embedding) | Host local; visão requer modelo multimodal |
| **LM Studio** | Modelo local em execução | OpenAI-compatible em `:1234` |

- **Retry automático** — tenacity 3× com backoff exponencial (timeout total ~41s)
- **Credenciais em 3 camadas:** Vault (`archguard/<provider>`) → campo manual na sessão → `.env`

### RAG (ChromaDB) — Retrieval-Augmented Generation

- **12 artigos STRIDE** acadêmicos em `RAG/*.md` (arXiv + CISA + metodologias)
- **Collections por fingerprint** — `{provider}__{model}` (ex.: `openai__text-embedding-3-small`); evita contaminação cruzada entre embeddings
- **Ingestão idempotente** — split por H2/H3, metadata enriquecida (`primary_domain`, `stride_categories`, `component_types`); 12 docs → ~109 chunks
- **Multi-query com quotas** — `RAG_CHUNKS_PER_TYPE` por label (global, per_type:*, trust_boundary) + cap `RAG_MAX_CHUNKS`
- **Filtro de relevância** — `RAG_MIN_RELEVANCE` (default 0.35) descarta chunks pouco relevantes
- **Aba Base RAG** — embedding provider selector, modal de configuração, status da collection, botão de ingestão

### Rubrica de Risco Híbrida

**6 modos de scoring** (env `RISK_BLEND_MODE`):

| Modo | Comportamento |
|------|---------------|
| `hybrid` (default) | Combina rubrica determinística + score LLM + CriticalityAgent |
| `rubric_only` | Apenas sub-scores determinísticos |
| `llm_only` / `llm_stride` | Prioriza score declarado pelo LLM |
| `agent_only` | Prioriza ajuste do CriticalityAgent |
| `deterministic` | Rubrica legada (retrocompatibilidade) |

**Sub-scores determinísticos:**
- `detection_quality` — confiança YOLO × contagem de componentes
- `rag_quality` — relevância e cobertura do contexto RAG
- `vuln_severity` — peso das severidades STRIDE encontradas
- `stride_coverage` — cobertura categorias × componentes
- `exposure` — presença de componentes internet-facing

**Saída:** `RiskAssessment` (0-10 overall_risk_score, risk_band, sub_scores, confidence_level, rubric_explanation)

### Diagrama Aprimorado (Opt-in)

- **SVG Hardened** — LLM gera SVG minificado com componentes, boundaries e mitigações visuais; comparação lado-a-lado com o diagrama original
- **Mermaid Hardened** — `HardenedDiagramAgent` gera DFD com nós de mitigação; fallback determinístico se agentes desabilitados
- **Mermaid DFD** — gerado automaticamente com shapes por tipo (actor=stadium, gateway=hexagon, compute=rect, database=cylinder, message_bus=parallelogram)

### Dashboard Interativo

- **Gauge de risco** — circular 0-10 com bandas coloridas (Critical/High/Medium/Low)
- **Distribuição STRIDE** — bar chart das 6 categorias
- **Severidade** — pie chart com 5 níveis (Critical/High/Medium/Low/Informational)
- **Heatmap componente × categoria** — matriz de densidade de vulnerabilidades
- Visualizações Plotly interativas (hover, zoom), tema dark cybersecurity

### Auditoria de Execuções

- **PostgreSQL** — tabela `executions` com JSONB (StrideReport completo), metadados (provider, embedding, risk score, timestamps)
- **MinIO (S3)** — 3 artefatos por análise:
  - `diagrama_oficial` — arquivo original uploadado
  - `diagrama_flow_data` — Mermaid DFD do pipeline
  - `diagrama_aprimorado` — Mermaid hardened (quando opt-in)
- **Aba Execuções:**
  - Filtros por LLM provider, risk band, filename (substring), component count
  - Expanders com preview de diagramas Mermaid (renderizados inline)
  - Export individual: PDF / JSON / Markdown
  - Export em lote: ZIP (PDFs) / PDF combinado / CSV
  - **Restaurar sessão** — carrega report + diagrama para Dashboard ou re-análise
- **Degradação graciosa** — sem `DATABASE_URL` a análise STRIDE continua normalmente; aba Execuções exibe aviso

### Relatórios Exportáveis

| Formato | Conteúdo |
|---------|----------|
| **PDF** | Capa colorida por risk band, tabela de componentes, vulnerabilidades por severidade (resumo + detalhamento com CVE/CWE), plano de ação, diagrama original embarcado |
| **JSON** | `StrideReport` Pydantic completo (20+ campos), round-trip deserializável |
| **Markdown** | Template Jinja2 com resumo executivo, tabelas, code blocks, ordenação por severidade |

- **PDF combinado** — concatena múltiplos reports (export em lote)
- **Localização pt-BR** — todos os relatórios, labels e outputs do LLM em português

### Alertas ntfy.sh (3 Modos)

| Modo | Comportamento |
|------|---------------|
| **Sempre** | Resumo da análise (risk score, contagens) + alerta para Critical/High |
| **Notificar tudo** | Resumo + lista de TODAS as vulnerabilidades (qualquer severidade) |
| **Apenas Critical/High** | Resumo + alerta somente para achados graves |

- Prioridade ntfy escala com severidade (urgent=Critical, high=High, default=outros)
- **Resiliente** — falha de rede/HTTP nunca propaga para o pipeline; logs warning e continua
- Instância self-hosted via `NTFY_BASE_URL`

### API REST (FastAPI)

- **Auto-start** — daemon thread iniciado no boot do Streamlit (port `API_PORT`, default 8502)
- **Swagger UI:** `http://localhost:8502/docs`
- **Endpoint:** `POST /api/v1/analyze` (`multipart/form-data`)
  - `file` (obrigatório) — imagem/SVG/XML do diagrama
  - Opcionais: `provider`, `api_key`, `base_url`, `chat_model`, `vision_model`, `embedding_provider`, `embedding_model`
- **Healthcheck:** `GET /health`
- **Thread-safe** — `run_in_threadpool()` para não bloquear uvicorn
- **Resposta:** `StrideReport` JSON completo

### Credenciais e Segredos

- **HashiCorp Vault** (local no Docker) — paths `archguard/<provider>`
- **AWS Secrets Manager** — backend alternativo para deploys AWS
- **Resolução em cascata:** Vault → campo manual (sessão UI) → variável de ambiente → None
- `resolve_secret_with_meta()` retorna (value, source, vault_path_used) para auditabilidade

### Interface Streamlit (4 Abas)

| Aba | Função |
|-----|--------|
| **📚 Base RAG** | Configuração de embedding, status da collection ChromaDB, ingestão |
| **🔍 Analisar** | Upload de diagrama, pipeline STRIDE, resultados, downloads, diagrama hardened |
| **📈 Dashboard** | Visualizações Plotly da análise corrente |
| **📋 Execuções** | Histórico, filtros, export em lote, restaurar sessão |

**Sidebar:**
- Seletor de LLM provider + modal de configuração
- Seletor de modelo Claude (Anthropic: Haiku/Sonnet/Opus)
- Embedding provider + modal de configuração
- Slider YOLO confidence threshold (0.1–0.9)
- Toggle + configuração ntfy.sh (3 modos)
- Widget de status da API REST

---

## 🏗️ Arquitetura (resumo)

```mermaid
flowchart LR
    subgraph UI["Streamlit (4 abas)"]
        RAG_TAB[Base RAG]
        ANALYZE[Analisar]
        DASH[Dashboard]
        EXEC[Execuções]
        RAG_TAB -->|ingestão| CHROMA[(ChromaDB)]
        ANALYZE --> ENGINE
        ANALYZE -->|persiste| AUDIT[(PostgreSQL + MinIO)]
        EXEC --> AUDIT
        DASH -.->|session_state| ANALYZE
    end

    subgraph ENGINE["Pipeline (stride_engine)"]
        LOAD[image_loader] --> FUSION[detection_fusion\nYOLO + Vision]
        FUSION --> RAG_Q[RagQueryAgent]
        RAG_Q --> STRIDE[StrideAnalysisAgent]
        STRIDE --> RISK[risk_rubric +\nCriticalityAgent]
        RISK --> REPORT[StrideReport]
        REPORT --> MERMAID[mermaid_generator]
        REPORT -.-> HARDENED[HardenedDiagramAgent]
    end

    subgraph LLM["Multi-LLM (LangChain Adapter)"]
        P[OpenAI / Anthropic / Bedrock / Ollama / LM Studio]
    end

    subgraph SECRETS["Credenciais"]
        VAULT[HashiCorp Vault]
        AWS_SM[AWS Secrets Manager]
        ENV[.env / manual]
    end

    ENGINE -.-> P
    RAG_Q <--> CHROMA
    REPORT --> EXP[PDF / JSON / MD]
    ANALYZE -.-> NTFY[ntfy.sh]
    P -.-> SECRETS
```

Diagrama completo e tabela de módulos: **[docs/architecture.md](docs/architecture.md)**

---

## 📁 Estrutura de pastas

```
ArchGuard-AI/
├── app/
│   ├── main.py                    # Entrypoint Streamlit (abas + sidebar + API auto-start)
│   ├── config.py                  # APP_ENV, logging, thresholds, feature gates
│   ├── api/                       # FastAPI REST (runner, rotas, schemas, services)
│   ├── ui/                        # páginas, sidebar, modais LLM/embedding, mermaid_view, theme
│   ├── core/                      # stride_engine, detection_fusion, rag_store, rag_ingest,
│   │   │                          # risk_rubric, schemas, prompts, mermaid_generator,
│   │   │                          # vision_detector, image_loader, pipeline_trace
│   │   └── agents/               # RagQuery, StrideAnalysis, Criticality, HardenedDiagram
│   ├── llm/                       # LLMProvider + factory + providers/ + model_catalog + langchain_adapter
│   ├── secrets/                   # Vault + AWS SM + resolver (cascata)
│   ├── audit/                     # PostgreSQL: tabela executions + export em lote
│   ├── storage/                   # MinIO/S3: upload/download de 3 artefatos por análise
│   ├── exporters/                 # PDF, JSON, Markdown (+ PDF combinado + templates/)
│   └── notifications/             # ntfy_client (publish + regras + dispatcher)
├── models/archguard-v1.onnx       # YOLOv8 ONNX (6 classes) — NÃO retreinar
├── RAG/*.md                       # 12 artigos STRIDE (corpus ChromaDB)
├── docs/
│   ├── architecture.md            # arquitetura atual (camadas, pipeline, infra)
│   ├── flow-decisions.md          # 13 decisões de orquestração e comportamento
│   └── workflow.md                # guia histórico do MVP
├── samples/diagrams/              # diagramas de exemplo para testes manuais
├── scripts/                       # docker-build/up/down/logs, minio-init, vault-init/seed
├── tests/unit/                    # 25 arquivos, 508 testes, ≥96% cobertura (core)
├── docker-compose.yml             # app + chromadb + postgres + minio + vault + ollama (profile)
├── Makefile                       # atalhos (make build/up/down/logs/ps)
├── requirements.txt
├── pyproject.toml                 # metadata, deps, pytest config
├── .env.example
└── build_state.json               # histórico de fases e gotchas
```

---

## 🚀 Como rodar

### Opção A — Docker (recomendado)

```bash
cp .env.example .env    # opcional — defaults para dev local

docker compose build    # primeira vez ou após mudar requirements/Dockerfile
docker compose up -d    # sobe app + chromadb + postgres + minio + vault em background
```

Rebuild e subir de uma vez:

```bash
docker compose up --build -d
```

Com Ollama local (modelo de IA no host):

```bash
docker compose --profile local-llm up -d   # sobe ollama junto (pull de modelo separado)
docker compose exec ollama ollama pull llama3.1
```

Logs e parada:

```bash
docker compose logs -f app   # Ctrl+C só sai dos logs
docker compose down          # para tudo (-v apaga volumes/Chroma)
```

Acesse **http://localhost:8501**. O `docker-compose.yml` já monta `./app` no container com hot-reload ao salvar `.py`.

A API REST sobe junto com a aplicação em **http://localhost:8502** (Swagger em `/docs`).

**Serviços auxiliares:** Chroma `:8000`, Postgres `:5432`, MinIO API `:9000` / console `:9001`, Vault `:8200`, Ollama `:11434` (profile).

> Sempre use `-d` no `up` — `docker compose up` sem `-d` pode disparar o bug `watch_events` em versões antigas do Compose.

**Atalhos (Makefile):**

```bash
make build       # docker compose build (BuildKit)
make up          # docker compose up -d
make up-dev      # hot-reload com mount de ./app
make up-build    # rebuild + up
make down        # docker compose down
make logs        # logs do app
make logs-chroma # logs do ChromaDB
make ps          # docker compose ps
```

**Fluxo na UI:**

1. **📚 Base RAG** — configure embedding provider/modelo e clique em **Ingerir base RAG**
2. **🔍 Analisar** — liberado após ingestão; upload de diagrama → pipeline STRIDE → resultados
3. **Sidebar** — provedor LLM, modelo Claude, embedding, YOLO threshold, ntfy
4. **📈 Dashboard** — visualizações interativas do report atual
5. **📋 Execuções** — histórico; filtros; 3 diagramas no S3; **Restaurar sessão**; export em lote

**Vault (opcional):** após subir o stack, `./scripts/vault-seed.sh` envia chaves do `.env` para paths `archguard/<provider>`.

Ollama/LM Studio no host: use `http://host.docker.internal:11434` ou `:1234` nos modais.

### Opção B — Local (sem Docker)

Requer Python 3.11/3.12.

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env
streamlit run app/main.py
```

ChromaDB, PostgreSQL e MinIO precisam estar acessíveis — ou suba só os serviços via Docker:

```bash
docker compose up -d chromadb postgres minio vault
```

> **SVG:** requer `libcairo2` nativo (incluído no Docker; no macOS: `brew install cairo`; no Windows: não disponível nativamente).

---

## 🔌 API REST (FastAPI)

A API é iniciada automaticamente como daemon thread no primeiro boot do Streamlit e permanece disponível.

- **Swagger UI:** `http://localhost:8502/docs`
- **OpenAPI JSON:** `http://localhost:8502/openapi.json`
- **Healthcheck:** `GET /health`
- **Análise STRIDE:** `POST /api/v1/analyze` (`multipart/form-data`)

| Campo | Tipo | Obrigatório | Descrição |
|-------|------|-------------|-----------|
| `file` | arquivo | ✅ | Diagrama (PNG/JPG/SVG/XML, ≤20 MB) |
| `provider` | string | — | `openai` / `anthropic` / `bedrock` / `ollama` / `lmstudio` |
| `api_key` | string | — | API key do provider |
| `base_url` | string | — | URL base (Ollama/LM Studio) |
| `chat_model` | string | — | Modelo para chat/STRIDE |
| `vision_model` | string | — | Modelo para detecção visual |
| `embedding_provider` | string | — | Provider de embedding |
| `embedding_model` | string | — | Modelo de embedding |

**Resposta:** `StrideReport` (JSON, 20+ campos incluindo components, vulnerabilities, risk_assessment, mermaid_diagram, pipeline_trace)

Erros: 400 (arquivo inválido), 422 (validação), 500 (falha no pipeline).

---

## 🔑 Provedores LLM e credenciais

| Provider | API key | Modelos default | Observações |
|----------|---------|-----------------|-------------|
| **OpenAI** | Sim | gpt-4o-mini / gpt-4o / text-embedding-3-small | Chat + visão + embeddings |
| **Anthropic** | Sim | claude-sonnet-5 / sentence-transformers (local) | Seletor Haiku/Sonnet/Opus; fallback de temperature |
| **AWS Bedrock** | Bearer token | Claude Sonnet / Titan Embed | Converse API; região via `BEDROCK_REGION` |
| **Ollama** | Não | llama3.1 / llava / nomic-embed-text | Host local; visão requer modelo multimodal |
| **LM Studio** | Opcional | Modelo em execução local | OpenAI-compatible em `:1234` |

**Ordem de credenciais:** Vault (`archguard/<provider>`) → campo manual (sessão) → `.env`.

**AWS Secrets Manager:** backend alternativo (para deploys em nuvem AWS).

**Embeddings (RAG):** dropdown separado na aba Base RAG (`local`, `openai`, `ollama`, `lmstudio`) + modal **Configurar Embeddings**. Collection Chroma = `{provider}__{model}`.

Detalhes: [flow-decisions.md §8](docs/flow-decisions.md#8-credenciais-e-segredos)

---

## 🔔 Notificações (ntfy.sh)

Na sidebar: habilite, informe o tópico e escolha o modo:

| Modo | Disparo | Prioridade |
|------|---------|------------|
| **Sempre** | Resumo + alerta para Critical/High | default + urgent/high |
| **Notificar tudo** | Resumo + lista de TODAS as vulnerabilidades | escala com severidade máxima |
| **Apenas Critical/High** | Resumo + apenas alertas graves | default + urgent/high |

- **Resiliente:** falha de rede nunca quebra o pipeline
- **Self-hosted:** `NTFY_BASE_URL` no `.env` para instância própria

---

## 🧪 Testes

```bash
pytest tests/ -v --cov=app --cov-report=term-missing
```

**Suite atual:** **508 testes passando** (25 arquivos); cobertura ≥ **96%** em `app/core`, `app/llm`, `app/exporters` e `app/notifications`.

**Fixtures compartilhadas** (`tests/conftest.py`): `sample_component`, `sample_vulnerability`, `sample_report`, `fake_image_bytes`, `mock_llm_provider`.

> **Windows:** exit code do pytest pode ser não-zero por conflito OpenMP no shutdown (torch/sklearn). Confie na linha `N passed`. Use `$env:KMP_DUPLICATE_LIB_OK='TRUE'` se necessário.

---

## ⚙️ Variáveis de ambiente

Ver `.env.example`. Principais grupos:

| Grupo | Variáveis | Descrição |
|-------|-----------|-----------|
| Ambiente | `APP_ENV`, `LOG_LEVEL`, `LOG_FORMAT` | `local`/`dev`; text/json logging |
| Vault | `VAULT_ADDR`, `VAULT_TOKEN`, `VAULT_DEV_ROOT_TOKEN` | HashiCorp Vault (opcional) |
| LLM | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `AWS_BEARER_TOKEN_BEDROCK`, `BEDROCK_REGION` | Credenciais dos providers |
| Locais | `OLLAMA_BASE_URL`, `LMSTUDIO_BASE_URL` | URLs dos servidores locais |
| Chroma | `CHROMA_HOST`, `CHROMA_PORT`, `CHROMA_TOKEN` | ChromaDB 0.6.3 |
| API REST | `API_HOST`, `API_PORT`, `API_HOST_DISPLAY` | FastAPI bind |
| Auditoria | `DATABASE_URL`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | PostgreSQL |
| Diagramas (S3) | `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET_DIAGRAMS`, `S3_REGION` | MinIO/S3 |
| RAG | `RAG_MIN_RELEVANCE`, `RAG_MAX_CHUNKS`, `RAG_CHUNKS_PER_TYPE` | Tuning de retrieval |
| Pipeline | `YOLO_CONFIDENCE_THRESHOLD`, `YOLO_LOCK_THRESHOLD`, `RISK_BLEND_MODE`, `AGENTS_ENABLED` | Engine behavior |
| ntfy | `NTFY_BASE_URL`, `NTFY_DEFAULT_TOPIC` | Notificações |

Nenhuma chave é obrigatória para abrir a app — configure na UI ou no `.env` como fallback.

---

## 🐳 Infraestrutura Docker

| Serviço | Imagem | Porta | Função |
|---------|--------|-------|--------|
| **app** | local (build) | 8501 / 8502 | Streamlit + FastAPI |
| **chromadb** | chromadb/chroma:0.6.3 | 8000 | Vector DB (RAG) |
| **postgres** | postgres:16-alpine | 5432 | Auditoria (executions) |
| **minio** | minio/minio | 9000 / 9001 | Object Storage (diagramas) |
| **vault** | vault:latest | 8200 | Gestão de segredos |
| **ollama** | ollama/ollama:latest | 11434 | LLM local (profile `local-llm`) |

**Volumes persistentes:** `chromadb_data`, `postgres_data`, `minio_data`

**Healthchecks:** Postgres (SQL), MinIO (HTTP), App (Streamlit `/_stcore/health`)

**Dockerfile:** python:3.11-slim + libcairo2, libpango, libgl1, libglib2.0 (para cairosvg, opencv, onnxruntime)

---

## 🚧 Limitações conhecidas

- **XML (draw.io):** extrai rótulos textuais; não substitui análise visual quando há imagem embutida.
- **SVG:** requer `libcairo2` nativo (incluído no Docker; indisponível nativamente no Windows).
- **Ollama vision:** apenas com modelos multimodais (`llava`, etc.).
- **Embedding:** trocar modelo exige reingestão na aba **Base RAG**.
- **Auditoria:** requer PostgreSQL e MinIO; se indisponíveis, a análise STRIDE continua (degradação graciosa).
- **Sem `DATABASE_URL`:** a aba **Execuções** informa que a auditoria está desabilitada.
- **Diagrama mínimo:** imagem precisa ter ≥400×300 px e ≤20 MB.
- **Saída LLM:** diagramas complexos (~12+ componentes) podem truncar a resposta; o pipeline usa 2-pass extraction com hints de truncamento.

---

## 📄 Licença

MIT — ver [`LICENSE`](./LICENSE). Projeto acadêmico para o FIAP Software Security Hackathon.
