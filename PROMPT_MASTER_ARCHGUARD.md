# ArchGuard-AI — Prompt Mestre de Execução (v2.0.0)
## Threat Modeling STRIDE via IA — Detecção de Diagramas + Multi-LLM + RAG + Alertas

> **Projeto:** FIAP Software Security Hackathon — Fase 5
> **Stack:** Python · Streamlit · ONNX Runtime (YOLOv8) · ChromaDB (RAG) · Multi-LLM (OpenAI/Anthropic/Ollama/HuggingFace) · ntfy.sh
> **Escopo estrito:** Interpretar diagramas de arquitetura (PNG/JPG/SVG/XML) e gerar modelagem de ameaças STRIDE.
> **Fora de escopo:** Análise de código-fonte de sistemas em qualquer linguagem. Isso NUNCA deve ser implementado.

---

## COMO USAR ESTE DOCUMENTO

Este prompt é **pausável e retomável**. Cada fase tem:
- ✅ **CHECKPOINT** — critério verificável antes de avançar
- 📁 **ESTADO** — atualização de `build_state.json`
- ⏸️ **PONTO DE PAUSA SEGURO**
- 🔁 **RETOMADA** — comando para retomar

**Ao iniciar qualquer sessão**, execute:
```powershell
Get-Content build_state.json | ConvertFrom-Json | Format-List
```

---

## PONTO DE PARTIDA — O QUE JÁ EXISTE (reaproveitar, não recriar)

| Artefato | Local | Reaproveitamento |
|---|---|---|
| Dataset builder (SVG→PNG 640×640, YOLO labels) | `jupyter/data-process-icon.ipynb` | Portar lógica para `scripts/build_dataset.py` (opcional, só se precisar retreinar) |
| Treino YOLOv8n, 6 classes (`actor, gateway, compute, database, storage, message_bus`) | `jupyter/yolo-train.ipynb` | Modelo final já exportado — **não retreinar**, apenas consumir |
| Modelo treinado | `models/archguard-v1.onnx` | Consumir via `onnxruntime` em `core/vision_detector.py` |
| RAG ingestion (ChromaDB + embeddings) | `jupyter/rag-injection.ipynb` | Portar para `scripts/ingest_rag.py` (produção, idempotente) |
| Base de conhecimento STRIDE (12 artigos) | `RAG/*.md` | Corpus de ingestão no ChromaDB |
| Docker Compose (chromadb) | `docker-compose.yml` | Estender com serviço `app` (+ `ollama` opcional) |
| Fluxo de referência (YOLO+fallback, Mermaid, STRIDE, Gherkin, pricing) | `docs/workflow.md` | Base conceitual do pipeline — generalizar para multi-LLM |
| Conceitos STRIDE/DFD (entidades, processos, data stores, trust boundaries) | `docs/detalhes_conceituais.txt` (Artefatos) | Base para prompt engineering de extração de componentes |

---

## CONTROLE DE ESTADO — `build_state.json`

Criar na Fase 0:
```json
{
  "project": "ArchGuard-AI",
  "version": "2.0.0",
  "last_updated": "",
  "current_phase": 0,
  "completed_phases": [],
  "notes": [],
  "yolo_model_available": true,
  "rag_ingested": false,
  "llm_providers_implemented": [],
  "exporters_implemented": [],
  "ntfy_integrated": false,
  "tests_passing": false,
  "docker_ready": false,
  "docs_complete": false
}
```

---

## ARQUITETURA GERAL (app único Streamlit — sem FastAPI separado)

```
ArchGuard-AI/
├── app/
│   ├── main.py                       # Streamlit entrypoint (roteamento de páginas)
│   ├── ui/
│   │   ├── theme.py                  # CSS dark profissional (tema cybersecurity)
│   │   ├── sidebar.py                 # seleção de provider LLM, API keys (session_state), config ntfy
│   │   ├── page_analyze.py            # upload + pipeline + exibição de resultados
│   │   ├── page_dashboard.py          # gráficos (plotly): STRIDE matrix, severidade, risk score
│   │   └── page_reports.py            # downloads PDF/JSON/MD
│   ├── core/
│   │   ├── schemas.py                 # Pydantic: Component, TrustBoundary, DataFlow, StrideVulnerability, StrideReport
│   │   ├── image_loader.py            # normaliza PNG/JPG/SVG/XML -> PIL.Image/np.ndarray
│   │   ├── vision_detector.py         # YOLO ONNX Runtime (archguard-v1.onnx) + cálculo de confiança média
│   │   ├── stride_engine.py           # orquestra: detecção -> RAG -> prompt LLM -> StrideReport validado
│   │   ├── mermaid_generator.py       # gera DFD Mermaid a partir dos componentes
│   │   └── rag_store.py               # cliente ChromaDB: ingest_documents(), query(k)
│   ├── llm/
│   │   ├── base.py                    # ABC LLMProvider: chat(), vision(image), embeddings(texts)
│   │   ├── factory.py                 # get_provider(name, api_key, extra_config) -> LLMProvider
│   │   └── providers/
│   │       ├── openai_provider.py     # ChatGPT (gpt-4o / gpt-4o-mini)
│   │       ├── anthropic_provider.py  # Claude (claude-sonnet-4)
│   │       ├── ollama_provider.py     # local, http://localhost:11434
│   │       └── huggingface_provider.py# Inference API / local pipeline
│   ├── exporters/
│   │   ├── pdf_exporter.py            # reportlab -> relatório STRIDE em PDF
│   │   ├── json_exporter.py           # StrideReport.model_dump_json()
│   │   └── markdown_exporter.py       # relatório .md legível
│   └── notifications/
│       └── ntfy_client.py             # publish(topic, message, title, priority, tags)
├── models/archguard-v1.onnx           # já existe
├── RAG/*.md                            # já existe
├── scripts/
│   └── ingest_rag.py                   # porta rag-injection.ipynb para produção
├── tests/
│   ├── conftest.py
│   └── unit/
│       ├── test_schemas.py
│       ├── test_vision_detector.py
│       ├── test_llm_providers.py
│       ├── test_stride_engine.py
│       ├── test_exporters.py
│       ├── test_ntfy_client.py
│       └── test_rag_store.py
├── docker-compose.yml                  # app + chromadb (+ ollama opcional)
├── Dockerfile
├── requirements.txt
├── .env.example
└── build_state.json
```

---
---

# FASE 0 — FUNDAÇÃO E SCAFFOLDING

**Objetivo:** estrutura de diretórios, dependências, variáveis de ambiente.

## Tarefa 0.1 — Estrutura de diretórios
```powershell
New-Item -ItemType Directory -Force -Path app/ui, app/core, app/llm/providers, app/exporters, app/notifications, scripts, tests/unit
```

## Tarefa 0.2 — `requirements.txt` (substituir o atual)
```txt
# === Frontend ===
streamlit==1.38.0
streamlit-mermaid==0.2.0
plotly==5.24.0
pandas==2.2.2

# === Vision / YOLO ===
onnxruntime==1.19.2
opencv-python==4.10.0.84
numpy==1.26.4
Pillow==10.4.0
cairosvg==2.7.1          # SVG -> PNG
lxml==5.3.0              # parsing XML (draw.io / diagrams.net)

# === LLM Providers ===
openai==1.51.0            # ChatGPT + compatível com Ollama (OpenAI-like API)
anthropic==0.34.0
huggingface_hub==0.25.1

# === RAG ===
chromadb==0.5.5
sentence-transformers==3.1.1

# === Reports ===
reportlab==4.2.2
markdown==3.7
jinja2==3.1.4

# === Notifications ===
requests==2.32.3

# === Core ===
pydantic==2.8.2
python-dotenv==1.0.1
loguru==0.7.2
tenacity==9.0.0            # retry em chamadas de API externas

# === Testing ===
pytest==8.3.2
pytest-mock==3.14.0
pytest-cov==5.0.0
```

## Tarefa 0.3 — `.env.example`
```env
# Nenhuma chave é obrigatória aqui — o usuário informa na sidebar da UI.
# Estas variáveis servem apenas como fallback/defaults para uso local/dev.
OPENAI_API_KEY=
ANTHROPIC_API_KEY=
HUGGINGFACE_API_KEY=
OLLAMA_BASE_URL=http://localhost:11434

CHROMA_HOST=localhost
CHROMA_PORT=8000
CHROMA_TOKEN=

NTFY_BASE_URL=https://ntfy.sh
NTFY_DEFAULT_TOPIC=

YOLO_MODEL_PATH=./models/archguard-v1.onnx
YOLO_CONFIDENCE_THRESHOLD=0.40
```

## ✅ CHECKPOINT FASE 0
- [ ] Diretórios criados conforme árvore
- [ ] `pip install -r requirements.txt` sem erros
- [ ] `.env` criado a partir de `.env.example`
- [ ] `build_state.json`: `"current_phase": 1`

⏸️ **PAUSA SEGURA**

---
---

# FASE 1 — SCHEMAS E CONTRATOS DE DADOS

## Tarefa 1.1 — `app/core/schemas.py`

Definir com Pydantic (mesma essência do prompt anterior, mas simplificado para o escopo diagrama-apenas):

- `ComponentType` (Enum): `ACTOR, GATEWAY, COMPUTE, DATABASE, STORAGE, MESSAGE_BUS, UNKNOWN` (alinhado às 6 classes do YOLO + fallback livre da LLM Vision que pode reclassificar/enriquecer com subtipos em `description`)
- `DetectionSource` (Enum): `YOLO`, `LLM_VISION`, `HYBRID`
- `ArchitectureComponent`: id, name, type, description, trust_level, connected_to: list[str], bbox: Optional[tuple], confidence: float, source: DetectionSource
- `TrustBoundary`: id, name, boundary_type, components_inside
- `StrideCategory` (Enum): 6 categorias clássicas
- `SeverityLevel` (Enum): Critical/High/Medium/Low/Informational
- `StrideVulnerability`: category, severity, title, description, affected_component_id, attack_vector, impact, countermeasures: list[str] (min 3), cve_references, cwe_references, implementation_priority (1-5)
- `StrideReport`: analysis_id, generated_at, diagram_summary, components, trust_boundaries, vulnerabilities, overall_risk_score (0-10), executive_summary, critical_findings, priority_actions, stride_matrix, mermaid_diagram: str, detection_confidence_avg: float, llm_provider_used: str

## ✅ CHECKPOINT FASE 1
```powershell
python -c "from app.core.schemas import StrideReport; print('OK')"
```
- [ ] Import sem erros
- [ ] `tests/unit/test_schemas.py` cobre validação de ranges (risk_score 0-10, priority 1-5)

⏸️ **PAUSA SEGURA**

---
---

# FASE 2 — ABSTRAÇÃO MULTI-LLM (Strategy Pattern)

## Tarefa 2.1 — `app/llm/base.py`
```python
from abc import ABC, abstractmethod
from typing import Optional

class LLMProvider(ABC):
    @abstractmethod
    def chat(self, system: str, prompt: str, temperature: float = 0.2, max_tokens: int = 4096) -> str: ...

    @abstractmethod
    def vision(self, system: str, prompt: str, image_bytes: bytes, media_type: str = "image/png") -> str: ...

    @abstractmethod
    def embeddings(self, texts: list[str]) -> list[list[float]]: ...

    @property
    @abstractmethod
    def name(self) -> str: ...
```

## Tarefa 2.2 — Implementações
- `providers/openai_provider.py`: usa `openai.OpenAI(api_key=...)`, `chat.completions.create` (modelo texto: `gpt-4o-mini`; vision: `gpt-4o`); embeddings: `text-embedding-3-small`.
- `providers/anthropic_provider.py`: `anthropic.Anthropic(api_key=...)`, `messages.create`; vision via content blocks base64; **embeddings não suportado nativamente** → levantar `NotImplementedError` com fallback documentado (usar `sentence-transformers` local para embeddings quando provider = anthropic/ollama sem endpoint de embeddings).
- `providers/ollama_provider.py`: usa endpoint OpenAI-compatível (`/v1/chat/completions`, `/v1/embeddings`) via `openai.OpenAI(base_url=OLLAMA_BASE_URL + "/v1", api_key="ollama")`; vision apenas se o modelo local suportar (ex.: `llava`), documentar limitação.
- `providers/huggingface_provider.py`: `huggingface_hub.InferenceClient`; chat via `chat_completion`; vision via `image_to_text`/`chat_completion` multimodal se modelo suportar (ex.: `Qwen2-VL`); embeddings via `feature_extraction`.

## Tarefa 2.3 — `app/llm/factory.py`
```python
def get_provider(name: str, api_key: str | None, **kwargs) -> LLMProvider:
    # name in {"openai", "anthropic", "ollama", "huggingface"}
    # valida chave obrigatória exceto para "ollama" (local, sem key)
    ...
```

**Segurança:** nunca logar `api_key`; nunca persistir em disco — manter somente em `st.session_state` (sessão do navegador).

## ✅ CHECKPOINT FASE 2
- [ ] `tests/unit/test_llm_providers.py` — mocka HTTP (via `pytest-mock` / `responses`) para os 4 providers, valida que `chat()`/`vision()`/`embeddings()` retornam formatos esperados
- [ ] `factory.get_provider` levanta erro claro se API key ausente (exceto ollama)
- [ ] `build_state.json`: adicionar 4 providers em `llm_providers_implemented`

⏸️ **PAUSA SEGURA**

---
---

# FASE 3 — DETECÇÃO VISUAL (YOLO ONNX) + NORMALIZAÇÃO DE ENTRADA

## Tarefa 3.1 — `app/core/image_loader.py`
- Aceitar PNG/JPG/JPEG/BMP/WEBP diretamente.
- SVG: converter para PNG via `cairosvg.svg2png(bytes_in, output_width=1280)`.
- XML (draw.io/diagrams.net export): parsear com `lxml`, extrair rótulos de `mxCell` como hint textual opcional (não crítico — se falhar, seguir só com render visual se disponível); documentar como suporte parcial.
- Validações: dimensão mínima 400×300, tamanho máx 20MB, rejeitar arquivos não suportados com erro claro.

## Tarefa 3.2 — `app/core/vision_detector.py`
```python
import onnxruntime as ort
import numpy as np

CLASS_NAMES = ["actor", "gateway", "compute", "database", "storage", "message_bus"]

class YoloDetector:
    def __init__(self, model_path: str, conf_threshold: float = 0.40):
        self.session = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
        self.conf_threshold = conf_threshold

    def detect(self, image_bgr: np.ndarray) -> dict:
        # pré-processamento: resize 640x640, normalize, HWC->CHW
        # inferência via self.session.run
        # pós-processamento: NMS, extrai boxes/classes/confidences
        # retorna {"detections": [...], "avg_confidence": float}
        ...
```
- Reaproveitar lógica de pré/pós-processamento do `jupyter/yolo-train.ipynb` (célula de inferência) — portar, não reinventar.
- Se `avg_confidence < conf_threshold` OU nenhuma detecção → sinalizar necessidade de fallback (`needs_llm_fallback: bool`).

## ✅ CHECKPOINT FASE 3
```powershell
python -c "from app.core.vision_detector import YoloDetector; d = YoloDetector('models/archguard-v1.onnx'); print('OK')"
```
- [ ] `tests/unit/test_vision_detector.py`: testa com imagem sintética (mock ONNX session ou fixture real pequena), valida shape de saída e lógica de threshold
- [ ] Suporte SVG testado com um ícone de exemplo

⏸️ **PAUSA SEGURA**

---
---

# FASE 4 — RAG (ChromaDB) — PORTAR NOTEBOOK PARA PRODUÇÃO

## Tarefa 4.1 — `app/core/rag_store.py`
```python
import chromadb
from chromadb.config import Settings

class RagStore:
    def __init__(self, host: str, port: int, token: str | None, collection_name="stride_kb"):
        self.client = chromadb.HttpClient(host=host, port=port, ...)
        self.collection = self.client.get_or_create_collection(collection_name)

    def ingest_markdown_files(self, folder: str, embed_fn) -> int:
        # chunking (ex.: por seção ##), gera embeddings via embed_fn (LLMProvider.embeddings)
        # upsert idempotente (id = hash do chunk) — evita duplicar ao rodar 2x
        ...

    def query(self, query_text: str, embed_fn, k: int = 5) -> list[str]:
        ...
```

## Tarefa 4.2 — `scripts/ingest_rag.py` (substitui o notebook para uso repetível)
```powershell
python scripts/ingest_rag.py --source RAG/ --provider openai --api-key $env:OPENAI_API_KEY
```
- Idempotente: reexecutar não duplica chunks.
- Loga quantos chunks/arquivos processados.
- Atualiza `build_state.json["rag_ingested"] = true`.

**Nota de portabilidade:** o notebook original usa embeddings via LM Studio (`nomic-embed-text-v1.5`). Generalizar para usar `embed_fn` do provider selecionado (OpenAI embeddings, ou `sentence-transformers` local como fallback universal quando o provider não suporta embeddings — ex. Anthropic/Ollama sem endpoint compatível).

## ✅ CHECKPOINT FASE 4
- [ ] `docker-compose up -d chromadb` sobe sem erro
- [ ] `python scripts/ingest_rag.py` ingere os 12 arquivos sem duplicar em reexecução
- [ ] `tests/unit/test_rag_store.py` com ChromaDB `EphemeralClient` (in-memory) para testes rápidos, mockando embeddings

⏸️ **PAUSA SEGURA**

---
---

# FASE 5 — STRIDE ENGINE (ORQUESTRAÇÃO CENTRAL)

## Tarefa 5.1 — `app/core/stride_engine.py`

Pipeline completo:
```python
def run_pipeline(image_bytes, provider: LLMProvider, yolo: YoloDetector, rag: RagStore, conf_threshold: float) -> StrideReport:
    # 1. Normaliza imagem (image_loader)
    # 2. Detecção YOLO -> components brutos + avg_confidence
    # 3. Se avg_confidence < threshold ou 0 detections:
    #        fallback: provider.vision(system=COMPONENT_DETECTION_PROMPT, ...) -> extrai componentes via LLM
    #        source = HYBRID se YOLO teve alguma detecção, senão LLM_VISION
    # 4. RAG: monta query a partir dos tipos de componentes + trust boundaries candidatos
    #        -> rag.query(...) -> contexto STRIDE relevante (chunks dos 12 artigos)
    # 5. Monta prompt STRIDE_ANALYSIS_PROMPT injetando: componentes, boundaries, contexto RAG
    # 6. provider.chat(...) -> JSON bruto -> valida/parseia em StrideReport (Pydantic)
    # 7. Gera mermaid_diagram (mermaid_generator.generate(components, flows))
    # 8. Retorna StrideReport completo
```

## Tarefa 5.2 — Prompts (arquivo `app/core/prompts.py`)
Reaproveitar e adaptar os prompts do `docs/workflow.md` (detecção + STRIDE) e do prompt anterior do usuário, mas:
- Sempre explicitar a **perspectiva de análise** no prompt (achado do RAG: "analyze from the perspective of the component/data flow being attacked" — reduz erros de classificação, conforme artigos 04/12 do RAG).
- Explicitar que a fronteira de confiança (trust boundary) deve ser inferida mesmo se não desenhada explicitamente (heurística: Internet-facing vs. subnet privada vs. data store).
- Sempre pedir mínimo 3 contramedidas por ameaça.
- Reforçar no system prompt: **"Você analisa exclusivamente diagramas de arquitetura de software. Nunca analise ou gere código-fonte."**

## ✅ CHECKPOINT FASE 5
- [ ] `tests/unit/test_stride_engine.py`: mocka `YoloDetector`, `LLMProvider`, `RagStore` — testa os 3 caminhos (YOLO confiante / fallback LLM / híbrido)
- [ ] Pipeline retorna `StrideReport` válido (Pydantic) em todos os caminhos

⏸️ **PAUSA SEGURA**

---
---

# FASE 6 — EXPORTADORES (PDF, JSON, Markdown)

## Tarefa 6.1 — `app/exporters/json_exporter.py`
```python
def export_json(report: StrideReport) -> bytes:
    return report.model_dump_json(indent=2).encode("utf-8")
```

## Tarefa 6.2 — `app/exporters/markdown_exporter.py`
Template Jinja2 (`templates/report.md.j2`): título, risk score, executive summary, findings, tabela de vulnerabilidades agrupada por severidade, plano de ação.

## Tarefa 6.3 — `app/exporters/pdf_exporter.py`
Usar `reportlab.platypus` (SimpleDocTemplate, Table, Paragraph) para gerar PDF a partir do `StrideReport`:
- Capa com risk score colorido (verde/amarelo/laranja/vermelho conforme faixa)
- Tabela de componentes
- Tabela de vulnerabilidades por severidade
- Seção de plano de ação priorizado

## ✅ CHECKPOINT FASE 6
- [ ] `tests/unit/test_exporters.py`: gera PDF/JSON/MD a partir de um `StrideReport` de fixture, valida bytes não vazios e (para JSON) round-trip de parsing
- [ ] PDF abre corretamente (checagem manual)

⏸️ **PAUSA SEGURA**

---
---

# FASE 7 — NOTIFICAÇÕES ntfy.sh

## Tarefa 7.1 — `app/notifications/ntfy_client.py`
```python
import requests

def publish(base_url: str, topic: str, message: str, title: str | None = None,
            priority: str = "default", tags: list[str] | None = None,
            markdown: bool = False) -> requests.Response:
    headers = {}
    if title: headers["Title"] = title
    if priority: headers["Priority"] = priority
    if tags: headers["Tags"] = ",".join(tags)
    if markdown: headers["Markdown"] = "yes"
    return requests.post(f"{base_url}/{topic}", data=message.encode("utf-8"), headers=headers, timeout=10)
```

## Tarefa 7.2 — Regras de disparo (integradas ao `stride_engine`/UI, configurável na sidebar)
1. **Ao concluir análise:** sempre dispara notificação de resumo — `title="ArchGuard-AI: Análise concluída"`, `priority="default"`, `tags=["shield"]`, mensagem com risk score + contagem de ameaças.
2. **Se houver Critical/High:** dispara notificação adicional de alerta — `priority="urgent"` (Critical) ou `"high"` (High), `tags=["warning","rotating_light"]`, mensagem listando os `critical_findings`.
3. Tópico e URL base (ntfy.sh público ou self-hosted) configuráveis na sidebar; se tópico vazio, notificações são puladas silenciosamente (não bloqueia o pipeline).

## ✅ CHECKPOINT FASE 7
- [ ] `tests/unit/test_ntfy_client.py`: mocka `requests.post`, valida headers montados corretamente para diferentes severidades
- [ ] Teste manual: publica em tópico de teste no ntfy.sh e confirma recebimento no app/web

⏸️ **PAUSA SEGURA**

---
---

# FASE 8 — INTERFACE STREAMLIT

## Tarefa 8.1 — `app/ui/theme.py`
Reaproveitar o CSS dark "cybersecurity" já esboçado no prompt anterior (gradientes vermelho/laranja, JetBrains Mono para código, cards com bordas por severidade).

## Tarefa 8.2 — `app/ui/sidebar.py`
- Seletor de provedor LLM (`selectbox`: ChatGPT / Claude / Ollama / HuggingFace)
- Campo de API key (`st.text_input(type="password")`) — armazenado só em `st.session_state`, nunca em disco/log
- Para Ollama: campo de `base_url` (default `http://localhost:11434`) em vez de API key
- Slider de `YOLO_CONFIDENCE_THRESHOLD`
- Seção "Notificações ntfy": toggle habilitar, campo tópico, checkbox "notificar sempre" / "apenas Critical-High"

## Tarefa 8.3 — `app/ui/page_analyze.py`
- Upload (PNG/JPG/JPEG/SVG/XML)
- Botão "Executar Análise STRIDE" → chama `stride_engine.run_pipeline`
- Exibe: imagem original, componentes detectados (com fonte: YOLO/LLM/Híbrido + confiança), diagrama Mermaid renderizado (`streamlit-mermaid`), resumo executivo, tabela de ameaças, plano de ação

## Tarefa 8.4 — `app/ui/page_dashboard.py`
- Gráficos Plotly: distribuição por categoria STRIDE, por severidade, heatmap componente×categoria

## Tarefa 8.5 — `app/ui/page_reports.py`
- Botões de download: PDF, JSON, Markdown
- Preview do relatório Markdown

## Tarefa 8.6 — `app/main.py`
Roteamento simples via `st.sidebar.radio` ou `st.navigation` (Streamlit ≥1.36).

## ✅ CHECKPOINT FASE 8
```powershell
streamlit run app/main.py
```
- [ ] App abre sem erros em `http://localhost:8501`
- [ ] Fluxo completo end-to-end funciona com pelo menos 1 provider configurado (ex.: Ollama local, sem custo)

⏸️ **PAUSA SEGURA**

---
---

# FASE 9 — TESTES (COMPLETO)

## Tarefa 9.1 — `tests/conftest.py`
Fixtures: `sample_component`, `sample_vulnerability`, `sample_report`, `fake_image_bytes` (PIL gerado em memória), `mock_llm_provider` (stub que retorna JSON fixo).

## Tarefa 9.2 — Executar
```powershell
pytest tests/ -v --cov=app --cov-report=term-missing
```

## ✅ CHECKPOINT FASE 9
- [ ] Todos os testes passam
- [ ] Cobertura ≥ 70% em `app/core`, `app/llm`, `app/exporters`, `app/notifications`
- [ ] `build_state.json["tests_passing"] = true`

⏸️ **PAUSA SEGURA**

---
---

# FASE 10 — DOCKER COMPOSE

## Tarefa 10.1 — `Dockerfile`
```dockerfile
FROM python:3.11-slim
RUN apt-get update && apt-get install -y libcairo2 libpango-1.0-0 libgl1 libglib2.0-0 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
EXPOSE 8501
CMD ["streamlit", "run", "app/main.py", "--server.port=8501", "--server.address=0.0.0.0"]
```

## Tarefa 10.2 — `docker-compose.yml` (estender o existente, não substituir a config do ChromaDB)
```yaml
services:
  chromadb:
    image: chromadb/chroma:latest
    container_name: archguard-chromadb
    ports: ["8000:8000"]
    environment:
      - CHROMA_SERVER_AUTHN_CREDENTIALS=${CHROMA_TOKEN}
      - CHROMA_SERVER_AUTHN_CREDENTIALS_PROVIDER=chromadb.auth.token_authn.TokenAuthCredentialsProvider
      - CHROMA_SERVER_AUTHN_PROVIDER=chromadb.auth.token_authn.TokenAuthenticationServerProvider
      - CHROMA_AUTH_TOKEN_TRANSPORT_HEADER=Authorization
    volumes: ["chromadb_data:/chroma/chroma"]

  app:
    build: .
    container_name: archguard-app
    ports: ["8501:8501"]
    environment:
      - CHROMA_HOST=chromadb
      - CHROMA_PORT=8000
      - CHROMA_TOKEN=${CHROMA_TOKEN}
      - OLLAMA_BASE_URL=http://ollama:11434
    depends_on: [chromadb]
    volumes:
      - ./models:/app/models
      - ./RAG:/app/RAG

  ollama:
    image: ollama/ollama:latest
    container_name: archguard-ollama
    ports: ["11434:11434"]
    volumes: ["ollama_data:/root/.ollama"]
    profiles: ["local-llm"]   # só sobe com: docker compose --profile local-llm up

volumes:
  chromadb_data:
  ollama_data:
```

## ✅ CHECKPOINT FASE 10
```powershell
docker compose up --build -d
docker compose ps
```
- [ ] `app` e `chromadb` saudáveis
- [ ] `docker compose --profile local-llm up -d` sobe `ollama` quando necessário
- [ ] `build_state.json["docker_ready"] = true`

⏸️ **PAUSA SEGURA**

---
---

# FASE 11 — DOCUMENTAÇÃO E ENTREGÁVEIS FINAIS

## Tarefa 11.1 — `README.md`
- Visão geral, arquitetura (diagrama Mermaid do próprio sistema — dogfooding), como rodar (Docker e local), como trocar de LLM provider, como configurar ntfy, estrutura de pastas, licença.

## Tarefa 11.2 — Checklist de entregáveis do Hackathon
- [ ] Documentação do fluxo de desenvolvimento
- [ ] Vídeo ≤ 15 min (gravação manual, fora do escopo de código)
- [ ] Link do GitHub

## ✅ CHECKPOINT FASE 11 — FINAL
```json
{ "current_phase": 11, "status": "READY_FOR_DELIVERY" }
```

---

## RESUMO DE COMANDOS DE RETOMADA POR FASE

| Fase | Comando |
|---|---|
| 0 | `Get-Content build_state.json` |
| 1 | `python -c "from app.core.schemas import StrideReport"` |
| 2 | `pytest tests/unit/test_llm_providers.py -v` |
| 3 | `python -c "from app.core.vision_detector import YoloDetector"` |
| 4 | `python scripts/ingest_rag.py --source RAG/ --provider ollama` |
| 5 | `pytest tests/unit/test_stride_engine.py -v` |
| 6 | `pytest tests/unit/test_exporters.py -v` |
| 7 | `pytest tests/unit/test_ntfy_client.py -v` |
| 8 | `streamlit run app/main.py` |
| 9 | `pytest tests/ -v --cov=app` |
| 10 | `docker compose up --build -d` |
| 11 | Revisar `README.md` |

---

## REGRAS INVIOLÁVEIS (repetir em todo prompt de continuação)

1. **Escopo:** somente diagramas de arquitetura (imagens/SVG/XML). Nunca implementar análise de código-fonte.
2. **Segurança:** API keys apenas em `st.session_state`; nunca gravar em log, arquivo ou repositório.
3. **Reaproveitamento:** não retreinar o YOLO nem recriar o RAG do zero — portar a lógica dos notebooks existentes.
4. **Multi-LLM:** toda funcionalidade de IA deve passar pela interface `LLMProvider` — nunca acoplar direto a um SDK específico fora de `app/llm/providers/`.
5. **Testabilidade:** todo novo módulo em `app/core`, `app/llm`, `app/exporters`, `app/notifications` deve ter teste unitário correspondente com mocks (sem chamadas reais de rede em testes).

---
*ArchGuard-AI v2.0.0 — FIAP Software Security Hackathon 2026*
