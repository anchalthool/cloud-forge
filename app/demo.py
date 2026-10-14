"""Demo mode: click through the whole UI without AWS or an LLM key.

    python -m app.demo          # then open http://127.0.0.1:8000

* The "LLM" returns the closest vetted example from the knowledge base for
  the request (found with the real retriever).
* The real checks still run (static guardrails, plus terraform / cfn-lint /
  checkov when they're installed).
* Plan / deploy / destroy are simulated: nothing touches AWS. The plan is
  computed from the template's real resources, so IAM detection and the
  acknowledgement gate behave exactly as they do in production.

Never point a demo-mode server at anything real. The API key is `demo`.
"""

from __future__ import annotations

import os
import re
import time
from typing import Any

from app.config import Settings
from app.db import Repository
from app.models import TemplateType
from app.risk import TemplateParseError, load_cfn, requires_iam, tf_resources
from app.runners.base import DeployResult, PlanResult
from app.storage import ArtifactStore
from app.workflow import Workflow
from rag.retriever import KnowledgeRetriever

DEMO_API_KEY = "demo"

_REQUEST = re.compile(r"<<<\n(.*?)\n>>>", re.DOTALL)
_CURRENT = re.compile(r"CURRENT TEMPLATE:\n```[a-z]*\n(.*?)```", re.DOTALL)
_CODE = re.compile(r"```(?:hcl|yaml)\n(.*?)```", re.DOTALL)


class DemoLLM:
    """Stands in for Gemini by returning the best-matching vetted example."""

    def __init__(self, retriever: KnowledgeRetriever, delay: float = 1.5):
        self.retriever = retriever
        self.delay = delay

    def complete(self, system: str, prompt: str) -> str:
        time.sleep(self.delay)
        language = "hcl" if "```hcl" in prompt else "yaml"
        current = _CURRENT.search(prompt)
        if current:  # repair round: nothing to improve on a vetted example
            return f"```{language}\n{current.group(1)}```"

        match = _REQUEST.search(prompt)
        request = match.group(1) if match else ""
        template_type = "terraform" if language == "hcl" else "cloudformation"
        examples = self.retriever.retrieve(request, template_type).examples
        if not examples:
            examples = [c for c in self.retriever.chunks
                        if c.kind == "example" and c.template_type == template_type
                        and "s3-private-bucket" in c.source]
        code = _CODE.search(examples[0].text).group(1)
        note = ("# Demo mode: this is the closest vetted example from the knowledge base,\n"
                "# not a fresh LLM draft. Set GOOGLE_API_KEY and turn off DEMO_MODE for real generation.\n")
        return f"```{language}\n{note}{code}```"


class DemoRunner:
    """Simulates plan / deploy / destroy from the template's real resources."""

    def __init__(self, delay: float = 2.0):
        self.delay = delay

    def _resources(self, record: dict[str, Any]) -> list[tuple[str, str]]:
        template = record["template"]
        if record["template_type"] == TemplateType.terraform.value:
            return [(f"{t}.{n}", t) for t, n in tf_resources(template)]
        try:
            resources = load_cfn(template).get("Resources") or {}
        except TemplateParseError:
            return []
        return [(logical_id, str(r.get("Type"))) for logical_id, r in resources.items()
                if isinstance(r, dict)]

    def plan(self, record: dict[str, Any]) -> PlanResult:
        time.sleep(self.delay)
        resources = self._resources(record)
        is_tf = record["template_type"] == TemplateType.terraform.value
        iam = [addr for addr, rtype in resources
               if rtype.startswith("aws_iam_" if is_tf else "AWS::IAM::")]
        if is_tf:
            items = [{"address": a, "type": t, "actions": ["create"]} for a, t in resources]
            lines = [f"  # {a} will be created\n  + resource \"{t}\" \"{a.split('.', 1)[1]}\" {{ ... }}"
                     for a, t in resources]
            output = ("Terraform will perform the following actions:\n\n" + "\n\n".join(lines)
                      + f"\n\nPlan: {len(resources)} to add, 0 to change, 0 to destroy.\n"
                      "\n(Demo mode: simulated plan, nothing was sent to AWS.)")
        else:
            items = [{"logical_id": a, "type": t, "action": "Add", "replacement": None}
                     for a, t in resources]
            output = "\n".join(f"    Add  {t:<40} {a}" for a, t in resources) + \
                     "\n\n(Demo mode: simulated change set, nothing was sent to AWS.)"
        summary = {"create": len(resources), "update": 0, "delete": 0, "replace": 0,
                   "resources": items, "iam_resources": iam, "destructive": False,
                   "no_changes": not resources}
        return PlanResult(summary=summary, output=output,
                          requires_iam=bool(iam) or requires_iam(record["template"], record["template_type"]),
                          artifact_sha256="demo", change_set_id=None if is_tf else "demo-change-set",
                          stack_name=None if is_tf else f"cloudforge-{record['request_id']}")

    def deploy(self, record: dict[str, Any]) -> DeployResult:
        time.sleep(self.delay * 1.5)
        template = record["template"]
        if record["template_type"] == TemplateType.terraform.value:
            names = re.findall(r'^output\s+"([^"]+)"', template, re.MULTILINE)
        else:
            try:
                names = list((load_cfn(template).get("Outputs") or {}).keys())
            except TemplateParseError:
                names = []
        short = record["request_id"][:8]
        outputs = {n: f"demo-{n.replace('_', '-').lower()}-{short}" for n in names}
        count = len(self._resources(record))
        return DeployResult(output=f"Apply complete! Resources: {count} added, 0 changed, 0 destroyed.\n"
                                   "(Demo mode: simulated, nothing was created in AWS.)",
                            details={"outputs": outputs})

    def destroy(self, record: dict[str, Any]) -> DeployResult:
        time.sleep(self.delay)
        count = len(self._resources(record))
        return DeployResult(
            output=f"Destroy complete! Resources: {count} destroyed.\n(Demo mode: simulated.)")

    def discard(self, record: dict[str, Any]) -> None:
        return None


def configure_demo(settings: Settings) -> Settings:
    settings.api_key = settings.api_key or DEMO_API_KEY
    settings.aws_region = "us-east-1"          # the vetted examples target us-east-1
    settings.strict_tooling = False            # missing CLIs are shown as "unavailable"
    settings.s3_bucket_name = None
    settings.data_dir = settings.data_dir / "demo"
    return settings


def build_demo_workflow(settings: Settings) -> Workflow:
    from app.container import build_generator

    configure_demo(settings)
    settings.ensure_dirs()
    repo = Repository(settings.db_path)
    repo.init()
    retriever = KnowledgeRetriever(settings.knowledge_dir, k=settings.retrieval_k)
    generator = build_generator(settings, llm=DemoLLM(retriever), use_vector_store=False)
    runner = DemoRunner()
    return Workflow(repo=repo, generator=generator,
                    runners={TemplateType.terraform: runner, TemplateType.cloudformation: runner},
                    store=ArtifactStore(settings))


def main() -> None:
    import uvicorn

    os.environ["DEMO_MODE"] = "true"
    port = int(os.getenv("PORT", "8000"))
    print(f"CloudForge demo: open http://127.0.0.1:{port}  (API key: {DEMO_API_KEY})")
    uvicorn.run("app.main:app", host="127.0.0.1", port=port)


if __name__ == "__main__":
    main()
