# Decisões de fluxo — ArchGuard-AI

Registro das decisões de **orquestração e comportamento** do sistema. Para mapa de módulos e diagramas, ver [architecture.md](./architecture.md).

---

## 1. Escopo do produto

| Decisão | Motivo |
|---------|--------|
| Analisar **somente diagramas de arquitetura** | Evitar scope creep para code review; foco em threat modeling STRIDE de infraestrutura |
| Classes YOLO **cloud-agnósticas** (6 tipos genéricos) | Um modelo serve AWS, Azure, GCP e diagramas híbridos |
| Contramedidas genéricas com equivalentes AWS/Azure quando couber | Relatório útil sem lock-in de cloud |

---

## 2. Separação de camadas

```
UI (page_analyze)  →  stride_engine.run_pipeline()  →  StrideReport
                              ↑ LLMProvider injetado
                              ↑ RagStore opcional
notify_report()  ←  chamado na UI, NÃO no engine
exportadores     ←  chamados na UI / page_reports
```

| Regra | Detalhe |
|-------|---------|
| `stride_engine` é **puro** | Entrada: bytes do diagrama + provider; saída: `StrideReport`. Sem ntfy, sem export, sem I/O de sidebar |
| SDKs de LLM **só** em `app/llm/providers/` | Resto do código recebe `LLMProvider` por injeção |
| Contratos em `schemas.py` | Sem `dict` solto entre módulos do core |
| Side-effects na UI | Notificações, downloads, estado Streamlit (`st.session_state`) |

---

## 3. Fluxo da interface (Streamlit)

Ordem obrigatória para o usuário:

```
Base RAG  →  Ingerir corpus  →  Analisar  →  Dashboard / Relatórios
```

| Decisão | Motivo |
|---------|--------|
| Aba **Base RAG** antes de **Analisar** | Garantir que a collection Chroma do embedding ativo existe; evita análise STRIDE sem contexto recuperável |
| Sidebar só para **configuração** | Abas principais para fluxo de trabalho; modais para credenciais e modelos por provider |
| RAG **sempre consultado** na análise (sem toggle) | Consistência; falha de RAG degrada para contexto vazio, não cancela |
| Credenciais em modais separados LLM vs embedding | Provider de chat/visão pode diferir do provider de embedding (ex. Claude + OpenAI embeddings) |

---

## 4. Pipeline de detecção (YOLO + Vision)

Evolução em relação ao MVP (`docs/workflow.md`):

| Antes (MVP) | Agora |
|-------------|-------|
| Média de confiança YOLO → fallback total para Vision | **YOLO primeiro**; LLM Vision **complementa** tipos faltantes |
| Três modos rígidos (YOLO / híbrido / LLM) | `detection_fusion.py` com `DetectionFusionMeta` (modo, tipos cobertos, confiança combinada) |
| — | `YOLO_LOCK_THRESHOLD`: detecções muito confiantes ficam **locked** e não são sobrescritas pelo complemento |

**Regra:** nunca retreinar `models/archguard-v1.onnx` — melhorias vão na fusão e nos prompts, não no peso do modelo.

---

## 5. Pipeline STRIDE e agentes

| Etapa | Implementação | Fallback se `AGENTS_ENABLED=false` |
|-------|---------------|-------------------------------------|
| Queries RAG | `RagQueryAgent` | Queries determinísticas em `rag_store` |
| Análise STRIDE | `StrideAnalysisAgent` | `provider.chat()` direto com prompts em `prompts.py` |
| Criticidade | `CriticalityAgent` | Usa `critical_findings` / `priority_actions` do JSON STRIDE |
| Mermaid hardened | `HardenedDiagramAgent` | `generate_hardened_mermaid_dfd()` determinístico |

**Parsing tolerante:** categorias STRIDE inválidas são ignoradas; severidade inválida vira `MEDIUM`; countermeasures curtas recebem fillers até o mínimo do schema; JSON imperfeito passa por `_extract_json` em duas passadas (strict + `raw_decode`).

**Idioma:** todo texto livre gerado pelo LLM em **pt-BR**; enums e chaves JSON permanecem em inglês (contrato programático).

---

## 6. RAG e ChromaDB

| Decisão | Motivo |
|---------|--------|
| Collection por **fingerprint** `{provider}__{model}` | Trocar embedding não mistura vetores incompatíveis |
| Ingestão **idempotente** (upsert por chunk id) | Reingerir não duplica |
| `query_multi` com quota `per_type:*` | Cobertura equilibrada das 6 categorias STRIDE no contexto |
| `RAG_MIN_RELEVANCE` filtra chunks fracos | Reduz ruído no prompt STRIDE |
| Chroma server **pinado** na mesma versão do cliente Python | Evita HTTP 410 / incompatibilidade API v1 vs v2 |

**Migração:** ao subir versão do Chroma, pode ser necessário reingerir; volume Docker `chromadb_data` persiste entre restarts.

---

## 7. Pontuação de risco

Modo configurável via `RISK_BLEND_MODE`:

| Modo | Comportamento |
|------|---------------|
| `hybrid` (padrão) | Combina rubrica determinística + score do LLM STRIDE + refinamento do CriticalityAgent |
| `rubric_only` | Só sub-scores da rubrica (`detection_quality`, `rag_quality`, `vuln_severity`, etc.) |
| `llm_stride` | Prioriza o score declarado pelo LLM na análise STRIDE |
| `agent_only` | Prioriza saída do CriticalityAgent |

Sub-scores e pesos documentados em `app/core/risk_rubric.py`. Resultado final em `StrideReport.risk_assessment`.

---

## 8. Credenciais e segredos

Ordem universal (`app/secrets/resolver.py`):

```
Vault (path archguard/<provider>)  →  manual (sessão UI)  →  env (.env)
```

| Decisão | Motivo |
|---------|--------|
| Vault local no docker-compose | Dev sem gravar keys no repositório; seed opcional via `scripts/vault-seed.sh` |
| `.env` no `.gitignore` | Nunca commitar credenciais reais |
| `.env.example` só com placeholders | Documentação segura para onboarding |
| Testes mockam Vault | Ambiente com Vault dev ativo não deve alterar resultado dos unit tests |

---

## 9. Etapas opcionais (fora do pipeline)

| Feature | Onde roda | Por quê fora do `run_pipeline` |
|---------|-----------|----------------------------------|
| Diagrama SVG hardened | `generate_improved_diagram_svg()` | Custo extra de tokens; checkbox opt-in |
| Mermaid hardened | `generate_improved_mermaid_diagram()` | Pode falhar sem invalidar o relatório principal |
| Notificações ntfy | `notify_report()` em `page_analyze` | Side-effect de rede; falha silenciosa via `_safe_publish` |

---

## 10. Exportação e notificações

| Decisão | Detalhe |
|---------|---------|
| Três formatos: PDF, JSON, Markdown | JSON = `StrideReport.model_dump_json`; PDF escapa HTML em textos LLM (`_escape`) |
| ntfy: três modos | `always`, `all` (todas as ameaças), `critical_high_only` |
| Falha ntfy nunca quebra análise | `try/except` amplo no cliente |

---

## 11. Docker e desenvolvimento

| Decisão | Motivo |
|---------|--------|
| `docker-up.sh` sempre com `-d` | Evita bug `watch_events` do docker-compose v1 |
| `--dev` monta `./app` | Hot-reload sem rebuild por mudança de `.py` |
| BuildKit (`DOCKER_BUILDKIT=1`) | Cache de apt/pip em rebuilds |
| `APP_ENV=local` vs `dev` | Controla nível de log padrão (DEBUG vs INFO) |

---

## 12. Escopo futuro (não implementado)

Ideias registradas para evolução pós-entrega — **fora do fluxo atual**:

- Geração automática de testes **Gherkin/BDD** a partir do relatório STRIDE
- Mapeamento de **custo estimado** de mitigação por cloud (RAG de pricing ou agente com busca web)
- Reference cards STRIDE adicionais além do corpus `RAG/*.md`

---

## Referências

- [architecture.md](./architecture.md) — módulos, diagramas e infra
- [workflow.md](./workflow.md) — guia passo a passo do MVP original (histórico)
- [build_state.json](../build_state.json) — changelog técnico detalhado por fase
