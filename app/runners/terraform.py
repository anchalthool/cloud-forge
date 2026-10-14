"""Terraform: saved plans, so the apply runs exactly what was reviewed.

    plan:    init -> plan -out=tfplan -> show -json tfplan (summary)
             record sha256(main.tf) and sha256(tfplan)
    deploy:  verify both hashes -> apply tfplan          (no re-planning)
    destroy: init -> destroy -auto-approve

The old code ran `apply -auto-approve`, which silently re-plans and can
apply something different from what was reviewed.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.checks.tools import terraform_env
from app.config import Settings
from app.process import ProcResult, run, truncate
from app.runners.base import DeployResult, PlanResult, RunnerError, sha256_file, sha256_text

log = logging.getLogger(__name__)

PLAN_FILE = "tfplan"


class TerraformRunner:
    def __init__(self, settings: Settings):
        self.settings = settings

    # ----------------------------------------------------------------- helpers
    def workdir(self, request_id: str) -> Path:
        return self.settings.runs_dir / request_id

    def _tf(self, args: list[str], workdir: Path, timeout: int) -> ProcResult:
        return run([self.settings.terraform_bin, *args], cwd=workdir, timeout=timeout,
                   env=terraform_env(self.settings.tf_plugin_cache_dir))

    def _write_workspace(self, record: dict[str, Any]) -> Path:
        wd = self.workdir(record["request_id"])
        wd.mkdir(parents=True, exist_ok=True)
        (wd / "main.tf").write_text(record["template"])
        backend = wd / "backend.tf"
        if self.settings.tf_state_bucket:
            backend.write_text('terraform {\n  backend "s3" {}\n}\n')
        elif backend.exists():
            backend.unlink()
        return wd

    def _init(self, record: dict[str, Any], wd: Path) -> None:
        args = ["init", "-input=false", "-no-color", "-reconfigure"]
        if self.settings.tf_state_bucket:
            args += [
                f"-backend-config=bucket={self.settings.tf_state_bucket}",
                f"-backend-config=key=cloudforge/{record['request_id']}/terraform.tfstate",
                f"-backend-config=region={self.settings.aws_region}",
                "-backend-config=encrypt=true",
            ]
            if self.settings.tf_lock_table:
                args.append(f"-backend-config=dynamodb_table={self.settings.tf_lock_table}")
            else:
                args.append("-backend-config=use_lockfile=true")
        result = self._tf(args, wd, self.settings.plan_timeout_seconds)
        if not result.ok:
            raise RunnerError("terraform init failed:\n" + result.combined)

    # -------------------------------------------------------------------- plan
    def plan(self, record: dict[str, Any]) -> PlanResult:
        wd = self._write_workspace(record)
        (wd / PLAN_FILE).unlink(missing_ok=True)
        self._init(record, wd)

        result = self._tf(
            ["plan", "-input=false", "-no-color", "-detailed-exitcode", f"-out={PLAN_FILE}"],
            wd, self.settings.plan_timeout_seconds,
        )
        # -detailed-exitcode: 0 = no changes, 2 = changes present, 1 = error
        if result.timed_out or result.returncode not in (0, 2):
            raise RunnerError("terraform plan failed:\n" + result.combined)

        show = self._tf(["show", "-json", PLAN_FILE], wd, self.settings.plan_timeout_seconds)
        if not show.ok:
            raise RunnerError("terraform show failed:\n" + show.combined)
        summary = summarize_plan(json.loads(show.stdout))

        return PlanResult(
            summary=summary,
            output=truncate(result.stdout),
            requires_iam=bool(summary["iam_resources"]),
            artifact_sha256=sha256_file(wd / PLAN_FILE),
        )

    # ------------------------------------------------------------------ deploy
    def deploy(self, record: dict[str, Any]) -> DeployResult:
        wd = self.workdir(record["request_id"])
        plan_path, main_path = wd / PLAN_FILE, wd / "main.tf"
        if not plan_path.exists() or not main_path.exists():
            raise RunnerError("Saved plan not found (was the server's data dir wiped?). "
                              "Run /plan and approve again.")
        if sha256_text(main_path.read_text()) != record["template_sha256"]:
            raise RunnerError("main.tf changed after approval; refusing to apply.")
        if sha256_file(plan_path) != record["plan_artifact_sha256"]:
            raise RunnerError("The saved plan changed after approval; refusing to apply.")

        result = self._tf(["apply", "-input=false", "-no-color", PLAN_FILE], wd,
                          self.settings.apply_timeout_seconds)
        if not result.ok:
            # A stale plan (state drifted since planning) also lands here.
            raise RunnerError("terraform apply failed:\n" + result.combined)

        outputs = self._tf(["output", "-json"], wd, 120)
        details: dict[str, Any] = {}
        if outputs.ok and outputs.stdout.strip():
            details["outputs"] = {
                k: ("<sensitive>" if v.get("sensitive") else v.get("value"))
                for k, v in json.loads(outputs.stdout).items()
            }
        plan_path.unlink(missing_ok=True)  # a saved plan can only be applied once
        return DeployResult(output=truncate(result.stdout), details=details)

    # ----------------------------------------------------------------- destroy
    def destroy(self, record: dict[str, Any]) -> DeployResult:
        wd = self._write_workspace(record)
        if not self.settings.tf_state_bucket and not (wd / "terraform.tfstate").exists():
            raise RunnerError("No local state found for this request. Configure TF_STATE_BUCKET "
                              "so state survives restarts, or clean up in the AWS console.")
        self._init(record, wd)
        result = self._tf(["destroy", "-auto-approve", "-input=false", "-no-color"], wd,
                          self.settings.apply_timeout_seconds)
        if not result.ok:
            raise RunnerError("terraform destroy failed:\n" + result.combined)
        return DeployResult(output=truncate(result.stdout))

    def discard(self, record: dict[str, Any]) -> None:
        (self.workdir(record["request_id"]) / PLAN_FILE).unlink(missing_ok=True)


def summarize_plan(plan: dict[str, Any]) -> dict[str, Any]:
    counts = {"create": 0, "update": 0, "delete": 0, "replace": 0, "no_op": 0}
    resources, iam = [], []
    for change in plan.get("resource_changes", []):
        if change.get("mode") == "data":
            continue
        actions = change.get("change", {}).get("actions", [])
        if actions == ["no-op"]:
            counts["no_op"] += 1
            continue
        if "create" in actions and "delete" in actions:
            counts["replace"] += 1
        elif actions == ["read"]:
            continue
        else:
            for action in actions:
                if action in counts:
                    counts[action] += 1
        resources.append({"address": change.get("address"), "type": change.get("type"),
                          "actions": actions})
        if str(change.get("type", "")).startswith("aws_iam_"):
            iam.append(change.get("address"))
    return {
        **counts,
        "resources": resources,
        "iam_resources": iam,
        "destructive": counts["delete"] > 0 or counts["replace"] > 0,
        "no_changes": not resources,
    }
