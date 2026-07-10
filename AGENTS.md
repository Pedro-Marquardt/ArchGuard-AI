# ArchGuard-AI — Instruções para Agentes

Este repositório usa configuração Cursor em `.cursor/` para guiar o desenvolvimento.

## Início rápido

1. Ler `README.md`, `docs/architecture.md` e `docs/flow-decisions.md` para entender o pipeline.
2. Consultar `build_state.json` para decisões arquiteturais e gotchas conhecidos.
3. Seguir a skill **archguard-development** em `.cursor/skills/archguard-development/SKILL.md`.

## Pipeline (resumo)

```
Diagrama → YOLO (ONNX) → [fallback LLM vision] → RAG (ChromaDB) → STRIDE (LLM) → StrideReport → Export/UI
```

Fluxo UI: **Base RAG** (embedding + ingestão) → **Analisar** (LLM na sidebar) → **Dashboard** / **Execuções** (histórico persistido).

## Regras Cursor (`.cursor/rules/`)

| Regra | Escopo |
|-------|--------|
| `archguard-project.mdc` | Sempre ativa — contexto global |
| `python-app.mdc` | `app/**/*.py` |
| `pytest.mdc` | `tests/**/*.py` |
| `llm-providers.mdc` | `app/llm/**/*.py` |

## Comandos

```bash
streamlit run app/main.py
./scripts/docker-build.sh            # primeira vez / após requirements
./scripts/docker-up.sh --dev         # hot-reload em ./app
./scripts/docker-up.sh             # sobe sem rebuild
./scripts/docker-logs.sh             # logs simples
pytest tests/ -v --cov=app --cov-report=term-missing
```

## O que nunca fazer

- Analisar ou gerar código-fonte de sistemas (escopo = diagramas de arquitetura).
- Importar SDKs de LLM fora de `app/llm/providers/`.
- Colocar lógica de notificação ou export dentro de `stride_engine`.
- Retreinar o modelo YOLO (`models/archguard-v1.onnx`).
- Gravar API keys em disco, logs ou repositório.
- Rodar `docker-compose up` sem `-d` (bug `watch_events` no compose v1) — use `./scripts/docker-up.sh` + `./scripts/docker-logs.sh`.
