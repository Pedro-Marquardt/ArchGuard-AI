"""ChromaDB-backed RAG store for the STRIDE knowledge base.

Production port of `jupyter/rag-injection.ipynb`. Chunking strategy is
reused as-is from the notebook: split each Markdown article by H2 section,
sub-split any H2 section larger than ``MAX_CHUNK_CHARS`` by H3, and extract
a metadata blockquote (``> **Campo:** Valor``) plus the H1 title.

Ingestion is idempotent: chunk ids are deterministic
(``doc_{prefix}_s{section}[_sub{n}]``), so re-running `ingest_markdown_files`
upserts in place and never duplicates entries.

Embeddings are provider-agnostic: any callable ``embed_fn(texts) -> vectors``
works, so the same store works whether embeddings come from OpenAI, a local
`sentence-transformers` model, or any other source. See
`embed_fn_from_provider` / `local_embedding_function` below.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Optional

import chromadb
from chromadb.config import Settings
from loguru import logger

DEFAULT_COLLECTION_NAME = "stride_kb"
DEFAULT_LOCAL_EMBEDDING_MODEL = "all-MiniLM-L6-v2"
MAX_CHUNK_CHARS = 6000
MIN_CHUNK_CHARS = 100

# A chunk of text in -> one embedding vector out, per input string.
EmbedFn = Callable[[list[str]], list[list[float]]]

_METADATA_LINE = re.compile(r"^>\s*\*\*(.+?)\*\*:?\s*(.*)$")
_METADATA_KEY_MAP = {
    "fonte": "fonte",
    "autores": "autores",
    "ano": "ano",
    "url": "url",
    "url cisa": "url",
    "categoria arxiv": "categoria_arxiv",
    "tipo": "tipo",
    "relevância para o projeto": "relevancia",
    "relevancia para o projeto": "relevancia",
    "publicações base": "publicacoes_base",
    "publicacoes base": "publicacoes_base",
}


class RagStoreError(Exception):
    """Raised for RAG store configuration/connection failures."""


def _extract_metadata(content: str) -> dict[str, str]:
    """Parse leading blockquote metadata lines (``> **Campo:** Valor``)."""
    metadata: dict[str, str] = {}
    for line in content.split("\n"):
        stripped = line.strip()
        if not stripped.startswith(">"):
            if metadata:
                # Metadata blockquote is contiguous at the top of the doc; stop once it ends.
                break
            continue
        match = _METADATA_LINE.match(stripped)
        if not match:
            continue
        key = match.group(1).strip().rstrip(":").lower()
        value = match.group(2).strip()
        normalized_key = _METADATA_KEY_MAP.get(key, re.sub(r"\s+", "_", key))
        if value:
            metadata[normalized_key] = value
    return metadata


def _extract_title(content: str) -> str:
    match = re.search(r"^#\s+(.+)$", content, flags=re.MULTILINE)
    return match.group(1).strip() if match else "Untitled"


def _split_by_headers(content: str, marker: str) -> list[tuple[str, str]]:
    """Split `content` into (heading_text, full_section_text) pairs on lines
    starting with `marker` (e.g. "## "), ignoring deeper headings (e.g. "### ")."""
    sections: list[tuple[str, str]] = []
    current_title = ""
    current_lines: list[str] = []
    started = False

    for line in content.split("\n"):
        is_marker_heading = line.startswith(marker) and not line[len(marker.rstrip()) :].startswith("#")
        if is_marker_heading:
            if started:
                sections.append((current_title, "\n".join(current_lines).strip()))
            current_title = line[len(marker.rstrip()) :].strip().lstrip("#").strip()
            current_lines = [line]
            started = True
        elif started:
            current_lines.append(line)
        # lines before the first heading of this level are discarded (frontmatter/H1/metadata)

    if started:
        sections.append((current_title, "\n".join(current_lines).strip()))
    return sections


def _strip_frontmatter_and_preamble(content: str) -> str:
    """Drop everything up to (and including) the first H2 marker's preceding text
    is handled by `_split_by_headers` itself; here we just remove a leading
    ``---`` YAML frontmatter block if present."""
    lines = content.split("\n")
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], start=1):
            if line.strip() == "---":
                return "\n".join(lines[i + 1 :]).strip()
    return content


def chunk_markdown_document(filepath: Path) -> list[dict]:
    """Chunk a single STRIDE knowledge-base Markdown file.

    Returns a list of dicts: ``{"id": str, "text": str, "metadata": dict}``.
    Deterministic ids make re-ingestion idempotent (upsert, not duplicate).
    """
    content = filepath.read_text(encoding="utf-8")
    metadata = _extract_metadata(content)
    title = _extract_title(content)
    body = _strip_frontmatter_and_preamble(content)
    h2_sections = _split_by_headers(body, "## ")

    doc_id = filepath.stem.split("-")[0]
    chunks: list[dict] = []
    section_idx = 0

    for section_title, section_content in h2_sections:
        if len(section_content.strip()) < MIN_CHUNK_CHARS:
            continue
        section_idx += 1

        if len(section_content) > MAX_CHUNK_CHARS:
            h3_sections = _split_by_headers(section_content, "### ")
            if not h3_sections:
                # No H3 sub-headings to split on even though it's long — keep as one chunk.
                h3_sections = [("", section_content)]
            for sub_idx, (sub_title, sub_content) in enumerate(h3_sections):
                if len(sub_content.strip()) < MIN_CHUNK_CHARS:
                    continue
                header = f"# {title}\n## {section_title}\n"
                if sub_title:
                    header += f"### {sub_title}\n"
                chunks.append(
                    {
                        "id": f"doc_{doc_id}_s{section_idx:02d}_sub{sub_idx:02d}",
                        "text": f"{header}\n{sub_content}",
                        "metadata": {
                            **metadata,
                            "source_file": filepath.name,
                            "title": title,
                            "section_title": section_title,
                            "subsection_title": sub_title,
                            "section_index": section_idx,
                        },
                    }
                )
        else:
            chunks.append(
                {
                    "id": f"doc_{doc_id}_s{section_idx:02d}",
                    "text": f"# {title}\n\n{section_content}",
                    "metadata": {
                        **metadata,
                        "source_file": filepath.name,
                        "title": title,
                        "section_title": section_title,
                        "subsection_title": "",
                        "section_index": section_idx,
                    },
                }
            )
    return chunks


def _sanitize_metadata(metadata: dict) -> dict:
    """ChromaDB metadata values must be str/int/float/bool (no None)."""
    return {k: ("" if v is None else v) for k, v in metadata.items()}


class RagStore:
    """Thin wrapper around a ChromaDB collection used as the STRIDE knowledge base."""

    def __init__(
        self,
        host: str = "localhost",
        port: int = 8000,
        token: Optional[str] = None,
        collection_name: str = DEFAULT_COLLECTION_NAME,
        client: Optional["chromadb.api.ClientAPI"] = None,
    ) -> None:
        self.collection_name = collection_name

        if client is not None:
            self.client = client
        else:
            clean_host = host.replace("http://", "").replace("https://", "").split("/")[0]
            settings = Settings()
            if token:
                settings = Settings(
                    chroma_client_auth_provider="chromadb.auth.token_authn.TokenAuthClientProvider",
                    chroma_client_auth_credentials=token,
                )
            try:
                self.client = chromadb.HttpClient(host=clean_host, port=port, settings=settings)
            except Exception as exc:  # pragma: no cover - network/env dependent
                raise RagStoreError(
                    f"Could not connect to ChromaDB at {clean_host}:{port}. Is it running? "
                    "(docker compose up -d chromadb)"
                ) from exc

        # embedding_function=None: we always supply pre-computed embeddings explicitly
        # (via embed_fn), so Chroma's own default embedder must never kick in.
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
            embedding_function=None,
        )

    @classmethod
    def in_memory(cls, collection_name: str = DEFAULT_COLLECTION_NAME) -> "RagStore":
        """Ephemeral, in-process ChromaDB — used by tests and quick local runs."""
        return cls(client=chromadb.EphemeralClient(), collection_name=collection_name)

    def count(self) -> int:
        return self.collection.count()

    def ingest_markdown_files(self, folder: str | Path, embed_fn: EmbedFn, batch_size: int = 32) -> int:
        """Chunk and upsert every ``*.md`` file in `folder` (except README.md).

        Idempotent: chunk ids are deterministic, so re-running this on the
        same corpus upserts (overwrites) rather than duplicating rows.
        Returns the total number of chunks upserted.
        """
        folder = Path(folder)
        if not folder.is_dir():
            raise RagStoreError(f"RAG source folder not found: {folder}")

        md_files = sorted(f for f in folder.glob("*.md") if f.name.lower() != "readme.md")
        all_chunks: list[dict] = []
        for md_file in md_files:
            file_chunks = chunk_markdown_document(md_file)
            all_chunks.extend(file_chunks)
            logger.info(f"Chunked '{md_file.name}' -> {len(file_chunks)} chunk(s).")

        for i in range(0, len(all_chunks), batch_size):
            batch = all_chunks[i : i + batch_size]
            embeddings = embed_fn([c["text"] for c in batch])
            self.collection.upsert(
                ids=[c["id"] for c in batch],
                documents=[c["text"] for c in batch],
                embeddings=embeddings,
                metadatas=[_sanitize_metadata(c["metadata"]) for c in batch],
            )

        logger.info(f"Upserted {len(all_chunks)} chunk(s) from {len(md_files)} file(s) into '{self.collection_name}'.")
        return len(all_chunks)

    def query(self, query_text: str, embed_fn: EmbedFn, k: int = 5) -> list[dict]:
        """Return the top-k most relevant chunks for `query_text`.

        Each result is a dict with keys: id, text, metadata, distance.
        """
        if self.count() == 0:
            return []

        query_embedding = embed_fn([query_text])[0]
        n_results = min(k, self.count())
        results = self.collection.query(query_embeddings=[query_embedding], n_results=n_results)

        ids = results.get("ids") or [[]]
        docs = results.get("documents") or [[]]
        metas = results.get("metadatas") or [[]]
        dists = results.get("distances") or [[]]

        out: list[dict] = []
        for doc_id, doc, meta, dist in zip(ids[0], docs[0], metas[0], dists[0]):
            out.append({"id": doc_id, "text": doc, "metadata": meta, "distance": dist})
        return out

    def query_texts(self, query_text: str, embed_fn: EmbedFn, k: int = 5) -> list[str]:
        """Convenience wrapper returning just the raw text chunks (no metadata)."""
        return [r["text"] for r in self.query(query_text, embed_fn, k=k)]


_LOCAL_MODEL_CACHE: dict = {}


def local_embedding_function(model_name: str = DEFAULT_LOCAL_EMBEDDING_MODEL) -> EmbedFn:
    """Build a provider-agnostic embed_fn backed by a local sentence-transformers model.

    This is the universal, offline/free fallback: RAG ingestion and querying
    never hard-require a paid API key even when the active `LLMProvider`
    (Anthropic, or Ollama without an embedding model pulled) has no usable
    embeddings endpoint of its own.
    """

    def embed(texts: list[str]) -> list[list[float]]:
        model = _LOCAL_MODEL_CACHE.get(model_name)
        if model is None:
            from sentence_transformers import SentenceTransformer

            logger.info(f"Loading local embedding model '{model_name}' (sentence-transformers)...")
            model = SentenceTransformer(model_name)
            _LOCAL_MODEL_CACHE[model_name] = model
        vectors = model.encode(list(texts), show_progress_bar=False, convert_to_numpy=True)
        return [vector.tolist() for vector in vectors]

    return embed


def embed_fn_from_provider(provider, local_model_name: str = DEFAULT_LOCAL_EMBEDDING_MODEL) -> EmbedFn:
    """Return an embed_fn that prefers `provider.embeddings()`, falling back to
    the local sentence-transformers model on any failure (provider without a
    native embeddings endpoint, Ollama with no embedding model pulled, etc.).
    """
    fallback = local_embedding_function(local_model_name)

    def embed(texts: list[str]) -> list[list[float]]:
        try:
            return provider.embeddings(texts)
        except Exception as exc:  # noqa: BLE001 - intentional universal fallback
            logger.warning(
                f"Provider '{getattr(provider, 'name', provider)}' embeddings failed "
                f"({exc!r}); falling back to local sentence-transformers model."
            )
            return fallback(texts)

    return embed
