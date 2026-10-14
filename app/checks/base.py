"""Common types for template checks."""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from app.process import ToolNotFoundError

log = logging.getLogger(__name__)

ERROR = "error"
WARNING = "warning"


@dataclass
class Issue:
    check: str                 # which checker produced it (static, terraform-validate, ...)
    severity: str              # "error" blocks the template, "warning" is informational
    message: str
    rule: str | None = None    # e.g. CKV_AWS_24, E3002
    resource: str | None = None
    line: int | None = None

    def for_prompt(self) -> str:
        """One-line description fed back to the LLM during repair."""
        parts = [f"[{self.check}{':' + self.rule if self.rule else ''}]"]
        if self.resource:
            parts.append(f"{self.resource}:")
        parts.append(self.message)
        if self.line:
            parts.append(f"(line {self.line})")
        return " ".join(parts)


class Checker(Protocol):
    name: str
    # A blocking checker stops the pipeline on errors. Used for the static
    # check so we never hand a template containing e.g. an `external` data
    # source or remote module to `terraform init`.
    blocking: bool

    def run(self, template: str, workdir: Path) -> list[Issue]: ...


@dataclass
class CheckReport:
    passed: bool
    issues: list[Issue] = field(default_factory=list)
    tools: dict[str, str] = field(default_factory=dict)  # name -> passed|failed|skipped|unavailable
    tooling_error: bool = False  # a required tool is missing, so repairing won't help

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == ERROR]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == WARNING]

    def to_dict(self) -> dict:
        return {
            "passed": self.passed,
            "tools": self.tools,
            "tooling_error": self.tooling_error,
            "errors": [asdict(i) for i in self.errors],
            "warnings": [asdict(i) for i in self.warnings],
        }


def run_checks(
    checkers: list[Checker],
    template: str,
    workdir: Path,
    *,
    strict_tooling: bool = True,
) -> CheckReport:
    report = CheckReport(passed=True)
    stop = False
    for checker in checkers:
        if stop:
            report.tools[checker.name] = "skipped"
            continue
        try:
            issues = checker.run(template, workdir)
        except ToolNotFoundError as exc:
            report.tools[checker.name] = "unavailable"
            if strict_tooling:
                report.tooling_error = True
                report.issues.append(Issue(
                    check=checker.name, severity=ERROR,
                    message=f"Required tool unavailable: {exc}. "
                            "Install it or set STRICT_TOOLING=false.",
                ))
            else:
                log.warning("Skipping %s: %s", checker.name, exc)
            continue

        report.issues.extend(issues)
        has_errors = any(i.severity == ERROR for i in issues)
        report.tools[checker.name] = "failed" if has_errors else "passed"
        if has_errors and checker.blocking:
            stop = True

    report.passed = not report.errors
    return report
