"""Page: RAG knowledge base — embedding config and ingestion."""
from __future__ import annotations

import os
from pathlib import Path

import streamlit as st

from ..core.rag_ingest import run_rag_ingest
from ..core.rag_store import SUPPORTED_RAG_EXTENSIONS, RagStoreError
from ..llm.model_catalog import EMBEDDING_PROVIDER_CHOICES, EMBEDDING_PROVIDER_LABELS
from .dialog_utils import dismiss_embedding_dialog
from .embedding_dialog import (
    ensure_embedding_model_default,
    open_embedding_dialog,
    read_embedding_config,
)
from .provider_config_common import (
    get_vault_cloud_presence,
    render_credential_status,
    sync_embedding_provider_label_from_vault,
)
from .rag_status import get_rag_status_summary
from .sidebar import SidebarConfig

_EMB_LABEL_TO_PROVIDER = {v: k for k, v in EMBEDDING_PROVIDER_LABELS.items()}


def _count_rag_source_docs(source: str) -> int:
    path = Path(source)
    if not path.is_dir():
        return 0
    return len(
        [
            f
            for f in path.iterdir()
            if f.is_file()
            and f.suffix.lower() in SUPPORTED_RAG_EXTENSIONS
            and f.name.lower() != "readme.md"
        ]
    )


def _current_embedding_provider() -> str:
    label = st.session_state.get(
        "rag_embedding_provider_label",
        EMBEDDING_PROVIDER_LABELS["local"],
    )
    return _EMB_LABEL_TO_PROVIDER.get(label, "local")


def _on_embedding_provider_changed() -> None:
    dismiss_embedding_dialog()


def _render_ingest_setup(config: SidebarConfig) -> None:
    """Embedding provider selection, credentials, index status, and ingest button."""
    emb_labels = [EMBEDDING_PROVIDER_LABELS[name] for name in EMBEDDING_PROVIDER_CHOICES]

    st.selectbox(
        "Provedor de embeddings",
        emb_labels,
        key="rag_embedding_provider_label",
        on_change=_on_embedding_provider_changed,
    )
    emb_provider = _current_embedding_provider()
    ensure_embedding_model_default(emb_provider)

    vault_cloud = [p for p, ok in get_vault_cloud_presence().items() if ok]
    if emb_provider == "local" and vault_cloud:
        names = ", ".join(vault_cloud)
        st.caption(
            f"Credencial(is) no Vault: **{names}** — embeddings na nuvem usam apenas **OpenAI**; "
            "os demais providers Vault são para o LLM (STRIDE)."
        )

    if st.button("Configurar Embeddings", key="rag_open_embedding_dialog", use_container_width=True):
        open_embedding_dialog(emb_provider)

    emb_cfg = read_embedding_config(emb_provider)
    st.info(f"Modelo selecionado: `{emb_cfg['embedding_model']}`")
    render_credential_status(kind="embedding", provider=emb_provider)

    status = get_rag_status_summary(emb_provider, emb_cfg["embedding_model"])
    st.subheader("Status do índice")
    if status["connected"]:
        st.write(f"**Collection:** `{status['collection_name']}`")
        st.write(f"**ChromaDB:** conectado — {status['chunk_count']} chunk(s) na coleção")
        if status["indexed_provider"]:
            st.write(
                f"**Indexado com:** `{status['indexed_provider']}` / `{status['indexed_model']}`"
            )
        if status["matches_config"] and status["chunk_count"] > 0:
            st.success("Índice alinhado com a configuração atual.")
        else:
            st.warning("Índice ausente ou diferente do embedding configurado — ingira novamente.")
        if status.get("other_collections"):
            with st.expander("Outras collections RAG no Chroma"):
                for name in status["other_collections"]:
                    st.code(name)
    else:
        st.error(f"ChromaDB: {status['message']}")

    source = os.environ.get("RAG_SOURCE", "RAG")
    doc_count = _count_rag_source_docs(source)
    st.caption(
        f"Corpus: `{source}` ({doc_count} arquivo(s) .md/.xlsx/.xls, exceto README.md)"
    )

    if st.button("Ingerir base RAG", type="primary", key="rag_ingest_button"):
        with st.spinner("Ingerindo artigos no ChromaDB (pode demorar na primeira vez)..."):
            try:
                result = run_rag_ingest(emb_cfg=emb_cfg)
                if result.skipped:
                    st.session_state["rag_ingest_last"] = {
                        "ok": True,
                        "skipped": True,
                        "message": (
                            f"Índice já existe para `{result.fingerprint}` "
                            f"({result.total_chunks} chunk(s))."
                        ),
                    }
                    st.info(
                        f"Índice já existe na collection `{result.collection_name}` — "
                        f"nenhuma reingestão necessária ({result.total_chunks} chunk(s), "
                        f"`{result.fingerprint}`)."
                    )
                else:
                    msg = (
                        f"Ingestão concluída: {result.doc_count} documento(s) → "
                        f"{result.chunk_count} chunk(s); collection `{result.collection_name}`: "
                        f"{result.total_chunks} chunk(s) (`{result.fingerprint}`)."
                    )
                    st.session_state["rag_ingest_last"] = {
                        "ok": True,
                        "skipped": False,
                        "message": msg,
                    }
                    st.success(msg)
            except (RagStoreError, ValueError) as exc:
                st.session_state["rag_ingest_last"] = {"ok": False, "message": str(exc)}
                st.error(str(exc))


def render(config: SidebarConfig) -> None:
    """RAG setup until indexed; then diagram upload on the same page."""
    rag_ok, rag_msg = config.rag_ready()

    if rag_ok:
        st.header("Base de conhecimento RAG")
        st.success(rag_msg)
        st.info(
            "A base STRIDE está indexada. Vá para a aba **Analisar** para enviar um diagrama "
            "e executar a modelagem de ameaças."
        )

        with st.expander("Reconfigurar embeddings / reingirir", expanded=False):
            _render_ingest_setup(config)
        return

    st.header("Base de conhecimento RAG")
    st.caption(
        "Configure o modelo de embeddings e ingira os artigos STRIDE no ChromaDB. "
        "Este passo é obrigatório antes de usar **Analisar**."
    )
    _render_ingest_setup(config)
