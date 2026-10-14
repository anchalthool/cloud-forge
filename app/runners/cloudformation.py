"""CloudFormation: change sets, the CloudFormation equivalent of a saved plan.

    plan:    validate_template -> create_change_set(CREATE) -> wait -> describe
    deploy:  execute_change_set -> wait for CREATE_COMPLETE
    destroy: delete_stack -> wait

A change set is immutable, so what executes is exactly what was reviewed.
IAM capabilities are granted only when the template contains IAM resources,
and only the level it needs (IAM vs NAMED_IAM). Before, every stack got
CAPABILITY_NAMED_IAM unconditionally.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import boto3
from botocore.exceptions import ClientError, WaiterError

from app.config import Settings
from app.risk import cfn_capabilities, cfn_iam_resources, load_cfn
from app.runners.base import DeployResult, PlanResult, RunnerError

log = logging.getLogger(__name__)

TAG_KEY = "cloudforge:request-id"


def stack_name_for(request_id: str) -> str:
    # Full UUID: unique per request, unlike the old `request_id[:8]`.
    return f"cloudforge-{request_id}"


def _client_error(exc: ClientError) -> str:
    err = exc.response.get("Error", {})
    return f"{err.get('Code', 'ClientError')}: {err.get('Message', str(exc))}"


class CloudFormationRunner:
    def __init__(self, settings: Settings, client=None):
        self.settings = settings
        self._client = client

    @property
    def client(self):
        if self._client is None:
            self._client = boto3.client("cloudformation", region_name=self.settings.aws_region)
        return self._client

    def _stack_status(self, stack_name: str) -> str | None:
        try:
            stacks = self.client.describe_stacks(StackName=stack_name)["Stacks"]
        except ClientError as exc:
            if "does not exist" in str(exc):
                return None
            raise RunnerError(_client_error(exc)) from exc
        return stacks[0]["StackStatus"] if stacks else None

    def _wait(self, waiter_name: str, max_seconds: int, delay: int = 5, **kwargs) -> None:
        waiter = self.client.get_waiter(waiter_name)
        waiter.wait(**kwargs, WaiterConfig={"Delay": delay,
                                             "MaxAttempts": max(1, max_seconds // delay)})

    def _failure_reasons(self, stack_name: str) -> list[str]:
        try:
            events = self.client.describe_stack_events(StackName=stack_name)["StackEvents"]
        except ClientError:
            return []
        return [
            f"{e['LogicalResourceId']} ({e.get('ResourceType')}): {e.get('ResourceStatusReason')}"
            for e in events
            if str(e.get("ResourceStatus", "")).endswith("FAILED") and e.get("ResourceStatusReason")
        ][:10]

    # -------------------------------------------------------------------- plan
    def plan(self, record: dict[str, Any]) -> PlanResult:
        template = record["template"]
        stack_name = stack_name_for(record["request_id"])
        doc = load_cfn(template)
        capabilities = cfn_capabilities(doc)

        try:
            self.client.validate_template(TemplateBody=template)
        except ClientError as exc:
            raise RunnerError("CloudFormation rejected the template: " + _client_error(exc)) from exc

        # Re-planning: a previous CREATE change set leaves the stack in
        # REVIEW_IN_PROGRESS. Remove it so we start clean.
        status = self._stack_status(stack_name)
        if status == "REVIEW_IN_PROGRESS":
            self.client.delete_stack(StackName=stack_name)
            self._wait("stack_delete_complete", 600, StackName=stack_name)
        elif status is not None:
            raise RunnerError(f"Stack {stack_name} already exists in state {status}.")

        try:
            created = self.client.create_change_set(
                StackName=stack_name,
                ChangeSetName=f"cloudforge-{int(time.time())}",
                ChangeSetType="CREATE",
                TemplateBody=template,
                Capabilities=capabilities,
                Tags=[{"Key": TAG_KEY, "Value": record["request_id"]}],
                Description=f"CloudForge request {record['request_id']}",
            )
        except ClientError as exc:
            raise RunnerError("create_change_set failed: " + _client_error(exc)) from exc

        change_set_id = created["Id"]
        try:
            self._wait("change_set_create_complete", self.settings.plan_timeout_seconds,
                       ChangeSetName=change_set_id)
        except WaiterError as exc:
            reason = ""
            try:
                desc = self.client.describe_change_set(ChangeSetName=change_set_id)
                reason = desc.get("StatusReason", "")
            except ClientError:
                pass
            raise RunnerError(f"Change set failed: {reason or exc}") from exc

        changes, token = [], None
        while True:
            kwargs = {"ChangeSetName": change_set_id}
            if token:
                kwargs["NextToken"] = token
            desc = self.client.describe_change_set(**kwargs)
            changes.extend(desc.get("Changes", []))
            token = desc.get("NextToken")
            if not token:
                break

        resources = []
        for change in changes:
            rc = change.get("ResourceChange", {})
            resources.append({
                "logical_id": rc.get("LogicalResourceId"),
                "type": rc.get("ResourceType"),
                "action": rc.get("Action"),
                "replacement": rc.get("Replacement"),
            })
        iam = cfn_iam_resources(doc)
        summary = {
            "create": sum(r["action"] == "Add" for r in resources),
            "update": sum(r["action"] == "Modify" for r in resources),
            "delete": sum(r["action"] == "Remove" for r in resources),
            "resources": resources,
            "iam_resources": iam,
            "capabilities": capabilities,
            "destructive": any(r["action"] == "Remove" or r["replacement"] == "True" for r in resources),
            "no_changes": not resources,
        }
        output = "\n".join(
            f"{r['action']:>7}  {r['type']:<40} {r['logical_id']}" for r in resources
        ) or "No changes."
        return PlanResult(summary=summary, output=output, requires_iam=bool(iam),
                          change_set_id=change_set_id, stack_name=stack_name)

    # ------------------------------------------------------------------ deploy
    def deploy(self, record: dict[str, Any]) -> DeployResult:
        change_set_id, stack_name = record["change_set_id"], record["stack_name"]
        try:
            desc = self.client.describe_change_set(ChangeSetName=change_set_id)
        except ClientError as exc:
            raise RunnerError("Change set not found; run /plan again. " + _client_error(exc)) from exc
        if desc.get("ExecutionStatus") != "AVAILABLE":
            raise RunnerError(f"Change set is not executable (ExecutionStatus="
                              f"{desc.get('ExecutionStatus')}); run /plan again.")

        try:
            self.client.execute_change_set(ChangeSetName=change_set_id)
            self._wait("stack_create_complete", self.settings.apply_timeout_seconds,
                       delay=10, StackName=stack_name)
        except WaiterError as exc:
            reasons = self._failure_reasons(stack_name)
            raise RunnerError("Stack creation failed:\n" + "\n".join(reasons or [str(exc)])) from exc
        except ClientError as exc:
            raise RunnerError(_client_error(exc)) from exc

        stack = self.client.describe_stacks(StackName=stack_name)["Stacks"][0]
        outputs = {o["OutputKey"]: o.get("OutputValue") for o in stack.get("Outputs", [])}
        return DeployResult(
            output=f"Stack {stack_name}: {stack['StackStatus']}",
            details={"stack_id": stack["StackId"], "outputs": outputs},
        )

    # ----------------------------------------------------------------- destroy
    def destroy(self, record: dict[str, Any]) -> DeployResult:
        stack_name = record["stack_name"] or stack_name_for(record["request_id"])
        try:
            self.client.delete_stack(StackName=stack_name)
            self._wait("stack_delete_complete", self.settings.apply_timeout_seconds,
                       delay=10, StackName=stack_name)
        except WaiterError as exc:
            reasons = self._failure_reasons(stack_name)
            raise RunnerError("Stack deletion failed:\n" + "\n".join(reasons or [str(exc)])) from exc
        except ClientError as exc:
            raise RunnerError(_client_error(exc)) from exc
        return DeployResult(output=f"Stack {stack_name} deleted")

    def discard(self, record: dict[str, Any]) -> None:
        """On rejection, remove the REVIEW_IN_PROGRESS stack holding the change set."""
        stack_name = record.get("stack_name")
        if not stack_name:
            return
        try:
            if self._stack_status(stack_name) == "REVIEW_IN_PROGRESS":
                self.client.delete_stack(StackName=stack_name)
        except Exception as exc:  # best effort
            log.warning("Could not clean up %s: %s", stack_name, exc)
