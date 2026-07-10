# 🛡️ ArchGuard-AI

**Threat Modeling STRIDE via IA — Detecção de Diagramas + Multi-LLM + RAG + Alertas**

> FIAP Software Security Hackathon — Fase 5 | v2.0.0

ArchGuard-AI é uma aplicação Streamlit que interpreta **diagramas de arquitetura de software**
(PNG/JPG/SVG/XML) e gera automaticamente uma **modelagem de ameaças STRIDE** completa: componentes
detectados, fronteiras de confiança, ameaças por categoria, contramedidas, plano de ação priorizado e
relatórios exportáveis (PDF/JSON/Markdown), com alertas opcionais via [ntfy.sh](https://ntfy.sh).

> ⚠️ **Escopo estrito:** esta ferramenta analisa exclusivamente **diagramas de arquitetura** (imagens ou
> XML de ferramentas como draw.io/diagrams.net). Ela **nunca** analisa ou gera código-fonte de sistemas.

---

## ✨ Funcionalidades

- **Detecção visual híbrida**: um modelo YOLOv8 (ONNX Runtime) treinado em 6 classes de componentes de
  arquitetura (`actor, gateway, compute, database, storage, message_bus`) detecta componentes no diagrama;
  se a confiança for baixa ou nada for detectado, o pipeline recorre automaticamente a um LLM com visão
  computacional (fallback/híbrido).
- **Multi-LLM**: ChatGPT (OpenAI), Claude (Anthropic), AWS Bedrock, Ollama e LM Studio (locais) —
  todos por trás de uma única interface (`LLMProvider`), trocáveis a qualquer momento pela sidebar.
- **RAG (ChromaDB)**: a análise STRIDE é enriquecida com uma base de conhecimento de 12 artigos técnicos
  sobre STRIDE (ver `RAG/*.md`), recuperados por similaridade semântica a cada análise.
- **Relatórios multi-formato**: exportação em PDF (capa colorida por nível de risco), JSON (schema
  Pydantic completo) e Markdown.
- **Alertas ntfy.sh**: notificação de resumo ao concluir toda análise, e alerta adicional (prioridade
  alta/urgente) quando há achados Critical/High.
- **Diagrama aprimorado (SVG)**: opcionalmente, a IA pode gerar uma versão endurecida (hardened) do
  diagrama original — em SVG leve e autocontido — mostrando visualmente as contramedidas recomendadas
  (WAF, MFA, criptografia/KMS, segmentação de rede, etc.), para comparação lado a lado.
- **Dashboard**: gráficos Plotly (gauge de risco, distribuição por categoria STRIDE, severidade, heatmap
  componente × categoria).

---

## 🏗️ Arquitetura

```mermaid
flowchart TB
    subgraph UI["Streamlit UI (app/ui)"]
        A[Upload Diagrama] --> B{Sidebar Config}
        B --> C[Página Analisar]
        C --> D[Página Dashboard]
        C --> E[Página Relatórios]
    end

    subgraph CORE["app/core — STRIDE Engine"]
        F[image_loader<br/>PNG/JPG/SVG/XML] --> G[vision_detector<br/>YOLOv8 ONNX]
        G -->|confiança baixa<br/>ou 0 detecções| H[LLM Vision Fallback]
        G -->|confiante| I[stride_engine<br/>run_pipeline]
        H --> I
        I --> J[rag_store<br/>ChromaDB query]
        I --> K[mermaid_generator]
        J --> L[StrideReport<br/>Pydantic]
        K --> L
    end

    subgraph LLM["app/llm — Multi-LLM Strategy"]
        M[OpenAI]
        N[Anthropic]
        O[Bedrock]
        P[Ollama]
        P2[LM Studio]
    end

    subgraph EXT["Externos"]
        Q[(ChromaDB)]
        R[ntfy.sh]
    end

    C --> F
    I -. chat/vision/embeddings .-> LLM
    J <--> Q
    L --> S[exporters<br/>PDF/JSON/Markdown]
    L --> T[notifications<br/>ntfy_client]
    T --> R
    S --> E
    L --> D
```

---

## 📁 Estrutura de pastas

```
ArchGuard-AI/
├── app/
│   ├── main.py                    # Entrypoint Streamlit (roteamento de páginas)
│   ├── ui/                        # theme, sidebar, páginas (Analisar/Dashboard/Relatórios)
│   ├── core/                      # schemas, image_loader, vision_detector, stride_engine,
│   │                              # mermaid_generator, rag_store, prompts
│   ├── llm/                       # LLMProvider (ABC) + factory + providers/ (openai, anthropic,
│   │                              # bedrock, ollama, lmstudio)
│   ├── exporters/                 # pdf_exporter, json_exporter, markdown_exporter (+ templates/)
│   └── notifications/             # ntfy_client
├── models/archguard-v1.onnx       # modelo YOLOv8n treinado (6 classes) — não retreinar
├── RAG/*.md                       # 12 artigos de conhecimento STRIDE (corpus do ChromaDB)
├── jupyter/                       # notebooks originais (dataset builder + treino YOLO + RAG) — referência
├── tests/                         # pytest (conftest.py + tests/unit/*)
├── docker-compose.yml             # chromadb + app (Streamlit)
├── Dockerfile
├── requirements.txt
├── .env.example
└── build_state.json               # estado de execução das 11 fases do projeto
```

---

## 🚀 Como rodar

### Opção A — Docker (recomendado)

Use os scripts do projeto — **sempre em background** (`-d`), evitando o bug `watch_events` do `docker-compose` v1:

```bash
chmod +x scripts/*.sh scripts/lib/*.sh   # só na primeira vez

./scripts/docker-build.sh    # primeira vez (ou após mudar requirements/Dockerfile)
./scripts/docker-up.sh --dev # desenvolvimento: hot-reload em ./app (sem rebuild a cada up)
./scripts/docker-up.sh       # sobe sem rebuild (rápido, usa imagem já construída)
./scripts/docker-logs.sh     # acompanha logs (Ctrl+C só sai dos logs)
./scripts/docker-down.sh     # para tudo
```

Atalhos via Makefile: `make build`, `make up-dev`, `make up`, `make logs`, `make down`, `make ps`.

> **Não use** `docker-compose up` sem `-d` — o compose v1 antigo pode disparar `KeyError: 'id'` na thread `watch_events` (ruído interno do compose, não do app).

**Hot-reload:** `./scripts/docker-up.sh --dev` monta `./app` no container; ao salvar um `.py`, o Streamlit recarrega sozinho. Mudanças em `requirements.txt` exigem `./scripts/docker-up.sh --build` (ou `make up-build`).

Build separado (após mudar dependências ou Dockerfile):

```bash
./scripts/docker-up.sh --build
# ou: ./scripts/docker-build.sh
```

Acesse **http://localhost:8501**. Fluxo na UI:

1. **Base RAG** (primeira tela) — configure embedding e clique em **Ingerir base RAG**
2. **Analisar** — só liberado após ingestão com o mesmo modelo configurado
3. Sidebar — **Provedor LLM** + **Configurar LLM** (inalterado)

Para Ollama/LM Studio no host (fora do container), use `http://host.docker.internal:11434` ou `:1234` no modal de configuração.

Para parar tudo: `docker-compose down` (use `-v` para também apagar os volumes/dados persistidos).

### Opção B — Local (sem Docker)

Requer Python 3.11/3.12 (numpy==1.26.4/onnxruntime==1.19.2 não têm wheel para 3.13+).

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
streamlit run app/main.py
```

ChromaDB e (opcionalmente) Ollama precisam estar rodando separadamente (localmente ou via
`docker compose up -d chromadb`).

### Ingerindo a base RAG

Página **Base RAG** → configurar embedding → **Ingerir base RAG**.

O processo é idempotente — reexecutar não duplica chunks (upsert por id determinístico). Se mudar o modelo de embedding, reingira pela UI.

---

## 🔑 Trocando de provedor LLM

Todo o acesso a LLMs passa pela interface `LLMProvider` (`app/llm/base.py`) — nunca há acoplamento direto a
um SDK fora de `app/llm/providers/`. A troca é feita **na sidebar da aplicação**, sem precisar editar código:

| Provider | Requer API key? | Observações |
|---|---|---|
| **ChatGPT (OpenAI)** | Sim | Texto: `gpt-4o-mini`; Visão: `gpt-4o`; Embeddings: `text-embedding-3-small` |
| **Claude (Anthropic)** | Sim | Modelo selecionável na sidebar; embeddings → fallback local (`sentence-transformers`) |
| **AWS Bedrock** | Sim (Bedrock token) | Região padrão `us-east-1`; Converse API via `boto3`; embeddings → fallback local |
| **Ollama (local)** | Não | Host no modal **Configurar LLM**; visão usa o mesmo modelo selecionado |
| **LM Studio (local)** | Opcional | OpenAI-compatible; host e API key no modal **Configurar LLM** |

**Credenciais:** **Vault** (dentro do modal do provider cloud) + chave de sessão ou `.env`. Paths: `archguard/openai`, `archguard/bedrock`, etc.

**Modelos:** um selectbox **Modelo** por provider no modal **Configurar LLM** (usado para chat e visão). **Embeddings (RAG):** dropdown separado (`local`, `openai`, `ollama`, `lmstudio`) + modal **Configurar Embeddings**.

**RAG:** sempre consultado automaticamente (ChromaDB via `CHROMA_HOST`/`CHROMA_PORT` no `.env` ou docker-compose). Ingestão pela página **Base RAG**.

Chaves manuais na sidebar **nunca são gravadas em disco** — só na sessão Streamlit. Chaves no Vault ficam no container Vault local.

---

## 🔔 Configurando notificações (ntfy.sh)

Na sidebar, seção "Notificações": habilite o toggle, informe um tópico (ex. `meu-topico-privado-123`) e
escolha o modo:
- **Sempre (resumo + alertas Critical/High)**: um resumo é enviado ao final de toda análise, mais um
  alerta adicional apenas quando há achados Critical/High.
- **Notificar tudo (resumo + todas as ameaças)**: além do resumo, envia um alerta listando **todas** as
  ameaças encontradas, de qualquer severidade (Critical até Informational) — útil para quem quer
  visibilidade completa de cada análise, não só dos achados mais graves.
- **Apenas Critical/High**: pula o resumo e só dispara o alerta adicional quando há achados de alta
  severidade.

Por padrão usa o serviço público `https://ntfy.sh` (basta instalar o app/inscrever-se no tópico escolhido
para receber); pode ser trocado por uma instância self-hosted via `NTFY_BASE_URL`.

---

## 🎨 Diagrama aprimorado (SVG) — comparação antes/depois

Na página "Analisar", antes de executar a análise, há um checkbox opcional: **"Também gerar um diagrama
aprimorado (SVG) com as melhorias recomendadas, para comparação"**. Se marcado, após a análise STRIDE
principal ser concluída com sucesso, uma chamada extra ao LLM ativo pede que ele redesenhe a arquitetura em
uma versão **endurecida (hardened)**, aplicando visualmente as contramedidas recomendadas (ex.: WAF na
frente de um gateway público, serviço de MFA, componente de criptografia/KMS junto a um data store,
segmentação de rede via novos agrupamentos de trust boundary, componente de logging/SIEM).

O resultado é um documento **SVG autocontido** (sem referências externas, leve para renderizar e baixar) —
por isso o formato escolhido: o próprio LLM consegue gerar o SVG como texto puro em uma chamada de chat
comum, sem precisar de um modelo de geração de imagem separado. O diagrama aprimorado é exibido logo abaixo
do diagrama Mermaid original (para comparação lado a lado) e pode ser baixado tanto na página "Analisar"
quanto na página "Relatórios".

Essa etapa é **opcional e separada** do pipeline principal: se falhar (ex.: o LLM não retornar um SVG
válido), apenas um aviso é exibido — o resultado da análise STRIDE principal não é afetado.

---

## 🧪 Testes

```powershell
$env:KMP_DUPLICATE_LIB_OK = "TRUE"   # reduz um falso-positivo de exit code no Windows (ver nota abaixo)
pytest tests/ -v --cov=app --cov-report=term-missing
```

Suite atual: **319 testes, 100% passando** (2 skips esperados/condicionais), cobertura ≥ 96% em
`app/core`, `app/llm`, `app/exporters` e `app/notifications` (as UIs em `app/ui` são verificadas via
`streamlit run` / Streamlit `AppTest` headless, não via pytest, seguindo a prática usual para código de
interface).

> **Nota (Windows):** `pytest` pode reportar um exit code não-zero mesmo com todos os testes passando,
> devido a um conflito nativo OpenMP/MKL durante o shutdown do interpretador (torch/sklearn/pyarrow via
> sentence-transformers). Sempre confie na linha de resumo do próprio pytest ("N passed"). Não ocorre no
> ambiente Docker/Linux.

---

## ⚙️ Variáveis de ambiente

Ver `.env.example` para a lista completa e comentada. Nenhuma é obrigatória para abrir a aplicação — todas
as chaves de API e configurações de conexão podem ser informadas diretamente na sidebar da UI. As variáveis
de ambiente servem apenas como *defaults* opcionais para desenvolvimento local.

---

## 🚧 Limitações conhecidas

- Suporte a XML (draw.io/diagrams.net) é **parcial**: extrai rótulos textuais de `mxCell` como contexto
  adicional, mas não substitui a análise visual quando há uma imagem renderizável disponível.
- SVG requer a biblioteca nativa `libcairo2` (já incluída na imagem Docker; em ambiente Windows local sem
  Cairo instalado, o carregamento de SVG é desabilitado com um erro claro em vez de falhar silenciosamente).
- Visão computacional via Ollama só funciona se o modelo local escolhido for multimodal (ex. `llava`,
  `llama3.2-vision`); modelos somente-texto (ex. `llama3.1`) funcionam normalmente para a etapa de análise
  STRIDE (texto), mas não para a detecção de componentes por imagem.

---

## 📄 Licença

Distribuído sob a licença MIT — ver [`LICENSE`](./LICENSE). Projeto acadêmico desenvolvido para o
FIAP Software Security Hackathon (Fase 5).
