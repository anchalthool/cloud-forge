"""Domain enums, the request lifecycle, and API schemas."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class TemplateType(StrEnum):
    terraform = "terraform"
    cloudformation = "cloudformation"


class Status(StrEnum):
    PENDING_REVIEW = "PENDING_REVIEW"        # generated and passed every check
    VALIDATION_FAILED = "VALIDATION_FAILED"  # still failing checks after all repair attempts
    PLANNING = "PLANNING"                    # terraform plan / change set being created
    PLANNED = "PLANNED"                      # plan ready for a human to review
    PLAN_FAILED = "PLAN_FAILED"
    APPROVED = "APPROVED"                    # a human approved this exact plan
    REJECTED = "REJECTED"
    DEPLOYING = "DEPLOYING"
    DEPLOYED = "DEPLOYED"
    DEPLOY_FAILED = "DEPLOY_FAILED"
    DESTROYING = "DESTROYING"
    DESTROYED = "DESTROYED"
    DESTROY_FAILED = "DESTROY_FAILED"


# Which states each action may start from. Enforced atomically in the DB, so two
# concurrent /deploy calls cannot both win.
PLANNABLE = (Status.PENDING_REVIEW, Status.PLANNED, Status.PLAN_FAILED)
APPROVABLE = (Status.PLANNED,)
REJECTABLE = (Status.PENDING_REVIEW, Status.VALIDATION_FAILED, Status.PLANNED, Status.PLAN_FAILED)
DEPLOYABLE = (Status.APPROVED,)
DESTROYABLE = (Status.DEPLOYED, Status.DEPLOY_FAILED, Status.DESTROY_FAILED)


# --------------------------------------------------------------------------- #
# API request bodies
# --------------------------------------------------------------------------- #
class GenerateRequest(BaseModel):
    request: str = Field(..., min_length=5, max_length=4000,
                         examples=["Create a private S3 bucket for application logs"])
    template_type: TemplateType


class ApproveRequest(BaseModel):
    approved_by: str = Field(..., min_length=1, max_length=200)
    acknowledge_iam: bool = Field(
        False,
        description="Must be true when the plan creates or changes IAM resources.",
    )
    comment: str | None = Field(None, max_length=2000)


class RejectRequest(BaseModel):
    rejected_by: str = Field(..., min_length=1, max_length=200)
    reason: str = Field(..., min_length=1, max_length=2000)


class DestroyRequest(BaseModel):
    confirm: str = Field(..., description="Must equal the request_id, as a typo guard.")
    requested_by: str = Field(..., min_length=1, max_length=200)


# --------------------------------------------------------------------------- #
# API responses
# --------------------------------------------------------------------------- #
class RequestView(BaseModel):
    request_id: str
    user_request: str
    template_type: TemplateType
    status: Status
    template: str | None = None
    generation_attempts: int = 0
    checks: dict[str, Any] | None = None
    requires_iam: bool = False
    plan_summary: dict[str, Any] | None = None
    plan_output: str | None = None
    stack_name: str | None = None
    approved_by: str | None = None
    approved_at: str | None = None
    rejected_by: str | None = None
    rejection_reason: str | None = None
    s3_path: str | None = None
    deployment: dict[str, Any] | None = None
    error: str | None = None
    created_at: str
    updated_at: str


class EventView(BaseModel):
    created_at: str
    event: str
    actor: str | None = None
    detail: dict[str, Any] | None = None
