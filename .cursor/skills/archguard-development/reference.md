# ArchGuard-AI — Referência de Desenvolvimento

## Pipeline STRIDE (stride_engine.run_pipeline)

1. `image_loader.load_diagram` — normaliza PNG/JPG/SVG/XML
2. `YoloDetector` — ONNX em `models/archguard-v1.onnx`
3. Fallback LLM vision se confiança < threshold ou 0 detecções
4. `RagStore.query` — contexto dos 12 artigos em `RAG/`
5. LLM chat — análise STRIDE com prompt + RAG
6. Parse JSON → `StrideReport` (coerção tolerante)
7. `mermaid_generator.generate_mermaid_dfd` — DFD para UI/export

### Caminhos de detecção

| Condição | `DetectionSource` |
|----------|-------------------|
| YOLO confiante | `yolo` |
| YOLO sem detecções | `llm_vision` |
| YOLO abaixo do threshold | `hybrid` (YOLO + LLM extras) |
| XML sem raster | `llm_vision` via chat com hints de texto |

## Schemas principais (`app/core/schemas.py`)

- `ArchitectureComponent` — componente detectado
- `TrustBoundary` — fronteira de confiança
- `StrideVulnerability` — achado STRIDE (categoria, severidade, contramedidas ≥3)
- `StrideReport` — artefato final do pipeline

Enums: `ComponentType`, `StrideCategory`, `SeverityLevel`, `DetectionSource`.

## LLM — interface e providers

```python
class LLMProvider(ABC):
    def chat(self, system, prompt, temperature=0.2, max_tokens=4096) -> str: ...
    def vision(self, system, prompt, image_bytes, media_type="image/png") -> str: ...
    def embeddings(self, texts: list[str]) -> list[list[float]]: ...
```

Providers: `openai`, `anthropic`, `bedrock`, `ollama`, `lmstudio`. Factory: `get_provider(name, ...)`. UI: dropdown LLM + **Configurar LLM**; dropdown embedding + **Configurar Embeddings** (modais separados).

### APP_ENV e credenciais

- `APP_ENV=local` (padrão): log `DEBUG`
- `APP_ENV=dev`: log `INFO`
- **Vault** (Docker): paths `archguard/{provider}` — modal **Configuração de IA** (botão na sidebar)
- Resolver: `app.secrets.resolve_secret()` — ordem Vault → manual → env

### RAG

Sempre consultado em cada análise (`page_analyze._build_rag`). ChromaDB via `CHROMA_HOST`/`CHROMA_PORT`/`CHROMA_TOKEN` no ambiente (docker-compose). Ingestão pela página **Base RAG** (`app/core/rag_ingest.py`). Falha de conexão → warning + análise sem contexto RAG.

Retry compartilhado: `RETRY` em `app/llm/base.py` (3 tentativas, backoff exponencial).

## Testes

- **Sem rede real**: mockar SDKs no ponto de import ou usar `mock_llm_provider` do conftest.
- Fixtures compartilhadas: `sample_component`, `sample_vulnerability`, `sample_report`, `fake_image_bytes`, `mock_llm_provider`.
- Cobertura alvo: ≥96% em `app/core`, `app/llm`, `app/exporters`, `app/notifications`.
- UI (`app/ui`): validar via `streamlit run` ou AppTest headless, não pytest unitário extensivo.

### Windows (dev)

`pytest` pode retornar exit code ≠ 0 por conflito OpenMP/MKL no shutdown — confiar na linha "N passed". Opcional: `$env:KMP_DUPLICATE_LIB_OK = "TRUE"`.

## Dependências críticas (não alterar sem validar)

| Pacote | Versão / nota |
|--------|---------------|
| Python | 3.11 (Docker) ou 3.12 (local); **não 3.13+** (numpy/onnxruntime) |
| streamlit | 1.38.0 |
| tenacity | <9 (exigência do streamlit) |
| httpx | 0.27.2 (openai/anthropic quebram com ≥0.28) |
| chromadb | 0.6.3 (server Docker deve ser mesma versão; API v2 para viewers externos) |
| opencv | `opencv-python-headless` (sem display) |

## Docker

- `chromadb` + `app` (Streamlit); LLMs locais (Ollama/LM Studio) rodam no host.
- **Nunca** `docker-compose up` sem `-d` (bug `watch_events` no compose v1). Use `./scripts/docker-up.sh` + `./scripts/docker-logs.sh`.
- **Dev/hot-reload:** `./scripts/docker-up.sh --dev` monta `./app`; rebuild só com `--build` ou `docker-build.sh`.
- Compose v2 recomendado: `sudo apt install docker-compose-plugin`

## Segurança e privacidade

- API keys no modal → apenas `st.session_state`, nunca disco/log/repo.
- Texto gerado por LLM em PDF precisa escape XML (`&`, `<`, `>`).
- ntfy: falhas capturadas em `_safe_publish` — nunca abortam análise.

## Ideias futuras (docs/flow-decisions.md §12)

- Mapeamento de custo de mitigação (RAG de preços ou agente MCP/Tavily)
- Geração Gherkin/BDD a partir do relatório STRIDE
- Normalização cloud-agnóstica reforçada nas classes genéricas
