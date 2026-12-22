"""CloudForge API.

All endpoints except /health require the `X-API-Key` header. Long-running
cloud operations (plan, deploy, destroy) return 202 immediately and run in
the background. Poll `GET /templates/{id}` for the result.
"""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, Depends, FastAPI, Query, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.chat import install_chat
from app.config import PROJECT_ROOT, get_settings
from app.container import build_workflow
from app.models import (
    ApproveRequest,
    DestroyRequest,
    EventView,
    GenerateRequest,
    RejectRequest,
    RequestView,
    Status,
)
from app.process import resolve_tool
from app.security import require_api_key
from app.workflow import Workflow, WorkflowError

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("cloudforge")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(app.state, "workflow", None) is None:
        settings = get_settings()
        if settings.demo_mode:
            from app.demo import build_demo_workflow

            log.warning("DEMO MODE: scripted LLM, simulated AWS. Nothing is deployed.")
            app.state.workflow = build_demo_workflow(settings)
        else:
            app.state.workflow = build_workflow(settings)
    app.state.workflow.recover_interrupted()
    yield


app = FastAPI(
    title="CloudForge",
    description="Natural language to reviewed, policy-checked, deployable AWS infrastructure.",
    version="2.0.0",
    lifespan=lifespan,
)


# The review console (static HTML/CSS/JS, no build step). It holds no data
# itself; every API call it makes still needs the X-API-Key.
app.mount("/ui", StaticFiles(directory=PROJECT_ROOT / "app" / "static", html=True), name="ui")


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/ui/")


def get_workflow(request: Request) -> Workflow:
    return request.app.state.workflow


install_chat(app, get_workflow)


@app.exception_handler(WorkflowError)
async def workflow_error_handler(_: Request, exc: WorkflowError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


def _view(record: dict) -> RequestView:
    return RequestView(**{k: v for k, v in record.items() if k in RequestView.model_fields})


# --------------------------------------------------------------------------- #
@app.get("/health", tags=["meta"])
def health():
    settings = get_settings()
    demo = {"demo_mode": True, "demo_api_key": settings.api_key} if settings.demo_mode else {}
    return {
        "status": "ok",
        "region": settings.aws_region,
        **demo,
        "auth_configured": bool(settings.api_key),
        "llm_configured": bool(settings.google_api_key),
        "tools": {
            "terraform": resolve_tool(settings.terraform_bin) is not None,
            "cfn-lint": resolve_tool(settings.cfn_lint_bin) is not None,
            "checkov": resolve_tool(settings.checkov_bin) is not None,
        },
        "s3_archive": bool(settings.s3_bucket_name),
        "remote_state": bool(settings.tf_state_bucket),
    }


@app.post("/templates", response_model=RequestView, status_code=status.HTTP_201_CREATED,
          tags=["templates"])
def generate_template(
    body: GenerateRequest,
    wf: Workflow = Depends(get_workflow),
    actor: str = Depends(require_api_key),
):
    """Generate a template, then validate, policy-check and auto-repair it.
    Ends in PENDING_REVIEW (passed) or VALIDATION_FAILED (see `checks`)."""
    return _view(wf.generate(body.request, body.template_type, actor))


@app.get("/templates", response_model=list[RequestView], tags=["templates"])
def list_templates(
    status_filter: Status | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=500),
    wf: Workflow = Depends(get_workflow),
    _: str = Depends(require_api_key),
):
    return [_view(r) for r in wf.repo.list(status=status_filter, limit=limit)]


@app.get("/templates/{request_id}", response_model=RequestView, tags=["templates"])
def get_template(request_id: str, wf: Workflow = Depends(get_workflow),
                 _: str = Depends(require_api_key)):
    return _view(wf.get(request_id))


@app.get("/templates/{request_id}/events", response_model=list[EventView], tags=["templates"])
def get_events(request_id: str, wf: Workflow = Depends(get_workflow),
               _: str = Depends(require_api_key)):
    wf.get(request_id)
    return wf.repo.events(request_id)


@app.post("/templates/{request_id}/plan", response_model=RequestView,
          status_code=status.HTTP_202_ACCEPTED, tags=["lifecycle"])
def plan_template(request_id: str, background: BackgroundTasks,
                  wf: Workflow = Depends(get_workflow), actor: str = Depends(require_api_key)):
    """Run `terraform plan -out` / create a CloudFormation change set.
    PLANNING -> PLANNED | PLAN_FAILED."""
    record = wf.start_plan(request_id, actor)
    background.add_task(wf.run_plan, request_id)
    return _view(record)


@app.post("/templates/{request_id}/approve", response_model=RequestView, tags=["lifecycle"])
def approve_template(request_id: str, body: ApproveRequest,
                     wf: Workflow = Depends(get_workflow), _: str = Depends(require_api_key)):
    """Approve the reviewed plan. Only allowed from PLANNED. IAM changes need
    `acknowledge_iam: true`."""
    return _view(wf.approve(request_id, body))


@app.post("/templates/{request_id}/reject", response_model=RequestView, tags=["lifecycle"])
def reject_template(request_id: str, body: RejectRequest,
                    wf: Workflow = Depends(get_workflow), _: str = Depends(require_api_key)):
    return _view(wf.reject(request_id, body))


@app.post("/templates/{request_id}/deploy", response_model=RequestView,
          status_code=status.HTTP_202_ACCEPTED, tags=["lifecycle"])
def deploy_template(request_id: str, background: BackgroundTasks,
                    wf: Workflow = Depends(get_workflow), actor: str = Depends(require_api_key)):
    """Apply the approved plan. Only allowed from APPROVED.
    DEPLOYING -> DEPLOYED | DEPLOY_FAILED."""
    record = wf.start_deploy(request_id, actor)
    background.add_task(wf.run_deploy, request_id)
    return _view(record)


@app.post("/templates/{request_id}/destroy", response_model=RequestView,
          status_code=status.HTTP_202_ACCEPTED, tags=["lifecycle"])
def destroy_template(request_id: str, body: DestroyRequest, background: BackgroundTasks,
                     wf: Workflow = Depends(get_workflow), _: str = Depends(require_api_key)):
    """Tear down deployed infrastructure. `confirm` must equal the request_id."""
    record = wf.start_destroy(request_id, body)
    background.add_task(wf.run_destroy, request_id)
    return _view(record)
