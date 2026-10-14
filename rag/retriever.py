"""Context retrieval for template generation.

Two kinds of context, retrieved differently:

* **Policies** are non-negotiable, so they are *always* included in full
  for the requested template type. They do not depend on similarity search
  getting lucky.
* **Examples** are retrieved by similarity: vector search in Chroma, with a
  metadata filter so Terraform requests never get CloudFormation examples.
  If the vector store is empty or embeddings are unavailable, retrieval
  falls back to a lexical scorer, so the app still works (and tests run)
  without an embedding API key.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from rag.knowledge import Chunk, load_knowledge

log = logging.getLogger(__name__)

COLLECTION = "cloudforge-kb"


@dataclass
class RetrievedContext:
    policies: list[Chunk] = field(default_factory=list)
    examples: list[Chunk] = field(default_factory=list)
    method: str = "none"

    def render_policies(self) -> str:
        return "\n".join(f"- {c.text}" for c in self.policies) or "(none)"

    def render_examples(self) -> str:
        return "\n\n".join(c.text for c in self.examples) or "(no examples retrieved)"

    @property
    def sources(self) -> list[str]:
        return [f"{c.kind}:{c.source}#{c.title}" for c in self.policies + self.examples]


class Retriever(Protocol):
    def retrieve(self, query: str, template_type: str) -> RetrievedContext: ...


# --------------------------------------------------------------------------- #
_TOKEN = re.compile(r"[a-z0-9]+")
_STOP = {"a", "an", "the", "and", "or", "with", "for", "to", "of", "in", "on",
         "create", "make", "build", "deploy", "set", "up", "that", "my", "i", "need", "want"}


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN.findall(text.lower()) if t not in _STOP}


def lexical_rank(query: str, examples: list[Chunk], k: int) -> list[Chunk]:
    """Rank examples by token overlap, weighting service tags and titles."""
    q = _tokens(query)
    scored = []
    for chunk in examples:
        services = set(chunk.services) | {p for s in chunk.services for p in s.split("-")}
        score = 3 * len(q & services) + 2 * len(q & _tokens(chunk.title)) + 0.1 * len(q & _tokens(chunk.text))
        if score > 0:
            scored.append((score, chunk.id, chunk))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [c for _, _, c in scored[:k]]


class KnowledgeRetriever:
    def __init__(
        self,
        knowledge_dir: Path,
        k: int = 4,
        vector_store_factory=None,
    ):
        self.knowledge_dir = knowledge_dir
        self.k = k
        self._chunks = load_knowledge(knowledge_dir)
        self._vector_store_factory = vector_store_factory
        self._vector_store = None
        self._vector_unavailable = vector_store_factory is None

    @property
    def chunks(self) -> list[Chunk]:
        return self._chunks

    def _store(self):
        if self._vector_unavailable:
            return None
        if self._vector_store is None:
            try:
                self._vector_store = self._vector_store_factory()
            except Exception as exc:  # missing key, import error, ...
                log.warning("Vector store unavailable, using lexical retrieval: %s", exc)
                self._vector_unavailable = True
                return None
        return self._vector_store

    def retrieve(self, query: str, template_type: str) -> RetrievedContext:
        policies = [c for c in self._chunks if c.kind == "policy" and c.applies_to(template_type)]
        examples = [c for c in self._chunks if c.kind == "example" and c.applies_to(template_type)]

        store = self._store()
        if store is not None:
            try:
                docs = store.similarity_search(
                    query,
                    k=self.k,
                    filter={"$and": [
                        {"kind": {"$eq": "example"}},
                        {"template_type": {"$in": [template_type, "any"]}},
                    ]},
                )
                by_id = {c.id: c for c in examples}
                hits = [by_id[d.metadata["chunk_id"]] for d in docs
                        if d.metadata.get("chunk_id") in by_id]
                if hits:
                    return RetrievedContext(policies, hits, "vector")
                log.info("Vector search returned nothing (has `python -m rag.ingest` been run?)")
            except Exception as exc:
                log.warning("Vector search failed, falling back to lexical: %s", exc)

        return RetrievedContext(policies, lexical_rank(query, examples, self.k), "lexical")


def chroma_factory(settings):
    """Build the Chroma vector store. Imported lazily so the app starts (and
    tests run) without Google credentials."""

    def _factory():
        if not settings.google_api_key:
            raise RuntimeError("GOOGLE_API_KEY is not set")
        from langchain_chroma import Chroma
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        embeddings = GoogleGenerativeAIEmbeddings(
            model=settings.embedding_model, google_api_key=settings.google_api_key
        )
        return Chroma(
            collection_name=COLLECTION,
            persist_directory=str(settings.chroma_dir),
            embedding_function=embeddings,
        )

    return _factory
