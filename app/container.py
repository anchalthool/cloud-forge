"""Wires the real dependencies together. Tests build their own Workflow with
fakes instead (see tests/conftest.py)."""

from __future__ import annotations

from app.checks import build_checkers, formatter_for
from app.config import Settings
from app.db import Repository
from app.generator import PromptLibrary, TemplateGenerator
from app.llm import GeminiLLM, LazyLLM
from app.models import TemplateType
from app.runners import CloudFormationRunner, TerraformRunner
from app.storage import ArtifactStore
from app.workflow import Workflow
from rag.retriever import KnowledgeRetriever, chroma_factory


def build_generator(settings: Settings, llm=None, use_vector_store: bool = True) -> TemplateGenerator:
    retriever = KnowledgeRetriever(
        settings.knowledge_dir,
        k=settings.retrieval_k,
        vector_store_factory=chroma_factory(settings) if use_vector_store else None,
    )
    return TemplateGenerator(
        llm=llm or LazyLLM(lambda: GeminiLLM(settings)),
        retriever=retriever,
        checkers_for=lambda tt: build_checkers(tt, settings),
        formatter_for=lambda tt: formatter_for(tt, settings),
        prompts=PromptLibrary(settings.prompts_dir),
        region=settings.aws_region,
        scratch_dir=settings.runs_dir / "_scratch",
        max_repairs=settings.max_repair_attempts,
        strict_tooling=settings.strict_tooling,
    )


def build_workflow(settings: Settings) -> Workflow:
    settings.ensure_dirs()
    repo = Repository(settings.db_path)
    repo.init()
    return Workflow(
        repo=repo,
        generator=build_generator(settings),
        runners={
            TemplateType.terraform: TerraformRunner(settings),
            TemplateType.cloudformation: CloudFormationRunner(settings),
        },
        store=ArtifactStore(settings),
    )
