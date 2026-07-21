# 🛡️ ArchGuard-AI

**Threat Modeling STRIDE via IA — Detecção de Diagramas + Multi-LLM + RAG + Alertas**

> FIAP Software Security Hackathon | v2.1.0

ArchGuard-AI é uma aplicação Streamlit que interpreta **diagramas de arquitetura de software**
(PNG/JPG/SVG/XML) e gera automaticamente uma **modelagem de ameaças STRIDE** completa: componentes
detectados, fronteiras de confiança, ameaças por categoria, contramedidas, plano de ação priorizado e
relatórios exportáveis (PDF/JSON/Markdown), com alertas opcionais via [ntfy.sh](https://ntfy.sh).

> ⚠️ **Escopo estrito:** esta ferramenta analisa exclusivamente **diagramas de arquitetura** (imagens ou
> XML de ferramentas como draw.io/diagrams.net). Ela **nunca** analisa ou gera código-fonte de sistemas.

**Documentação detalhada:** [Arquitetura](docs/architecture.md) · [Decisões de fluxo](docs/flow-decisions.md)

---

## ✨ Funcionalidades

- **Detecção visual híbrida (YOLO + LLM Vision):** modelo YOLOv8 ONNX em 6 classes cloud-agnósticas
  (`actor`, `gateway`, `compute`, `database`, `storage`, `message_bus`); o LLM complementa tipos
  faltantes ou cobre o diagrama quando o YOLO não é suficiente (`detection_fusion.py`).
- **Pipeline multi-agente:** agentes LangChain para consulta RAG, análise STRIDE, criticidade e
  diagrama hardened — com fallbacks determinísticos quando `AGENTS_ENABLED=false`.
- **Multi-LLM:** OpenAI, Anthropic, AWS Bedrock, Ollama e LM Studio — interface única `LLMProvider`,
  trocável pela sidebar e modais de configuração.
- **RAG (ChromaDB):** 12 artigos STRIDE em `RAG/*.md`; collections separadas por fingerprint de
  embedding (`{provider}__{model}`); ingestão pela aba **Base RAG**.
- **Rubrica de risco híbrida:** combina score do LLM, sub-scores determinísticos e CriticalityAgent
  (`RISK_BLEND_MODE`).
- **Credenciais via Vault:** HashiCorp Vault local no Docker; fallback manual na sessão ou `.env`.
- **Relatórios:** PDF (capa por nível de risco), JSON (`StrideReport`) e Markdown.
- **Alertas ntfy.sh:** resumo ao concluir + modos para Critical/High ou todas as ameaças.
- **Diagrama aprimorado:** SVG hardened opcional e Mermaid endurecido para comparação visual.
- **Dashboard:** Plotly (gauge de risco, STRIDE, severidade, heatmap componente × categoria).
- **Auditoria de execuções:** PostgreSQL + MinIO (S3) persistem cada análise com três diagramas (`diagrama_oficial`, `diagrama_flow_data`, `diagrama_aprimorado`); aba **Execuções** com histórico, export em lote e **Restaurar sessão** (relatório + diagrama para **Analisar** / **Dashboard**).
- **API REST (FastAPI):** endpoint paralelo para análise via HTTP (`/api/v1/analyze`) com docs Swagger.

---

## 🏗️ Arquitetura (resumo)

```mermaid
flowchart LR
    subgraph UI["Streamlit"]
        RAG_TAB[Base RAG]
        ANALYZE[Analisar]
        EXEC[Execuções]
        RAG_TAB -->|ingestão| CHROMA[(ChromaDB)]
        ANALYZE --> ENGINE
        ANALYZE -->|persiste| AUDIT[(PostgreSQL + MinIO)]
        EXEC --> AUDIT
    end

    subgraph ENGINE["stride_engine"]
        LOAD[image_loader] --> FUSION[YOLO + Vision]
        FUSION --> RAG_Q[RAG multi-query]
        RAG_Q --> STRIDE[StrideAgent]
        STRIDE --> RISK[rubrica + CriticalityAgent]
        RISK --> REPORT[StrideReport]
    end

    subgraph LLM["Multi-LLM"]
        P[OpenAI / Anthropic / Bedrock / Ollama / LM Studio]
    end

    ENGINE -.-> P
    RAG_Q <--> CHROMA
    REPORT --> EXP[PDF / JSON / MD]
    ANALYZE -.-> NTFY[ntfy.sh]
```

Diagrama completo e tabela de módulos: **[docs/architecture.md](docs/architecture.md)**

---

## 📁 Estrutura de pastas

```
ArchGuard-AI/
├── app/
│   ├── main.py                    # Entrypoint Streamlit (abas + sidebar)
│   ├── config.py                  # APP_ENV, logging, thresholds, audit/S3 via env
│   ├── api/                       # FastAPI REST (runner, rotas, dependências, settings)
│   ├── ui/                        # páginas, sidebar, modais LLM/embedding, mermaid_view
│   ├── core/                      # stride_engine, detection_fusion, agents/,
│   │                              # rag_store, rag_ingest, risk_rubric, schemas
│   ├── llm/                       # LLMProvider + factory + providers/ + model_catalog
│   ├── secrets/                   # Vault + resolve_secret (Vault → manual → env)
│   ├── audit/                     # PostgreSQL: tabela executions + export em lote
│   ├── storage/                   # MinIO/S3: upload/download de diagramas
│   ├── exporters/                 # PDF, JSON, Markdown (+ PDF combinado)
│   └── notifications/             # ntfy_client
├── models/archguard-v1.onnx       # YOLOv8 treinado — não retreinar
├── RAG/*.md                       # 12 artigos STRIDE (corpus ChromaDB)
├── docs/
│   ├── architecture.md            # arquitetura atual (camadas, pipeline, infra)
│   ├── flow-decisions.md          # decisões de orquestração e comportamento
│   └── workflow.md                # guia histórico do MVP
├── samples/diagrams/              # diagramas de exemplo para testes manuais
├── scripts/                       # wrappers opcionais (docker-*.sh, vault-seed.sh)
├── tests/unit/                    # pytest
├── docker-compose.yml             # app + chromadb + postgres + minio + vault
├── Makefile                       # atalhos para os scripts (opcional)
├── requirements.txt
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

Logs e parada:

```bash
docker compose logs -f app   # Ctrl+C só sai dos logs
docker compose down          # para tudo (-v apaga volumes/Chroma)
```

Acesse **http://localhost:8501**. O `docker-compose.yml` já monta `./app` no container com hot-reload ao salvar `.py`.

A API REST sobe junto com a aplicação em **http://localhost:8502** (Swagger em `/docs`).

**Serviços auxiliares:** Chroma `:8000`, Postgres `:5432`, MinIO API `:9000` / console `:9001`, Vault `:8200`.

> Sempre use `-d` no `up` — `docker compose up` sem `-d` pode disparar o bug `watch_events` em versões antigas do Compose.

**Atalhos opcionais:** o projeto inclui wrappers em `scripts/` (`docker-build.sh`, `docker-up.sh`, `docker-logs.sh`, `docker-down.sh`) e um `Makefile` (`make build`, `make up`, `make logs`, `make down`) que encapsulam os mesmos comandos com flags úteis (ex.: BuildKit).

**Fluxo na UI:**

1. **Base RAG** — configure embedding e clique em **Ingerir base RAG**
2. **Analisar** — liberado após ingestão com o mesmo modelo de embedding
3. Sidebar — provedor LLM, **Configurar LLM**, embedding e **Configurar Embeddings**
4. **Execuções** — histórico em expanders; três diagramas no S3; **Restaurar sessão**; export ZIP/PDF único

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

ChromaDB (e opcionalmente Vault/Ollama) precisam estar acessíveis — ou suba só os serviços via Docker:

```bash
docker compose up -d chromadb postgres minio vault
```

---

## 🔌 API REST (FastAPI)

A API é iniciada automaticamente no primeiro boot da app Streamlit (uma vez por processo) e segue disponível durante a execução da aplicação.

- Swagger UI: `http://localhost:8502/docs`
- OpenAPI JSON: `http://localhost:8502/openapi.json`
- Healthcheck: `GET /health`
- Análise: `POST /api/v1/analyze` (`multipart/form-data`)

`file` é obrigatório. Os demais campos (`provider`, `chat_model`, `vision_model`, `embedding_provider`, etc.)
são opcionais; quando omitidos, a API usa defaults de variáveis de ambiente.

---

## 🔑 Provedores LLM e credenciais

| Provider | API key | Observações |
|----------|---------|-------------|
| **OpenAI** | Sim | Chat/visão/embeddings; modelos no modal |
| **Anthropic** | Sim | Modelo Claude selecionável; embeddings → local |
| **AWS Bedrock** | Sim (bearer token) | Converse API; região configurável |
| **Ollama** | Não | Host local; visão requer modelo multimodal |
| **LM Studio** | Opcional | OpenAI-compatible em `:1234` |

**Ordem de credenciais:** Vault (`archguard/<provider>`) → campo manual (sessão) → `.env`.

**Embeddings (RAG):** dropdown separado (`local`, `openai`, `ollama`, `lmstudio`) + modal **Configurar Embeddings**. Collection Chroma = `{provider}__{model}`.

Detalhes: [flow-decisions.md §8](docs/flow-decisions.md#8-credenciais-e-segredos)

---

## 🔔 Notificações (ntfy.sh)

Na sidebar: habilite, informe o tópico e escolha o modo:

- **Sempre** — resumo + alerta Critical/High
- **Notificar tudo** — resumo + lista de todas as ameaças
- **Apenas Critical/High** — só alertas graves

`NTFY_BASE_URL` no `.env` para instância self-hosted.

---

## 🧪 Testes

```bash
pytest tests/ -v --cov=app --cov-report=term-missing
```

Suite atual: **508 testes passando**; cobertura ≥ 96% em `app/core`, `app/llm`, `app/exporters` e `app/notifications`.

> **Windows:** exit code do pytest pode ser não-zero por conflito OpenMP no shutdown (torch/sklearn). Confie na linha `N passed`. Use `$env:KMP_DUPLICATE_LIB_OK='TRUE'` se necessário.

---

## ⚙️ Variáveis de ambiente

Ver `.env.example`. Principais grupos:

| Grupo | Exemplos |
|-------|----------|
| Ambiente | `APP_ENV`, `LOG_LEVEL`, `LOG_FORMAT` |
| Vault | `VAULT_ADDR`, `VAULT_TOKEN`, `VAULT_DEV_ROOT_TOKEN` |
| LLM | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `AWS_BEARER_TOKEN_BEDROCK`, `BEDROCK_REGION` |
| Locais | `OLLAMA_BASE_URL`, `LMSTUDIO_BASE_URL` |
| Chroma | `CHROMA_HOST`, `CHROMA_PORT`, `CHROMA_TOKEN` |
| API REST | `API_HOST`, `API_PORT`, `API_HOST_DISPLAY` |
| Auditoria | `DATABASE_URL`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` |
| Diagramas (S3) | `S3_ENDPOINT_URL`, `S3_ACCESS_KEY`, `S3_SECRET_KEY`, `S3_BUCKET_DIAGRAMS`, `S3_REGION` |
| RAG | `RAG_MIN_RELEVANCE`, `RAG_MAX_CHUNKS`, `RAG_CHUNKS_PER_TYPE` |
| Pipeline | `YOLO_CONFIDENCE_THRESHOLD`, `YOLO_LOCK_THRESHOLD`, `RISK_BLEND_MODE`, `AGENTS_ENABLED` |
| ntfy | `NTFY_BASE_URL`, `NTFY_DEFAULT_TOPIC` |

Nenhuma chave é obrigatória para abrir a app — configure na UI ou no `.env` como fallback.

---

## 🚧 Limitações conhecidas

- XML (draw.io): extrai rótulos textuais; não substitui análise visual quando há imagem.
- Ollama vision só com modelos multimodais (`llava`, etc.).
- Trocar modelo de embedding exige reingestão na aba **Base RAG**.
- Auditoria requer PostgreSQL e MinIO acessíveis; se indisponíveis, a análise STRIDE continua (degradação graciosa).
- Sem `DATABASE_URL`, a aba **Execuções** informa que a auditoria está desabilitada.

---

## 📄 Licença

MIT — ver [`LICENSE`](./LICENSE). Projeto acadêmico para o FIAP Software Security Hackathon.
