from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

# Keep tests hermetic: no real AWS calls, no credentials from the host.
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")

from app.checks.static import CloudFormationStaticChecker, TerraformStaticChecker  # noqa: E402
from app.config import PROJECT_ROOT, Settings, get_settings  # noqa: E402
from app.db import Repository  # noqa: E402
from app.generator import PromptLibrary, TemplateGenerator  # noqa: E402
from app.main import app  # noqa: E402
from app.models import TemplateType  # noqa: E402
from app.runners.base import DeployResult, PlanResult, RunnerError  # noqa: E402
from app.storage import ArtifactStore  # noqa: E402
from app.workflow import Workflow  # noqa: E402
from rag.retriever import KnowledgeRetriever  # noqa: E402

API_KEY = "test-key"
HEADERS = {"X-API-Key": API_KEY}

GOOD_TF = (PROJECT_ROOT / "tests/fixtures/good.tf").read_text()
BAD_TF = (PROJECT_ROOT / "tests/fixtures/bad_public_ssh.tf").read_text()
IAM_TF = (PROJECT_ROOT / "tests/fixtures/iam_role.tf").read_text()


class FakeLLM:
    """Returns queued replies and records every prompt it was sent."""

    def __init__(self, *replies: str):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def complete(self, system: str, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.replies:
            raise AssertionError("FakeLLM ran out of replies")
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        return f"Here you go:\n```hcl\n{reply}```\nLet me know!"


class FakeRunner:
    def __init__(self, requires_iam: bool = False):
        self.requires_iam = requires_iam
        self.fail: dict[str, str] = {}
        self.calls: list[tuple[str, str]] = []

    def _maybe_fail(self, op: str) -> None:
        if op in self.fail:
            raise RunnerError(self.fail[op])

    def plan(self, record: dict[str, Any]) -> PlanResult:
        self.calls.append(("plan", record["request_id"]))
        self._maybe_fail("plan")
        iam = ["aws_iam_role.app"] if self.requires_iam else []
        return PlanResult(
            summary={"create": 3, "update": 0, "delete": 0, "iam_resources": iam,
                     "resources": [], "destructive": False, "no_changes": False},
            output="Plan: 3 to add, 0 to change, 0 to destroy.",
            requires_iam=self.requires_iam,
            artifact_sha256="abc123",
        )

    def deploy(self, record: dict[str, Any]) -> DeployResult:
        self.calls.append(("deploy", record["request_id"]))
        self._maybe_fail("deploy")
        return DeployResult(output="Apply complete!", details={"outputs": {"bucket_name": "b-1"}})

    def destroy(self, record: dict[str, Any]) -> DeployResult:
        self.calls.append(("destroy", record["request_id"]))
        self._maybe_fail("destroy")
        return DeployResult(output="Destroy complete!")

    def discard(self, record: dict[str, Any]) -> None:
        self.calls.append(("discard", record["request_id"]))


@pytest.fixture(scope="session")
def tf_plugin_cache(tmp_path_factory) -> Path:
    path = Path(os.environ.get("TF_PLUGIN_CACHE_DIR") or tmp_path_factory.mktemp("tf-plugin-cache"))
    path.mkdir(parents=True, exist_ok=True)
    return path


@pytest.fixture
def settings(tmp_path: Path, tf_plugin_cache: Path) -> Settings:
    s = Settings(_env_file=None, api_key=API_KEY, data_dir=tmp_path / "data",
                 google_api_key=None, s3_bucket_name=None, max_repair_attempts=2,
                 tf_plugin_cache=tf_plugin_cache)
    s.ensure_dirs()
    return s


@pytest.fixture
def retriever(settings: Settings) -> KnowledgeRetriever:
    return KnowledgeRetriever(settings.knowledge_dir, k=3, vector_store_factory=None)


def make_generator(settings: Settings, llm, retriever, checkers=None) -> TemplateGenerator:
    def default_checkers(tt: TemplateType):
        if tt == TemplateType.terraform:
            return [TerraformStaticChecker(settings.aws_region)]
        return [CloudFormationStaticChecker()]

    return TemplateGenerator(
        llm=llm,
        retriever=retriever,
        checkers_for=checkers or default_checkers,
        formatter_for=lambda tt: (lambda text: text),
        prompts=PromptLibrary(settings.prompts_dir),
        region=settings.aws_region,
        scratch_dir=settings.runs_dir / "_scratch",
        max_repairs=settings.max_repair_attempts,
    )


@pytest.fixture
def llm() -> FakeLLM:
    return FakeLLM(GOOD_TF)


@pytest.fixture
def runner() -> FakeRunner:
    return FakeRunner()


@pytest.fixture
def workflow(settings, llm, runner, retriever) -> Workflow:
    repo = Repository(settings.db_path)
    repo.init()
    return Workflow(
        repo=repo,
        generator=make_generator(settings, llm, retriever),
        runners={TemplateType.terraform: runner, TemplateType.cloudformation: runner},
        store=ArtifactStore(settings),
    )


@pytest.fixture
def client(settings, workflow):
    app.state.workflow = workflow
    app.dependency_overrides[get_settings] = lambda: settings
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    app.state.workflow = None
