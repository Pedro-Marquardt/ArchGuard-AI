---
name: archguard-development
description: >-
  Desenvolve e mantém o ArchGuard-AI (Streamlit, YOLO, STRIDE, RAG, Multi-LLM).
  Use ao implementar features, corrigir bugs, escrever testes, alterar o pipeline
  de análise, providers LLM, exporters ou UI. Acione quando o usuário mencionar
  ArchGuard, STRIDE, threat modeling, diagrama, YOLO, RAG ou este repositório.
---

# ArchGuard-AI — Skill de Desenvolvimento

## Escopo do produto

- Analisa **somente diagramas de arquitetura** (PNG/JPG/SVG/XML) — nunca código-fonte.
- Pipeline: **upload → detecção visual (YOLO + fallback LLM) → Mermaid DFD → STRIDE + RAG → exportação**.
- Entregáveis: `StrideReport` (Pydantic) exportável em PDF/JSON/Markdown + alertas ntfy opcionais.

## Mapa de módulos

| Caminho | Responsabilidade |
|---------|------------------|
| `app/main.py` | Entrypoint Streamlit; imports absolutos `from app.*` |
| `app/ui/` | Páginas, sidebar, tema — **side-effects de rede (ntfy) ficam aqui** |
| `app/core/` | Pipeline (`stride_engine`), schemas, vision, mermaid, RAG, prompts |
| `app/llm/` | `LLMProvider` (ABC) + `factory` + `providers/` — único lugar com SDKs LLM |
| `app/secrets/` | Resolução de credenciais (ARN AWS em `dev` + fallback manual/env) |
| `app/audit/` | PostgreSQL: persistência de execuções STRIDE + export em lote |
| `app/storage/` | MinIO/S3: upload/download de diagramas por `analysis_id` |
| `app/exporters/` | PDF/JSON/Markdown a partir de `StrideReport` |
| `app/notifications/` | Cliente ntfy — nunca propaga exceção ao pipeline |
| `RAG/*.md` | Corpus STRIDE (12 artigos); ingerir via página **Base RAG** |
| `models/archguard-v1.onnx` | YOLOv8 treinado — **não retreinar** |
| `tests/unit/` | pytest; mocks de LLM, sem chamadas de rede reais |

## Fluxo de trabalho

Ao receber uma tarefa:

1. **Ler contexto**: `docs/workflow.md`, `README.md`, `build_state.json` (decisões e gotchas).
2. **Identificar camada**: core (lógica pura) vs UI (Streamlit) vs provider vs exporter.
3. **Contratos primeiro**: alterações de dados passam por `app/core/schemas.py`.
4. **Prompts**: texto de sistema/usuário em `app/core/prompts.py` — manter scope guardrail.
5. **Testes**: adicionar/ajustar em `tests/unit/test_<modulo>.py`; usar fixtures de `tests/conftest.py`.
6. **Validar**: `pytest tests/ -v --cov=app --cov-report=term-missing`

## Regras arquiteturais (obrigatórias)

```
UI (page_analyze) → stride_engine.run_pipeline() → StrideReport
                         ↑ LLMProvider (injetado)
                         ↑ RagStore (opcional)
notify_report() ← chamado na UI, NÃO dentro do engine
```

- **Schemas Pydantic** são a fonte única de verdade — sem `dict` solto entre módulos.
- **SDKs de LLM** só em `app/llm/providers/`; resto usa `LLMProvider`.
- **`stride_engine.run_pipeline()`** é puro: entrada diagrama + provider → `StrideReport`, sem I/O de rede externo além do que o provider recebe.
- **6 classes YOLO**: `actor, gateway, compute, database, storage, message_bus` (+ `unknown` no schema).
- **Cloud-agnóstico**: contramedidas genéricas com equivalentes AWS/Azure quando relevante.
- **Parsing tolerante**: LLM pode devolver JSON imperfeito — engine coage/filtra, não quebra o pipeline.
- **RAG falhou?** Contexto vazio + warning; análise continua. RAG é **sempre** consultado (sem toggle na sidebar); Chroma via env/docker-compose.
- **`APP_ENV`**: `local` (DEBUG) vs `dev` (INFO). Credenciais via Vault (dialog), manual ou `.env` — `app.secrets.resolve_secret()`.

## Checklist por tipo de mudança

### Nova feature no pipeline
- [ ] Schema atualizado se o contrato mudou
- [ ] Prompt documenta campos JSON esperados
- [ ] `stride_engine.py` orquestra; lógica auxiliar em módulo dedicado
- [ ] Testes cobrem happy path + falhas toleradas
- [ ] UI só orquestra e renderiza — sem lógica STRIDE duplicada

### Novo provider LLM
- [ ] Implementar `LLMProvider` em `app/llm/providers/`
- [ ] Registrar em `app/llm/factory.py`
- [ ] Testes com mock do SDK (nunca instanciar client real nos testes)
- [ ] Dropdown LLM + **Configurar LLM**; dropdown embedding + **Configurar Embeddings** (modais por provider)

### Alteração de UI
- [ ] Estado em `st.session_state`; config via `SidebarConfig` (sidebar: dropdowns LLM/embedding + YOLO + ntfy; modais por provider)
- [ ] `app/main.py` usa imports absolutos; demais módulos `app/` usam relativos
- [ ] Erros de análise → `st.error()`, app não cai

### Exportador
- [ ] Entrada: `StrideReport` validado
- [ ] PDF: escapar texto LLM com `_escape()` antes de `Paragraph` (reportlab)
- [ ] Template Jinja2 relativo a `__file__` (independente de CWD)

## Comandos úteis

```bash
# App local (Python 3.11/3.12)
streamlit run app/main.py

# Docker (sempre -d; logs em scripts/docker-logs.sh)
./scripts/docker-build.sh          # primeira vez / após requirements
./scripts/docker-up.sh --dev       # hot-reload em ./app
./scripts/docker-up.sh             # sobe sem rebuild
./scripts/docker-up.sh --build       # rebuild + sobe
./scripts/docker-logs.sh

# Testes
pytest tests/ -v --cov=app --cov-report=term-missing
```

## Referências

- Detalhes de convenções, dependências e gotchas: [reference.md](reference.md)
- Fluxo MVP original: `docs/workflow.md`
- Arquitetura: `docs/architecture.md` · Decisões de fluxo: `docs/flow-decisions.md`
- Estado das fases e decisões: `build_state.json`

