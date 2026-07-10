# RAG + YOLO + STRIDE — Otimização custo/precisão

Documento de pesquisa para agentes e experimentos no ArchGuard-AI. Descreve o estado atual do pipeline, estratégias de retrieval, rubrica de criticidade e critérios de aceite.

## 1. Estado atual (baseline e melhorias implementadas)

### Fluxo

```
Diagrama → YOLO (ONNX) → [fallback LLM vision] → RAG multi-query → STRIDE (LLM) → StrideReport
```

### Limitações conhecidas

| Área | Limitação |
|------|-----------|
| RAG | Não usa pixels da imagem no Chroma (sem Vision-RAG nesta fase) |
| RAG | Query enriquecida usa tipos, nomes, confiança YOLO e heurística de trust boundary — não bbox/crop |
| YOLO | Modelo `archguard-v1.onnx` fixo; alguns diagramas reais retornam 0 detecções |
| STRIDE / criticidade | `overall_risk_score` híbrido via `risk_rubric.py` + `CriticalityAgent`; `stride_llm_score` preservado em `RiskAssessment` |

### Melhorias ativas (Entrega 3 + RAG fingerprint)

- **Collections por fingerprint** — uma collection Chroma por embedding: `{provider}__{modelo}` (ex. `openai__text-embedding-3-small`); ver `collection_name_for_embedding()` em `app/core/rag_store.py`
- `build_rag_queries()` — query global + uma por `ComponentType` + opcional `trust_boundary`
- `RagQueryAgent` — normaliza labels para `per_type:*` ou faz fallback para `build_rag_queries()`
- `RagStore.query_multi()` — dedupe, filtro `RAG_MIN_RELEVANCE`, quota `RAG_CHUNKS_PER_TYPE`, cap `RAG_MAX_CHUNKS` (default 12)
- Metadata enriquecida na ingestão: `primary_domain`, `stride_categories`, `component_types`, `doc_id`
- Filtro Chroma opcional `primary_domain` em queries `per_type:*`
- Chunks no prompt STRIDE com prefixo `[chunk_id | domain | stride | rel=…]`

### Observabilidade (Docker)

```bash
docker compose logs -f app | grep pipeline_complete
docker compose logs app 2>&1 | grep rag_queries_built
docker compose logs app 2>&1 | grep -E 'rag_chunks_retrieved|rag_context_injected'
# Com LOG_FORMAT=json:
docker compose logs app 2>&1 | jq 'select(.event == "rag_queries_built") | .queries'
```

---

## 2. Matriz de estratégias (custo × precisão × latência)

| Estratégia | Custo LLM | Custo embed | Precisão esperada | Latência | Status |
|------------|-----------|-------------|-------------------|----------|--------|
| A — Query única por tipos | 0 | 1× | Baixa-média | Baixa | baseline (substituída) |
| B — Query enriquecida (YOLO + nomes + STRIDE por tipo) | 0 | 1× | Média | Baixa | **implementado** |
| C — Multi-query + merge/dedupe | 0 | N× tipos | Média-alta | Média | **implementado** |
| D — HyDE (LLM gera query hipotética) | +1 call | 1× | Média-alta | Média | pesquisa |
| E — Vision-RAG (crop bbox / CLIP) | 0–1 | alto | Alta | Alta | futuro |
| F — Metadata filter Chroma (`tipo` nos chunks) | 0 | 1× | Média | Baixa | pesquisa |

---

## 3. Rubrica de criticidade (métricas mensuráveis)

### Detecção (YOLO / hybrid)

| Métrica | Fonte | Meta sugerida |
|---------|-------|---------------|
| `yolo_avg_conf` | fase `detection` no trace | ≥ 0.55 em diagramas com ícones treinados |
| Taxa fallback LLM | `needs_fallback == true` | documentar por corpus `samples/diagrams/` |
| Cobertura de classes | contagem por `class` em `yolo_detections` | 6 buckets STRIDE cobertos quando diagrama é completo |

### RAG

| Métrica | Fórmula / origem | Meta sugerida |
|---------|------------------|---------------|
| `relevance_score` | `max(0, 1 - distance)` (cosine Chroma) | por chunk no log |
| `avg_relevance` | média dos chunks no prompt | ≥ 0.65 |
| `chunks_filtered_out` | abaixo de `RAG_MIN_RELEVANCE` ou cap | monitorar; 0% análises sem chunk STRIDE relevante |
| Chamadas embed | `len(queries)` por análise | ≤ 2 batches médios (global + tipos); cap via env |

### STRIDE (relatório)

| Métrica | Campo | Uso |
|---------|-------|-----|
| Distribuição severidade | `vuln_count_by_severity` no trace | alinhar com `overall_risk_score` |
| Matriz STRIDE | `stride_matrix` | completeness por categoria |
| Criticidade | `severity_weight`, `risk_band` | priorização |
| Alinhamento chunk→vuln | — | **futuro** (avaliação manual ou LLM-judge) |

### Custo por análise

| Recurso | Típico |
|---------|--------|
| Chamadas LLM | 1–3 (detecção fallback + STRIDE; +1 se improved SVG) |
| Chamadas embed | `len(build_rag_queries)` |

Referência empírica STRIDE: [`RAG/12-domain-adapted-llm-stride-empirical-arxiv-2605.10808.md`](../RAG/12-domain-adapted-llm-stride-empirical-arxiv-2605.10808.md) — accuracy e completeness em threat modeling com LLM.

---

## 4. Experimentos sugeridos

### E1 — Baseline vs multi-query (A vs C)

1. Rodar `samples/diagrams/*.png` com `LOG_FORMAT=json`.
2. Extrair `avg_relevance`, `chunks_in_prompt`, `queries` por `analysis_id`.
3. Comparar distribuição de categorias STRIDE no relatório.

### E2 — Sensibilidade `RAG_MIN_RELEVANCE`

Variar `0.25`, `0.35`, `0.50` e medir:
- `chunks_filtered_out`
- tamanho médio do prompt STRIDE
- regressões (análises sem contexto RAG)

### E3 — YOLO coverage

Usar `jupyter/yolo-inference.ipynb` + logs `detection.yolo_detections`:
- diagramas com 0 detecções vs fallback
- correlacionar `yolo_avg_conf` com qualidade do RAG (nomes na query per-type)

### E4 — HyDE (estratégia D)

Prototipar: LLM gera 1 parágrafo hipotético de vulnerabilidade → única query embed.
Medir `avg_relevance` vs multi-query atual (+1 custo LLM).

### E5 — Metadata filter (estratégia F)

Se chunks RAG tiverem `metadata.tipo` alinhado a `ComponentType`, filtrar no Chroma antes do merge.

---

## 5. Critérios de aceite (pipeline RAG enriquecido)

- [ ] `avg_relevance` ≥ 0.65 na maioria das análises com corpus indexado
- [ ] 0% análises com `chunks_in_prompt == 0` quando Chroma tem conteúdo STRIDE
- [ ] ≤ 2 embed batches médios por análise típica (3–5 tipos detectados)
- [ ] Logs Docker mostram texto integral de cada query (`rag_queries_built`)
- [ ] Cada chunk logado indica `query_label` e `text_preview`
- [ ] `pipeline_complete` inclui timings por fase e métricas de relatório

---

## 6. Fora de escopo (registrado)

- Vision-RAG / embedding multimodal da imagem inteira
- UI Streamlit para trace
- Retreino YOLO (`models/archguard-v1.onnx`)
- Rubrica híbrida implementada em `app/core/risk_rubric.py` (`RISK_BLEND_MODE`, default `hybrid`)

---

## 7. Variáveis de ambiente

| Variável | Default | Descrição |
|----------|---------|-----------|
| `LOG_FORMAT` | `text` | `json` para logs estruturados no Docker |
| `RAG_MIN_RELEVANCE` | `0.35` | Mínimo `relevance_score` para entrar no prompt |
| `RAG_MAX_CHUNKS` | `12` | Máximo de chunks após dedupe multi-query |
| `RAG_CHUNKS_PER_TYPE` | `2` | Quota por label `per_type:*` antes do cap global |
| `rag_top_k` (UI) | `5` | `k_per_query` em `query_multi` |


## Pipeline multi-agente (2026-07)

- `detection_fusion.py`: YOLO locked + vision complementar
- Agentes LangChain: RAG query, STRIDE, criticality, hardened Mermaid
- `AGENTS_ENABLED=false` nos testes para fallbacks determinísticos
