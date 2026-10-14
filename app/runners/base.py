from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol


class RunnerError(RuntimeError):
    """A plan/deploy/destroy step failed in a way worth showing to the user."""


@dataclass
class PlanResult:
    summary: dict[str, Any]
    output: str
    requires_iam: bool
    artifact_sha256: str | None = None   # Terraform: hash of the saved tfplan
    change_set_id: str | None = None     # CloudFormation: the change set to execute
    stack_name: str | None = None


@dataclass
class DeployResult:
    output: str
    details: dict[str, Any] = field(default_factory=dict)


class Runner(Protocol):
    def plan(self, record: dict[str, Any]) -> PlanResult: ...
    def deploy(self, record: dict[str, Any]) -> DeployResult: ...
    def destroy(self, record: dict[str, Any]) -> DeployResult: ...
    def discard(self, record: dict[str, Any]) -> None: ...


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
