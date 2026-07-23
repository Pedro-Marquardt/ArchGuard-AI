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

import hashlib
import re
from pathlib import Path
from typing import Callable, Optional

import chromadb
from chromadb.config import Settings
from loguru import logger

from .pipeline_trace import (
    RagChunkHit,
    RagMultiQueryResult,
    RagQuerySpec,
    chunk_source_doc,
    relevance_from_distance,
    text_preview,
)

DEFAULT_LOCAL_EMBEDDING_MODEL = "paraphrase-multilingual-MiniLM-L12-v2"
MAX_COLLECTION_NAME_LEN = 512
META_EMBEDDING_PROVIDER = "embedding_provider"
META_EMBEDDING_MODEL = "embedding_model"
META_INGESTED_AT = "ingested_at"
META_SOURCE_SIGNATURE = "source_signature"
META_HNSW_SPACE = "hnsw:space"
MAX_CHUNK_CHARS = 6000
MIN_CHUNK_CHARS = 100
SUPPORTED_RAG_EXTENSIONS = (".md", ".xlsx", ".xls")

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
    "component types": "component_types",
    "component_types": "component_types",
    "domains": "domains",
    "domain": "domains",
}

_STRIDE_TITLE_KEYWORDS: dict[str, str] = {
    "spoofing": "spoofing",
    "tampering": "tampering",
    "repudiation": "repudiation",
    "information disclosure": "information_disclosure",
    "denial of service": "denial_of_service",
    "elevation of privilege": "elevation_of_privilege",
}

_DOC_DOMAIN_BY_PREFIX: dict[str, str] = {
    "01": "methodology",
    "02": "llm",
    "03": "llm",
    "04": "llm",
    "05": "cicd",
    "06": "cloud",
    "07": "llm",
    "08": "microservices",
    "09": "methodology",
    "10": "llm",
    "11": "methodology",
    "12": "llm",
}

_COMPONENT_TYPES_BY_DOMAIN: dict[str, str] = {
    "cloud": "gateway,compute,database,storage",
    "microservices": "gateway,compute,database,message_bus",
    "cicd": "compute,gateway",
    "llm": "compute,gateway",
    "methodology": "actor,gateway,compute,database",
}

_PER_TYPE_DOMAIN_HINT: dict[str, str] = {
    "actor": "methodology",
    "gateway": "cloud",
    "compute": "cloud",
    "database": "cloud",
    "storage": "cloud",
    "message_bus": "microservices",
}


def _where_for_rag_query(label: str) -> Optional[dict]:
    """Optional Chroma metadata filter for per-type queries."""
    if label == "cost_catalog":
        return {"primary_domain": "cloud_cost"}
    if not label.startswith("per_type:"):
        return None
    comp_type = label.split(":", 1)[1]
    domain = _PER_TYPE_DOMAIN_HINT.get(comp_type)
    if domain:
        return {"primary_domain": domain}
    return None


def _select_prompt_hits(
    passing: list[RagChunkHit],
    *,
    max_total: int,
    per_type_quota: int,
) -> list[RagChunkHit]:
    """Reserve slots per ``per_type:*`` label before applying the global cap."""
    per_type_buckets: dict[str, list[RagChunkHit]] = {}
    other: list[RagChunkHit] = []
    for hit in sorted(passing, key=lambda h: h.distance):
        if hit.query_label.startswith("per_type:"):
            comp_type = hit.query_label.split(":", 1)[1]
            per_type_buckets.setdefault(comp_type, []).append(hit)
        else:
            other.append(hit)

    selected: list[RagChunkHit] = []
    seen: set[str] = set()

    for comp_type in sorted(per_type_buckets.keys()):
        for hit in per_type_buckets[comp_type][:per_type_quota]:
            if hit.chunk_id in seen:
                continue
            selected.append(hit)
            seen.add(hit.chunk_id)

    pool = other + [h for bucket in per_type_buckets.values() for h in bucket]
    for hit in sorted(pool, key=lambda h: h.distance):
        if len(selected) >= max_total:
            break
        if hit.chunk_id in seen:
            continue
        selected.append(hit)
        seen.add(hit.chunk_id)

    return selected[:max_total]


class RagStoreError(Exception):
    """Raised for RAG store configuration/connection failures."""


def _sanitize_collection_segment(value: str, max_len: int = 200) -> str:
    """Normalize a provider/model segment for Chroma collection names."""
    cleaned = (value or "").strip().lower()
    cleaned = re.sub(r"[/:\s]+", "_", cleaned)
    cleaned = re.sub(r"[^a-z0-9._-]", "_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._-")
    if not cleaned:
        return "unknown"
    return cleaned[:max_len]


def collection_name_for_embedding(embedding_provider: str, embedding_model: str) -> str:
    """Derive an isolated Chroma collection name: ``{provider}__{model}``."""
    provider_part = _sanitize_collection_segment(embedding_provider, 48)
    model_budget = max(32, MAX_COLLECTION_NAME_LEN - len(provider_part) - 2)
    model_part = _sanitize_collection_segment(embedding_model, model_budget)
    name = f"{provider_part}__{model_part}"
    return name[:MAX_COLLECTION_NAME_LEN]


def _infer_stride_categories(*texts: str) -> str:
    combined = " ".join(t.lower() for t in texts if t)
    found = [cat for key, cat in _STRIDE_TITLE_KEYWORDS.items() if key in combined]
    return ",".join(dict.fromkeys(found))


def _infer_doc_domain(doc_id: str, explicit_domains: str = "") -> str:
    if explicit_domains.strip():
        return explicit_domains.split(",")[0].strip().lower()
    return _DOC_DOMAIN_BY_PREFIX.get(doc_id, "methodology")


def _infer_component_types(doc_domain: str, explicit: str = "", section_text: str = "") -> str:
    if explicit.strip():
        return explicit.replace(" ", "")
    defaults = _COMPONENT_TYPES_BY_DOMAIN.get(doc_domain, "gateway,compute,database")
    lowered = section_text.lower()
    if "database" in lowered or "data store" in lowered or "armazenamento" in lowered:
        return "database,storage"
    if "gateway" in lowered or "api" in lowered:
        return "gateway,compute"
    return defaults


def _enrich_chunk_metadata(
    base: dict[str, str],
    *,
    doc_id: str,
    section_title: str,
    subsection_title: str,
    section_text: str,
) -> dict[str, str]:
    domains_raw = base.get("domains", "")
    primary_domain = _infer_doc_domain(doc_id, domains_raw)
    domains = domains_raw or primary_domain
    stride_categories = _infer_stride_categories(section_title, subsection_title, section_text)
    component_types = _infer_component_types(
        primary_domain,
        base.get("component_types", ""),
        f"{section_title} {subsection_title} {section_text[:400]}",
    )
    enriched = {
        **base,
        "doc_id": doc_id,
        "primary_domain": primary_domain,
        "domains": domains,
        "stride_categories": stride_categories,
        "component_types": component_types,
    }
    return enriched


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
                        "metadata": _enrich_chunk_metadata(
                            {
                                **metadata,
                                "source_file": filepath.name,
                                "title": title,
                                "section_title": section_title,
                                "subsection_title": sub_title,
                                "section_index": section_idx,
                            },
                            doc_id=doc_id,
                            section_title=section_title,
                            subsection_title=sub_title,
                            section_text=sub_content,
                        ),
                    }
                )
        else:
            chunks.append(
                {
                    "id": f"doc_{doc_id}_s{section_idx:02d}",
                    "text": f"# {title}\n\n{section_content}",
                    "metadata": _enrich_chunk_metadata(
                        {
                            **metadata,
                            "source_file": filepath.name,
                            "title": title,
                            "section_title": section_title,
                            "subsection_title": "",
                            "section_index": section_idx,
                        },
                        doc_id=doc_id,
                        section_title=section_title,
                        subsection_title="",
                        section_text=section_content,
                    ),
                }
            )
    return chunks


def _stable_doc_key(filepath: Path) -> str:
    """Deterministic short key for non-markdown chunk ids."""
    return hashlib.md5(filepath.name.encode("utf-8")).hexdigest()[:10]


def _list_supported_rag_files(folder: Path) -> list[Path]:
    return sorted(
        f
        for f in folder.iterdir()
        if f.is_file()
        and f.suffix.lower() in SUPPORTED_RAG_EXTENSIONS
        and f.name.lower() != "readme.md"
    )


def _sheet_rows_to_chunks(
    *,
    filepath: Path,
    sheet_name: str,
    rows: list[str],
    sheet_idx: int,
    provider_hint: str,
) -> list[dict]:
    """Pack spreadsheet row lines into bounded text chunks for embeddings."""
    if not rows:
        return []

    title = f"Tabela de custos - {filepath.stem}"
    doc_key = _stable_doc_key(filepath)
    chunks: list[dict] = []
    current: list[str] = []
    current_len = 0
    part_idx = 0

    for line in rows:
        line_len = len(line) + 1
        if current and (current_len + line_len) > MAX_CHUNK_CHARS:
            block = "\n".join(current).strip()
            if len(block) >= MIN_CHUNK_CHARS:
                chunks.append(
                    {
                        "id": f"sheet_{doc_key}_s{sheet_idx:02d}_p{part_idx:02d}",
                        "text": (
                            f"# {title}\n"
                            f"## Aba: {sheet_name}\n"
                            "### Registros normalizados\n"
                            f"{block}"
                        ),
                        "metadata": {
                            "source_file": filepath.name,
                            "title": title,
                            "section_title": f"sheet:{sheet_name}",
                            "subsection_title": "",
                            "section_index": sheet_idx,
                            "doc_id": doc_key,
                            "primary_domain": "cloud_cost",
                            "domains": "cloud_cost,cloud,finops",
                            "stride_categories": "",
                            "component_types": "gateway,compute,database,storage,message_bus",
                            "provider_hint": provider_hint,
                        },
                    }
                )
                part_idx += 1
            current = []
            current_len = 0

        current.append(line)
        current_len += line_len

    if current:
        block = "\n".join(current).strip()
        if len(block) >= MIN_CHUNK_CHARS:
            chunks.append(
                {
                    "id": f"sheet_{doc_key}_s{sheet_idx:02d}_p{part_idx:02d}",
                    "text": (
                        f"# {title}\n"
                        f"## Aba: {sheet_name}\n"
                        "### Registros normalizados\n"
                        f"{block}"
                    ),
                    "metadata": {
                        "source_file": filepath.name,
                        "title": title,
                        "section_title": f"sheet:{sheet_name}",
                        "subsection_title": "",
                        "section_index": sheet_idx,
                        "doc_id": doc_key,
                        "primary_domain": "cloud_cost",
                        "domains": "cloud_cost,cloud,finops",
                        "stride_categories": "",
                        "component_types": "gateway,compute,database,storage,message_bus",
                        "provider_hint": provider_hint,
                    },
                }
            )

    return chunks


def chunk_spreadsheet_document(filepath: Path) -> list[dict]:
    """Chunk XLS/XLSX cost catalogs into normalized text blocks.

    Each row is normalized as a `coluna=valor` line so embeddings can retrieve
    cloud-provider pricing facts as plain text context for STRIDE action plans.
    """
    try:
        import pandas as pd
    except Exception as exc:  # noqa: BLE001
        raise RagStoreError(
            "Leitura de planilhas requer pandas com engine de Excel instalada (openpyxl/xlrd)."
        ) from exc

    provider_hint = "unknown"
    lowered_name = filepath.name.lower()
    if "aws" in lowered_name:
        provider_hint = "aws"
    elif "azure" in lowered_name:
        provider_hint = "azure"
    elif "gcp" in lowered_name or "google" in lowered_name:
        provider_hint = "gcp"

    chunks: list[dict] = []

    try:
        workbook = pd.ExcelFile(filepath)
        sheet_names = workbook.sheet_names
    except Exception as exc:  # noqa: BLE001
        raise RagStoreError(f"Falha ao abrir planilha '{filepath.name}': {exc}") from exc

    for sheet_idx, sheet_name in enumerate(sheet_names, start=1):
        try:
            df = workbook.parse(sheet_name=sheet_name)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"Falha ao ler aba '{sheet_name}' de '{filepath.name}': {exc}")
            continue

        # Drop fully empty rows/columns and normalize as strings.
        df = df.dropna(axis=0, how="all").dropna(axis=1, how="all")
        if df.empty:
            continue
        df = df.fillna("").astype(str)

        columns = [str(col).strip() for col in df.columns]
        row_lines: list[str] = []
        for row_number, (_, row) in enumerate(df.iterrows(), start=1):
            cells: list[str] = []
            for col_name, raw_val in zip(columns, row.tolist()):
                val = str(raw_val).strip()
                if not val:
                    continue
                cells.append(f"{col_name}={val}")
            if cells:
                row_lines.append(f"linha={row_number} | " + " | ".join(cells))

        chunks.extend(
            _sheet_rows_to_chunks(
                filepath=filepath,
                sheet_name=sheet_name,
                rows=row_lines,
                sheet_idx=sheet_idx,
                provider_hint=provider_hint,
            )
        )

    return chunks


def _sanitize_metadata(metadata: dict) -> dict:
    """ChromaDB metadata values must be str/int/float/bool (no None)."""
    return {k: ("" if v is None else v) for k, v in metadata.items()}


class RagStore:
    """Thin wrapper around a ChromaDB collection used as the STRIDE knowledge base."""

    def __init__(
        self,
        collection_name: str,
        host: str = "localhost",
        port: int = 8000,
        token: Optional[str] = None,
        client: Optional["chromadb.api.ClientAPI"] = None,
        create_if_missing: bool = True,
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

        self.collection = self._open_collection(create_if_missing=create_if_missing)

    @staticmethod
    def _collection_names(client: "chromadb.api.ClientAPI") -> set[str]:
        """Normalize list_collections() across Chroma 0.5 (objects) and 0.6+ (names)."""
        listed = client.list_collections()
        if not listed:
            return set()
        if isinstance(listed[0], str):
            return set(listed)
        return {c.name for c in listed}

    def _open_collection(self, *, create_if_missing: bool):
        """Attach existing collection or create one when allowed."""
        existing = self._collection_names(self.client)
        if self.collection_name in existing:
            return self.client.get_collection(
                name=self.collection_name,
                embedding_function=None,
            )
        if create_if_missing:
            return self.client.create_collection(
                name=self.collection_name,
                metadata={META_HNSW_SPACE: "cosine"},
                embedding_function=None,
            )
        return None

    def get_index_metadata(self) -> dict:
        """Return collection-level metadata (embedding provider/model, ingest time)."""
        if self.collection is None:
            return {}
        raw = self.collection.metadata or {}
        return dict(raw)

    def update_index_metadata(self, **fields: str) -> None:
        """Merge fields into collection metadata (Chroma requires str values)."""
        if self.collection is None:
            raise RagStoreError(f"Collection '{self.collection_name}' does not exist.")
        allowed = {
            META_EMBEDDING_PROVIDER,
            META_EMBEDDING_MODEL,
            META_INGESTED_AT,
            META_SOURCE_SIGNATURE,
        }
        patch = {k: str(v) for k, v in fields.items() if k in allowed}
        if not patch:
            return
        self.collection.modify(metadata=patch)

    def is_indexed_for(self, embedding_provider: str, embedding_model: str) -> bool:
        """True when this collection matches the fingerprint and has chunks."""
        expected = collection_name_for_embedding(embedding_provider, embedding_model)
        if self.collection_name != expected:
            return False
        return self.count() > 0

    @classmethod
    def in_memory(cls, collection_name: str = "test__embedding") -> "RagStore":
        """Ephemeral, in-process ChromaDB — used by tests and quick local runs."""
        return cls(client=chromadb.EphemeralClient(), collection_name=collection_name)

    def count(self) -> int:
        if self.collection is None:
            return 0
        return self.collection.count()

    def ingest_markdown_files(self, folder: str | Path, embed_fn: EmbedFn, batch_size: int = 32) -> int:
        """Chunk and upsert every supported RAG file in `folder`.

        Idempotent: chunk ids are deterministic, so re-running this on the
        same corpus upserts (overwrites) rather than duplicating rows.
        Returns the total number of chunks upserted.
        """
        if self.collection is None:
            raise RagStoreError(f"Collection '{self.collection_name}' does not exist.")
        folder = Path(folder)
        if not folder.is_dir():
            raise RagStoreError(f"RAG source folder not found: {folder}")

        source_files = _list_supported_rag_files(folder)
        all_chunks: list[dict] = []
        for source_file in source_files:
            if source_file.suffix.lower() == ".md":
                file_chunks = chunk_markdown_document(source_file)
            else:
                file_chunks = chunk_spreadsheet_document(source_file)
            all_chunks.extend(file_chunks)
            logger.info(f"Chunked '{source_file.name}' -> {len(file_chunks)} chunk(s).")

        for i in range(0, len(all_chunks), batch_size):
            batch = all_chunks[i : i + batch_size]
            embeddings = embed_fn([c["text"] for c in batch])
            self.collection.upsert(
                ids=[c["id"] for c in batch],
                documents=[c["text"] for c in batch],
                embeddings=embeddings,
                metadatas=[_sanitize_metadata(c["metadata"]) for c in batch],
            )

        logger.info(
            f"Upserted {len(all_chunks)} chunk(s) from {len(source_files)} file(s) into '{self.collection_name}'."
        )
        return len(all_chunks)

    def query(
        self,
        query_text: str,
        embed_fn: EmbedFn,
        k: int = 5,
        *,
        where: Optional[dict] = None,
    ) -> list[dict]:
        """Return the top-k most relevant chunks for `query_text`.

        Each result is a dict with keys: id, text, metadata, distance.
        """
        if self.count() == 0:
            return []

        query_embedding = embed_fn([query_text])[0]
        n_results = min(k, self.count())
        query_kwargs: dict = {
            "query_embeddings": [query_embedding],
            "n_results": n_results,
        }
        if where:
            query_kwargs["where"] = where
        try:
            results = self.collection.query(**query_kwargs)
        except Exception as exc:  # noqa: BLE001 - invalid where falls back
            if where:
                logger.warning(f"RAG query with where={where!r} failed ({exc!r}); retrying without filter.")
                results = self.collection.query(
                    query_embeddings=[query_embedding],
                    n_results=n_results,
                )
            else:
                raise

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

    def query_multi(
        self,
        queries: list[RagQuerySpec],
        embed_fn: EmbedFn,
        k_per_query: int = 5,
        max_total: int = 10,
        min_relevance: float = 0.35,
        per_type_quota: int = 2,
    ) -> RagMultiQueryResult:
        """Run multiple labeled queries, dedupe by chunk id, filter by relevance, cap total."""
        if not queries:
            return RagMultiQueryResult([], [], min_relevance=min_relevance, max_total=max_total)

        merged: dict[str, RagChunkHit] = {}
        for query_index, spec in enumerate(queries):
            where = _where_for_rag_query(spec.label)
            results = self.query(spec.text, embed_fn, k=k_per_query, where=where)
            if where and not results:
                results = self.query(spec.text, embed_fn, k=k_per_query)
            for result in results:
                chunk_id = str(result["id"])
                distance = float(result["distance"])
                relevance = relevance_from_distance(distance)
                meta = result.get("metadata") or {}
                hit = RagChunkHit(
                    chunk_id=chunk_id,
                    query_label=spec.label,
                    query_index=query_index,
                    distance=distance,
                    relevance_score=relevance,
                    source_doc=chunk_source_doc(meta),
                    text_preview=text_preview(result["text"]),
                    text=result["text"],
                    included_in_prompt=False,
                    domains=str(meta.get("domains") or ""),
                    stride_categories=str(meta.get("stride_categories") or ""),
                )
                existing = merged.get(chunk_id)
                if existing is None or hit.distance < existing.distance:
                    merged[chunk_id] = hit

        all_hits = sorted(merged.values(), key=lambda h: h.distance)
        passing = [h for h in all_hits if h.relevance_score >= min_relevance]
        prompt_hits = _select_prompt_hits(
            passing,
            max_total=max_total,
            per_type_quota=max(1, per_type_quota),
        )
        for hit in prompt_hits:
            hit.included_in_prompt = True
        return RagMultiQueryResult(
            all_hits=all_hits,
            prompt_hits=prompt_hits,
            min_relevance=min_relevance,
            max_total=max_total,
        )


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
