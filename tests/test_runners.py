import pytest
from moto import mock_aws

from app.config import PROJECT_ROOT
from app.runners import CloudFormationRunner, RunnerError, TerraformRunner
from app.runners.base import sha256_text
from app.runners.cloudformation import stack_name_for
from app.runners.terraform import summarize_plan

S3_CFN = (PROJECT_ROOT / "tests/fixtures/s3.yaml")


# ------------------------------------------------------------------ terraform
def test_summarize_plan_counts_and_flags_iam():
    plan = {"resource_changes": [
        {"address": "aws_s3_bucket.b", "type": "aws_s3_bucket", "mode": "managed",
         "change": {"actions": ["create"]}},
        {"address": "aws_iam_role.r", "type": "aws_iam_role", "mode": "managed",
         "change": {"actions": ["create"]}},
        {"address": "aws_instance.i", "type": "aws_instance", "mode": "managed",
         "change": {"actions": ["delete", "create"]}},
        {"address": "data.aws_caller_identity.c", "type": "aws_caller_identity", "mode": "data",
         "change": {"actions": ["read"]}},
        {"address": "aws_sqs_queue.q", "type": "aws_sqs_queue", "mode": "managed",
         "change": {"actions": ["no-op"]}},
    ]}
    s = summarize_plan(plan)
    assert (s["create"], s["replace"], s["no_op"]) == (2, 1, 1)
    assert s["iam_resources"] == ["aws_iam_role.r"]
    assert s["destructive"] is True
    assert len(s["resources"]) == 3


def _tf_record(template="x"):
    return {"request_id": "req-1", "template": template, "template_sha256": sha256_text(template),
            "plan_artifact_sha256": "deadbeef"}


def test_terraform_deploy_refuses_without_saved_plan(settings):
    with pytest.raises(RunnerError, match="Saved plan not found"):
        TerraformRunner(settings).deploy(_tf_record())


def test_terraform_deploy_refuses_tampered_template(settings):
    runner = TerraformRunner(settings)
    wd = runner.workdir("req-1")
    wd.mkdir(parents=True)
    (wd / "main.tf").write_text("tampered")
    (wd / "tfplan").write_bytes(b"plan")
    with pytest.raises(RunnerError, match="main.tf changed"):
        runner.deploy(_tf_record("original"))


def test_terraform_deploy_refuses_tampered_plan(settings):
    runner = TerraformRunner(settings)
    wd = runner.workdir("req-1")
    wd.mkdir(parents=True)
    (wd / "main.tf").write_text("x")
    (wd / "tfplan").write_bytes(b"a different plan")
    with pytest.raises(RunnerError, match="saved plan changed"):
        runner.deploy(_tf_record("x"))


# ------------------------------------------------------------- cloudformation
@pytest.fixture
def cfn_record():
    return {"request_id": "11111111-2222-3333-4444-555555555555",
            "template": S3_CFN.read_text(), "change_set_id": None, "stack_name": None}


@mock_aws
def test_cloudformation_plan_deploy_destroy(settings, cfn_record):
    runner = CloudFormationRunner(settings)

    plan = runner.plan(cfn_record)
    assert plan.stack_name == stack_name_for(cfn_record["request_id"])
    assert plan.change_set_id
    assert plan.summary["create"] == 1
    assert plan.summary["capabilities"] == []
    assert plan.requires_iam is False

    record = {**cfn_record, "change_set_id": plan.change_set_id, "stack_name": plan.stack_name}
    result = runner.deploy(record)
    assert "CREATE_COMPLETE" in result.output
    assert result.details["stack_id"]
    # (moto doesn't populate Outputs for change-set-created stacks; real AWS does.)

    runner.destroy(record)
    stacks = runner.client.list_stacks()["StackSummaries"]
    assert stacks[0]["StackStatus"] == "DELETE_COMPLETE"


@mock_aws
def test_cloudformation_refuses_existing_stack(settings, cfn_record):
    runner = CloudFormationRunner(settings)
    plan = runner.plan(cfn_record)
    runner.deploy({**cfn_record, "change_set_id": plan.change_set_id, "stack_name": plan.stack_name})
    with pytest.raises(RunnerError, match="already exists"):
        runner.plan(cfn_record)
