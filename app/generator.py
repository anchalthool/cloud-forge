"""Template generation with a validate -> repair loop.

    retrieve policies + examples
        -> LLM draft
        -> format -> static checks -> terraform validate / cfn-lint -> checkov
        -> if errors: feed them back to the LLM and try again (bounded)

The loop stops when the template passes, when a required tool is missing
(repairing the template can't fix that), or after `max_repairs` rounds.
"""

from __future__ import annotations

import logging
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from string import Template

from app.checks import Checker, CheckReport, run_checks
from app.checks.requirements import QueueNameChecker, requested_queue_name
from app.extraction import extract_code
from app.llm import LLM
from app.models import TemplateType
from rag.retriever import RetrievedContext, Retriever

log = logging.getLogger(__name__)

LANGUAGE = {TemplateType.terraform: "hcl", TemplateType.cloudformation: "yaml"}
LABEL = {TemplateType.terraform: "Terraform configuration",
         TemplateType.cloudformation: "CloudFormation template"}
VALIDATOR = {TemplateType.terraform: "terraform validate",
             TemplateType.cloudformation: "cfn-lint"}
MAX_ERRORS_IN_PROMPT = 30


class PromptLibrary:
    def __init__(self, prompts_dir: Path):
        self.prompts_dir = prompts_dir

    def render(self, name: str, **values: str) -> str:
        text = (self.prompts_dir / name).read_text(encoding="utf-8")
        # string.Template ($name) instead of str.format ({name}), so HCL
        # braces and ${...} interpolations in prompts or values never break it.
        return Template(text).safe_substitute(**values)


@dataclass
class Attempt:
    number: int
    passed: bool
    error_count: int
    errors: list[str]


@dataclass
class GenerationResult:
    template: str
    report: CheckReport
    attempts: list[Attempt] = field(default_factory=list)
    context: RetrievedContext = field(default_factory=RetrievedContext)

    @property
    def passed(self) -> bool:
        return self.report.passed

    def summary(self) -> dict:
        return {
            **self.report.to_dict(),
            "attempts": [a.__dict__ for a in self.attempts],
            "retrieval": {"method": self.context.method, "sources": self.context.sources},
        }


def _sanitize_request(text: str) -> str:
    # Keep the user text from closing the <<< >>> delimiter in the prompt.
    return text.replace("<<<", "«").replace(">>>", "»").strip()


class TemplateGenerator:
    def __init__(
        self,
        llm: LLM,
        retriever: Retriever,
        checkers_for: Callable[[TemplateType], list[Checker]],
        formatter_for: Callable[[TemplateType], Callable[[str], str]],
        prompts: PromptLibrary,
        *,
        region: str,
        scratch_dir: Path,
        max_repairs: int = 3,
        strict_tooling: bool = True,
    ):
        self.llm = llm
        self.retriever = retriever
        self.checkers_for = checkers_for
        self.formatter_for = formatter_for
        self.prompts = prompts
        self.region = region
        self.scratch_dir = scratch_dir
        self.max_repairs = max_repairs
        self.strict_tooling = strict_tooling

    def generate(
        self,
        user_request: str,
        template_type: TemplateType,
        *,
        use_rag: bool = True,
        max_repairs: int | None = None,
    ) -> GenerationResult:
        max_repairs = self.max_repairs if max_repairs is None else max_repairs
        request = _sanitize_request(user_request)
        language = LANGUAGE[template_type]

        context = (self.retriever.retrieve(request, template_type.value)
                   if use_rag else RetrievedContext())
        system = self.prompts.render("system.txt", language=language)
        prompt = self.prompts.render(
            f"generate_{template_type.value}.txt",
            region=self.region,
            policies=context.render_policies(),
            examples=context.render_examples(),
            user_request=request,
        )

        checkers = list(self.checkers_for(template_type))
        queue_name = requested_queue_name(user_request)
        if queue_name:
            checkers.append(QueueNameChecker(queue_name, template_type.value))
        fmt = self.formatter_for(template_type)
        attempts: list[Attempt] = []
        workdir = self.scratch_dir / uuid.uuid4().hex
        workdir.mkdir(parents=True, exist_ok=True)
        try:
            template = extract_code(self.llm.complete(system, prompt), template_type.value)
            for number in range(1, max_repairs + 2):
                template = fmt(template)
                report = run_checks(checkers, template, workdir, strict_tooling=self.strict_tooling)
                errors = [i.for_prompt() for i in report.errors]
                attempts.append(Attempt(number, report.passed, len(errors), errors))
                log.info("generation attempt %d: %s (%d errors)", number,
                         "passed" if report.passed else "failed", len(errors))

                if report.passed or report.tooling_error or number > max_repairs:
                    break

                repair = self.prompts.render(
                    "repair.txt",
                    template_label=LABEL[template_type],
                    language=language,
                    validator=VALIDATOR[template_type],
                    region=self.region,
                    errors="\n".join(f"- {e}" for e in errors[:MAX_ERRORS_IN_PROMPT]),
                    policies=context.render_policies(),
                    template=template,
                    user_request=request,
                )
                template = extract_code(self.llm.complete(system, repair), template_type.value)
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

        return GenerationResult(template=template, report=report, attempts=attempts, context=context)
