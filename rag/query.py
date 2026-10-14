"""Debug retrieval from the command line.

    python -m rag.query "private bucket for logs" --type terraform
"""

from __future__ import annotations

import argparse

from app.config import get_settings
from rag.retriever import KnowledgeRetriever, chroma_factory


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("query")
    parser.add_argument("--type", choices=["terraform", "cloudformation"], default="terraform")
    parser.add_argument("--lexical", action="store_true", help="skip vector search")
    args = parser.parse_args()

    settings = get_settings()
    retriever = KnowledgeRetriever(
        settings.knowledge_dir,
        k=settings.retrieval_k,
        vector_store_factory=None if args.lexical else chroma_factory(settings),
    )
    ctx = retriever.retrieve(args.query, args.type)
    print(f"method: {ctx.method}")
    print(f"\n== {len(ctx.policies)} policies (always included)")
    for c in ctx.policies:
        print(f"  - {c.title}  [{c.source}]")
    print(f"\n== {len(ctx.examples)} examples")
    for c in ctx.examples:
        print(f"  - {c.title}  [{c.source}]")


if __name__ == "__main__":
    main()
