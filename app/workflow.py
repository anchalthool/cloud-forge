r"""The request lifecycle. The API layer is a thin wrapper around this.

    generate --> PENDING_REVIEW --plan--> PLANNING --> PLANNED --approve--> APPROVED
             \-> VALIDATION_FAILED          \-> PLAN_FAILED        \-reject-> REJECTED

    APPROVED --deploy--> DEPLOYING --> DEPLOYED --destroy--> DESTROYING --> DESTROYED
                                   \-> DEPLOY_FAILED                    \-> DESTROY_FAILED

Guarantees:
* Nothing deploys unless a human approved the exact plan (saved tfplan or
  CloudFormation change set) that will be executed.
* Templates that create IAM resources need `acknowledge_iam=true`.
* Every transition is atomic, so a request can't be deployed twice concurrently.
* Every action is written to the audit log with its actor.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from app.db import NotFoundError, Repository, utcnow
from app.generator import TemplateGenerator
from app.llm import LLMNotConfiguredError
from app.models import (
    APPROVABLE,
    DEPLOYABLE,
    DESTROYABLE,
    PLANNABLE,
    REJECTABLE,
    ApproveRequest,
    DestroyRequest,
    RejectRequest,
    Status,
    TemplateType,
)
from app.risk import requires_iam
from app.runners import Runner
from app.runners.base import sha256_text
from app.storage import ArchiveError, ArtifactStore

log = logging.getLogger(__name__)


class WorkflowError(Exception):
    status_code = 400

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


class NotFound(WorkflowError):
    status_code = 404


class Conflict(WorkflowError):
    status_code = 409


class Unavailable(WorkflowError):
    status_code = 503


class BadGateway(WorkflowError):
    status_code = 502


def _allowed(statuses) -> str:
    return ", ".join(s.value for s in statuses)


class Workflow:
    def __init__(
        self,
        repo: Repository,
        generator: TemplateGenerator,
        runners: dict[TemplateType, Runner],
        store: ArtifactStore,
    ):
        self.repo = repo
        self.generator = generator
        self.runners = runners
        self.store = store

    # ----------------------------------------------------------------- helpers
    def get(self, request_id: str) -> dict[str, Any]:
        try:
            return self.repo.get(request_id)
        except NotFoundError:
            raise NotFound(f"Request {request_id} not found") from None

    def _runner(self, record: dict[str, Any]) -> Runner:
        return self.runners[TemplateType(record["template_type"])]

    def _conflict(self, record: dict[str, Any], action: str, allowed) -> Conflict:
        return Conflict(f"Cannot {action} request in status {record['status']} "
                        f"(allowed from: {_allowed(allowed)})")

    def recover_interrupted(self) -> None:
        """Jobs run in-process; if the server died mid-job the row is stuck.
        Mark it failed so a human can look (and retry/destroy)."""
        with self.repo._connect() as conn:
            conn.execute(
                "INSERT INTO chat_messages (conversation_id, role, content, created_at) "
                "SELECT conversation_id, 'assistant', ?, ? FROM conversations WHERE busy = 1",
                ("Generation was interrupted by a server restart. Please try again.", utcnow()),
            )
            conn.execute("UPDATE conversations SET busy = 0 WHERE busy = 1")
        stuck = {Status.PLANNING: Status.PLAN_FAILED,
                 Status.DEPLOYING: Status.DEPLOY_FAILED,
                 Status.DESTROYING: Status.DESTROY_FAILED}
        for from_status, to_status in stuck.items():
            for record in self.repo.list(status=from_status, limit=1000):
                message = (f"Interrupted by a server restart while {from_status.value}. "
                           "Check the cloud provider console before retrying.")
                if self.repo.transition(record["request_id"], [from_status], to_status, error=message):
                    self.repo.add_event(record["request_id"], "recovered", "system",
                                        {"from": from_status.value, "to": to_status.value})

    # ---------------------------------------------------------------- generate
    def generate(self, user_request: str, template_type: TemplateType, actor: str) -> dict[str, Any]:
        try:
            result = self.generator.generate(user_request, template_type)
        except Exception as exc:
            if isinstance(exc, LLMNotConfiguredError):
                raise Unavailable(str(exc)) from exc
            log.exception("Generation failed")
            raise BadGateway(f"Template generation failed: {exc}") from exc

        request_id = str(uuid.uuid4())
        status = Status.PENDING_REVIEW if result.passed else Status.VALIDATION_FAILED
        record = self.repo.create(
            request_id=request_id,
            user_request=user_request,
            template_type=template_type,
            status=status,
            template=result.template,
            template_sha256=sha256_text(result.template),
            generation_attempts=len(result.attempts),
            checks=result.summary(),
            requires_iam=requires_iam(result.template, template_type.value),
            error=None if result.passed else "Template failed validation/policy checks",
        )
        self.repo.add_event(request_id, "generated", actor, {
            "status": status.value, "attempts": len(result.attempts),
            "retrieval": result.context.method,
        })
        return record

    # -------------------------------------------------------------------- plan
    def start_plan(self, request_id: str, actor: str) -> dict[str, Any]:
        record = self.get(request_id)
        ok = self.repo.transition(
            request_id, PLANNABLE, Status.PLANNING,
            plan_summary=None, plan_output=None, plan_artifact_sha256=None,
            approved_by=None, approved_at=None, error=None,
        )
        if not ok:
            raise self._conflict(record, "plan", PLANNABLE)
        self.repo.add_event(request_id, "plan_started", actor)
        return self.get(request_id)

    def run_plan(self, request_id: str) -> None:
        record = self.get(request_id)
        try:
            result = self._runner(record).plan(record)
        except Exception as exc:
            log.warning("plan failed for %s: %s", request_id, exc)
            self.repo.transition(request_id, [Status.PLANNING], Status.PLAN_FAILED, error=str(exc))
            self.repo.add_event(request_id, "plan_failed", "system", {"error": str(exc)[:2000]})
            return
        self.repo.transition(
            request_id, [Status.PLANNING], Status.PLANNED,
            plan_summary=result.summary,
            plan_output=result.output,
            plan_artifact_sha256=result.artifact_sha256,
            change_set_id=result.change_set_id,
            stack_name=result.stack_name,
            requires_iam=record["requires_iam"] or result.requires_iam,
        )
        self.repo.add_event(request_id, "planned", "system", {
            k: result.summary.get(k) for k in ("create", "update", "delete", "iam_resources", "destructive")
        })

    # ----------------------------------------------------------------- approve
    def approve(self, request_id: str, body: ApproveRequest) -> dict[str, Any]:
        record = self.get(request_id)
        if record["status"] not in {s.value for s in APPROVABLE}:
            raise self._conflict(record, "approve", APPROVABLE)
        if record["requires_iam"] and not body.acknowledge_iam:
            iam = (record.get("plan_summary") or {}).get("iam_resources") or []
            raise Conflict("This plan creates or changes IAM resources "
                           f"({', '.join(iam) or 'see plan'}). Re-submit with "
                           "acknowledge_iam=true after reviewing them.")
        try:
            s3_path = self.store.archive(record, body.approved_by)
        except ArchiveError as exc:
            raise BadGateway(str(exc)) from exc

        ok = self.repo.transition(
            request_id, APPROVABLE, Status.APPROVED,
            approved_by=body.approved_by, approved_at=utcnow(), s3_path=s3_path,
        )
        if not ok:
            raise self._conflict(self.get(request_id), "approve", APPROVABLE)
        self.repo.add_event(request_id, "approved", body.approved_by, {
            "acknowledge_iam": body.acknowledge_iam, "comment": body.comment, "s3_path": s3_path,
        })
        return self.get(request_id)

    # ------------------------------------------------------------------ reject
    def reject(self, request_id: str, body: RejectRequest) -> dict[str, Any]:
        record = self.get(request_id)
        ok = self.repo.transition(request_id, REJECTABLE, Status.REJECTED,
                                  rejected_by=body.rejected_by, rejection_reason=body.reason)
        if not ok:
            raise self._conflict(record, "reject", REJECTABLE)
        self.repo.add_event(request_id, "rejected", body.rejected_by, {"reason": body.reason})
        self._runner(record).discard(record)
        return self.get(request_id)

    # ------------------------------------------------------------------ deploy
    def start_deploy(self, request_id: str, actor: str) -> dict[str, Any]:
        record = self.get(request_id)
        if not self.repo.transition(request_id, DEPLOYABLE, Status.DEPLOYING, error=None):
            raise self._conflict(record, "deploy", DEPLOYABLE)
        self.repo.add_event(request_id, "deploy_started", actor)
        return self.get(request_id)

    def run_deploy(self, request_id: str) -> None:
        record = self.get(request_id)
        try:
            result = self._runner(record).deploy(record)
        except Exception as exc:
            log.warning("deploy failed for %s: %s", request_id, exc)
            self.repo.transition(request_id, [Status.DEPLOYING], Status.DEPLOY_FAILED, error=str(exc))
            self.repo.add_event(request_id, "deploy_failed", "system", {"error": str(exc)[:2000]})
            return
        self.repo.transition(request_id, [Status.DEPLOYING], Status.DEPLOYED,
                             deployment={"output": result.output, **result.details,
                                         "deployed_at": utcnow()})
        self.repo.add_event(request_id, "deployed", "system", result.details)

    # ----------------------------------------------------------------- destroy
    def start_destroy(self, request_id: str, body: DestroyRequest) -> dict[str, Any]:
        record = self.get(request_id)
        if body.confirm != request_id:
            raise WorkflowError("`confirm` must equal the request_id")
        if not self.repo.transition(request_id, DESTROYABLE, Status.DESTROYING, error=None):
            raise self._conflict(record, "destroy", DESTROYABLE)
        self.repo.add_event(request_id, "destroy_started", body.requested_by)
        return self.get(request_id)

    def run_destroy(self, request_id: str) -> None:
        record = self.get(request_id)
        try:
            result = self._runner(record).destroy(record)
        except Exception as exc:
            log.warning("destroy failed for %s: %s", request_id, exc)
            self.repo.transition(request_id, [Status.DESTROYING], Status.DESTROY_FAILED, error=str(exc))
            self.repo.add_event(request_id, "destroy_failed", "system", {"error": str(exc)[:2000]})
            return
        self.repo.transition(request_id, [Status.DESTROYING], Status.DESTROYED,
                             deployment={**(record.get("deployment") or {}),
                                         "destroyed_at": utcnow(), "destroy_output": result.output})
        self.repo.add_event(request_id, "destroyed", "system")
