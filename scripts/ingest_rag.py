#!/usr/bin/env python
"""Idempotent CLI to ingest RAG/*.md into ChromaDB.

Production replacement for `jupyter/rag-injection.ipynb`: same chunking
logic, but repeatable and safe to re-run (upserts by deterministic chunk id,
never duplicates).

Examples
--------
Using OpenAI embeddings (requires an API key):
    python scripts/ingest_rag.py --source RAG/ --provider openai --api-key $env:OPENAI_API_KEY

Using a local Ollama daemon (embedding model must be pulled, e.g. `ollama pull nomic-embed-text`):
    python scripts/ingest_rag.py --source RAG/ --provider ollama --base-url http://localhost:11434

Fully offline / no API key at all (sentence-transformers, downloaded once from HF hub):
    python scripts/ingest_rag.py --source RAG/ --provider local
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))  # allow running as `python scripts/ingest_rag.py` from repo root

from dotenv import load_dotenv  # noqa: E402
from loguru import logger  # noqa: E402

from app.core.rag_store import RagStore, embed_fn_from_provider, local_embedding_function  # noqa: E402

BUILD_STATE_PATH = REPO_ROOT / "build_state.json"

_ENV_KEY_BY_PROVIDER = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "huggingface": "HUGGINGFACE_API_KEY",
}


def _build_embed_fn(args: argparse.Namespace):
    if args.provider == "local":
        model_name = args.embedding_model or "all-MiniLM-L6-v2 (default)"
        logger.info(f"Using local sentence-transformers embeddings ('{model_name}').")
        return local_embedding_function(args.embedding_model) if args.embedding_model else local_embedding_function()

    from app.llm.factory import get_provider

    provider_kwargs: dict = {}
    if args.provider == "ollama" and args.base_url:
        provider_kwargs["base_url"] = args.base_url
    # Anthropic has no embeddings endpoint/model concept at all (it always
    # falls back to the local model via embed_fn_from_provider), so never
    # forward embedding_model to its constructor.
    if args.embedding_model and args.provider != "anthropic":
        provider_kwargs["embedding_model"] = args.embedding_model

    provider = get_provider(args.provider, api_key=args.api_key, **provider_kwargs)
    logger.info(f"Using '{provider.name}' provider for embeddings (with local fallback on failure).")
    return embed_fn_from_provider(provider)


def _update_build_state(doc_count: int, chunk_count: int) -> None:
    if not BUILD_STATE_PATH.exists():
        logger.warning(f"{BUILD_STATE_PATH} not found; skipping state update.")
        return
    state = json.loads(BUILD_STATE_PATH.read_text(encoding="utf-8"))
    state["rag_ingested"] = True
    notes = state.setdefault("notes", [])
    notes.append(f"RAG ingest: {doc_count} document(s) -> {chunk_count} chunk(s) upserted into ChromaDB.")
    BUILD_STATE_PATH.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Ingest RAG/*.md into ChromaDB (idempotent, safe to re-run).")
    parser.add_argument("--source", default="RAG", help="Folder containing the STRIDE knowledge-base Markdown files.")
    parser.add_argument(
        "--provider",
        default="local",
        choices=["openai", "anthropic", "ollama", "huggingface", "local"],
        help="Embeddings provider. 'local' uses sentence-transformers and needs no API key (default).",
    )
    parser.add_argument("--api-key", default=None, help="API key for the chosen provider (else read from env var).")
    parser.add_argument("--base-url", default=None, help="Base URL override (used by 'ollama').")
    parser.add_argument("--embedding-model", default=None, help="Override the provider/local embedding model name.")
    parser.add_argument("--chroma-host", default=os.getenv("CHROMA_HOST", "localhost"))
    parser.add_argument("--chroma-port", type=int, default=int(os.getenv("CHROMA_PORT", "8000")))
    parser.add_argument("--chroma-token", default=os.getenv("CHROMA_TOKEN") or None)
    parser.add_argument("--collection", default="stride_kb", help="ChromaDB collection name.")
    parser.add_argument("--batch-size", type=int, default=32)
    return parser


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    args = build_arg_parser().parse_args(argv)

    if args.api_key is None:
        env_var = _ENV_KEY_BY_PROVIDER.get(args.provider)
        if env_var:
            args.api_key = os.getenv(env_var)
    if args.base_url is None:
        args.base_url = os.getenv("OLLAMA_BASE_URL")

    source_dir = Path(args.source)
    if not source_dir.is_dir():
        logger.error(f"Source folder '{source_dir}' does not exist.")
        return 1

    try:
        embed_fn = _build_embed_fn(args)
    except ValueError as exc:
        logger.error(f"Could not initialize embeddings provider '{args.provider}': {exc}")
        return 1

    try:
        store = RagStore(
            host=args.chroma_host,
            port=args.chroma_port,
            token=args.chroma_token,
            collection_name=args.collection,
        )
    except Exception as exc:
        logger.error(f"Could not connect to ChromaDB at {args.chroma_host}:{args.chroma_port}: {exc}")
        logger.error("Is it running? Try: docker compose up -d chromadb")
        return 1

    logger.info(f"Connected to ChromaDB collection '{args.collection}' ({store.count()} chunk(s) currently stored).")

    doc_count = len([f for f in source_dir.glob("*.md") if f.name.lower() != "readme.md"])
    if doc_count == 0:
        logger.warning(f"No Markdown files found in '{source_dir}' (excluding README.md). Nothing to ingest.")
        return 0

    chunk_count = store.ingest_markdown_files(source_dir, embed_fn, batch_size=args.batch_size)

    logger.success(
        f"Ingested {doc_count} document(s) -> {chunk_count} chunk(s). "
        f"Collection '{args.collection}' now holds {store.count()} chunk(s) total."
    )
    _update_build_state(doc_count, chunk_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
