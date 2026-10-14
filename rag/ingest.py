"""Embed the knowledge base examples into Chroma.

    python -m rag.ingest

Idempotent: the collection is reset and rebuilt with stable chunk IDs, so
running it twice no longer duplicates every chunk. Policies are not
embedded. They are always injected in full (see rag/retriever.py).
"""

from __future__ import annotations

import argparse
import logging

from app.config import get_settings
from rag.knowledge import load_knowledge
from rag.retriever import chroma_factory

log = logging.getLogger(__name__)


def ingest() -> int:
    settings = get_settings()
    settings.ensure_dirs()
    chunks = [c for c in load_knowledge(settings.knowledge_dir) if c.kind == "example"]
    store = chroma_factory(settings)()
    store.reset_collection()
    store.add_texts(
        texts=[c.text for c in chunks],
        metadatas=[{**c.metadata(), "chunk_id": c.id} for c in chunks],
        ids=[c.id for c in chunks],
    )
    return len(chunks)


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    logging.basicConfig(level=logging.INFO)
    count = ingest()
    print(f"Indexed {count} example chunks into Chroma")


if __name__ == "__main__":
    main()
