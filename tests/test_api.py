from app.models import ApproveRequest, Status, TemplateType
from tests.conftest import BAD_TF, HEADERS, IAM_TF


def generate(client, request="private S3 bucket for logs", template_type="terraform"):
    r = client.post("/templates", headers=HEADERS,
                    json={"request": request, "template_type": template_type})
    assert r.status_code == 201, r.text
    return r.json()


def plan(client, rid):
    r = client.post(f"/templates/{rid}/plan", headers=HEADERS)
    assert r.status_code == 202, r.text
    # BackgroundTasks run before TestClient returns, so the plan is done.
    return client.get(f"/templates/{rid}", headers=HEADERS).json()


def approve(client, rid, **extra):
    return client.post(f"/templates/{rid}/approve", headers=HEADERS,
                       json={"approved_by": "alice", **extra})


# --------------------------------------------------------------------- auth
def test_health_is_public(client):
    assert client.get("/health").json()["status"] == "ok"


def test_requires_api_key(client):
    assert client.get("/templates").status_code == 401
    assert client.get("/templates", headers={"X-API-Key": "wrong"}).status_code == 401


def test_fails_closed_without_configured_key(client, settings):
    settings.api_key = None
    assert client.get("/templates", headers=HEADERS).status_code == 503


# ---------------------------------------------------------------- happy path
def test_full_lifecycle(client, runner):
    rec = generate(client)
    rid = rec["request_id"]
    assert rec["status"] == Status.PENDING_REVIEW
    assert rec["checks"]["passed"] is True
    assert rec["requires_iam"] is False

    rec = plan(client, rid)
    assert rec["status"] == Status.PLANNED
    assert rec["plan_summary"]["create"] == 3

    r = approve(client, rid)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == Status.APPROVED
    assert r.json()["approved_by"] == "alice"

    r = client.post(f"/templates/{rid}/deploy", headers=HEADERS)
    assert r.status_code == 202
    rec = client.get(f"/templates/{rid}", headers=HEADERS).json()
    assert rec["status"] == Status.DEPLOYED
    assert rec["deployment"]["outputs"] == {"bucket_name": "b-1"}

    r = client.post(f"/templates/{rid}/destroy", headers=HEADERS,
                    json={"confirm": rid, "requested_by": "alice"})
    assert r.status_code == 202
    assert client.get(f"/templates/{rid}", headers=HEADERS).json()["status"] == Status.DESTROYED

    events = [e["event"] for e in client.get(f"/templates/{rid}/events", headers=HEADERS).json()]
    assert events == ["generated", "plan_started", "planned", "approved",
                      "deploy_started", "deployed", "destroy_started", "destroyed"]
    assert [c[0] for c in runner.calls] == ["plan", "deploy", "destroy"]


# ------------------------------------------------------- approval enforcement
def test_cannot_deploy_without_approval(client, runner):
    rid = generate(client)["request_id"]
    assert client.post(f"/templates/{rid}/deploy", headers=HEADERS).status_code == 409
    plan(client, rid)
    r = client.post(f"/templates/{rid}/deploy", headers=HEADERS)
    assert r.status_code == 409
    assert "allowed from: APPROVED" in r.json()["detail"]
    assert ("deploy", rid) not in runner.calls


def test_cannot_approve_before_plan(client):
    rid = generate(client)["request_id"]
    r = approve(client, rid)
    assert r.status_code == 409


def test_cannot_deploy_twice(client, workflow):
    rid = generate(client)["request_id"]
    plan(client, rid)
    approve(client, rid)
    workflow.start_deploy(rid, "a")          # first caller wins
    r = client.post(f"/templates/{rid}/deploy", headers=HEADERS)
    assert r.status_code == 409


def test_replanning_revokes_approval(client):
    rid = generate(client)["request_id"]
    plan(client, rid)
    approve(client, rid)
    # Approved requests can't be re-planned (that would swap the reviewed plan)...
    assert client.post(f"/templates/{rid}/plan", headers=HEADERS).status_code == 409


def test_plan_failure_is_recorded(client, runner):
    runner.fail["plan"] = "terraform plan failed: InvalidClientTokenId"
    rid = generate(client)["request_id"]
    rec = plan(client, rid)
    assert rec["status"] == Status.PLAN_FAILED
    assert "InvalidClientTokenId" in rec["error"]
    rec = plan(client, rid)  # can retry
    assert rec["status"] == Status.PLAN_FAILED


def test_deploy_failure_allows_destroy(client, runner):
    runner.fail["deploy"] = "apply failed halfway"
    rid = generate(client)["request_id"]
    plan(client, rid)
    approve(client, rid)
    client.post(f"/templates/{rid}/deploy", headers=HEADERS)
    rec = client.get(f"/templates/{rid}", headers=HEADERS).json()
    assert rec["status"] == Status.DEPLOY_FAILED
    r = client.post(f"/templates/{rid}/destroy", headers=HEADERS,
                    json={"confirm": rid, "requested_by": "alice"})
    assert r.status_code == 202


# ----------------------------------------------------------------------- IAM
def test_iam_changes_require_acknowledgement(client, llm, runner):
    llm.replies = [IAM_TF]
    runner.requires_iam = True
    rec = generate(client, "an EC2 instance role")
    rid = rec["request_id"]
    assert rec["requires_iam"] is True
    plan(client, rid)

    r = approve(client, rid)
    assert r.status_code == 409
    assert "aws_iam_role.app" in r.json()["detail"]

    r = approve(client, rid, acknowledge_iam=True)
    assert r.status_code == 200
    assert r.json()["status"] == Status.APPROVED


# ------------------------------------------------------------ misc lifecycle
def test_validation_failure_cannot_be_planned_but_can_be_rejected(client, llm, runner):
    llm.replies = [BAD_TF]
    rec = generate(client, "ssh box")
    rid = rec["request_id"]
    assert rec["status"] == Status.VALIDATION_FAILED
    assert rec["checks"]["errors"]
    assert client.post(f"/templates/{rid}/plan", headers=HEADERS).status_code == 409

    r = client.post(f"/templates/{rid}/reject", headers=HEADERS,
                    json={"rejected_by": "bob", "reason": "insecure"})
    assert r.status_code == 200
    assert r.json()["status"] == Status.REJECTED
    assert ("discard", rid) in runner.calls


def test_destroy_requires_confirmation(client):
    rid = generate(client)["request_id"]
    plan(client, rid)
    approve(client, rid)
    client.post(f"/templates/{rid}/deploy", headers=HEADERS)
    r = client.post(f"/templates/{rid}/destroy", headers=HEADERS,
                    json={"confirm": "oops", "requested_by": "alice"})
    assert r.status_code == 400


def test_unknown_request_is_404(client):
    assert client.get("/templates/nope", headers=HEADERS).status_code == 404
    assert client.post("/templates/nope/plan", headers=HEADERS).status_code == 404


def test_list_filters_by_status(client):
    a = generate(client)["request_id"]
    generate(client)
    plan(client, a)
    planned = client.get("/templates?status=PLANNED", headers=HEADERS).json()
    assert [r["request_id"] for r in planned] == [a]


def test_interrupted_jobs_are_recovered(workflow):
    rec = workflow.generate("bucket", TemplateType.terraform, "t")
    rid = rec["request_id"]
    workflow.start_plan(rid, "t")
    workflow.run_plan(rid)
    workflow.approve(rid, ApproveRequest(approved_by="a"))
    workflow.start_deploy(rid, "t")          # ...and the server dies here
    workflow.recover_interrupted()
    rec = workflow.get(rid)
    assert rec["status"] == Status.DEPLOY_FAILED
    assert "Interrupted" in rec["error"]
