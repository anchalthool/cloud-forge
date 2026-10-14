"""Runs the real validators. Each test is skipped if its tool isn't installed
(CI and the Docker image have all three)."""

import re

import pytest

from app.checks import build_checkers, formatter_for, run_checks
from app.checks.tools import CfnLintChecker, CheckovChecker, TerraformValidateChecker, load_enforced_checks
from app.config import PROJECT_ROOT
from app.models import TemplateType
from app.process import resolve_tool
from rag.knowledge import load_knowledge

needs_checkov = pytest.mark.skipif(resolve_tool("checkov") is None, reason="checkov not installed")
needs_cfn_lint = pytest.mark.skipif(resolve_tool("cfn-lint") is None, reason="cfn-lint not installed")
needs_terraform = pytest.mark.skipif(resolve_tool("terraform") is None, reason="terraform not installed")

FIXTURES = PROJECT_ROOT / "tests" / "fixtures"
EXAMPLES = [c for c in load_knowledge(PROJECT_ROOT / "knowledge") if c.kind == "example"]


def _checkov(settings, tt: str):
    return CheckovChecker(settings.checkov_bin, tt,
                          load_enforced_checks(settings.enforced_checks_file, tt),
                          settings.checkov_custom_checks_dir, 300)


@needs_checkov
def test_checkov_blocks_policy_violations(settings, tmp_path):
    issues = _checkov(settings, "cloudformation").run((FIXTURES / "bad_policy.yaml").read_text(), tmp_path)
    rules = {i.rule for i in issues}
    assert {"CKV2_ORG_2", "CKV_AWS_53", "CKV_AWS_24", "CKV_AWS_16", "CKV_AWS_17"} <= rules


@needs_checkov
def test_custom_terraform_policy_requires_explicit_encryption(settings, tmp_path):
    bare = 'provider "aws" {\n  region = "us-east-1"\n}\nresource "aws_s3_bucket" "b" {\n  bucket_prefix = "x-"\n}\n'
    rules = {i.rule for i in _checkov(settings, "terraform").run(bare, tmp_path)}
    assert {"CKV2_ORG_1", "CKV2_AWS_6"} <= rules


@needs_cfn_lint
def test_cfn_lint_reports_schema_errors(tmp_path):
    template = ('AWSTemplateFormatVersion: "2010-09-09"\nResources:\n  B:\n    Type: AWS::S3::Bucket\n'
                '    Properties:\n      BucketNam: x\n')
    issues = CfnLintChecker("cfn-lint", "us-east-1", 120).run(template, tmp_path)
    assert any(i.rule == "E3002" and i.resource == "B" for i in issues)


@needs_terraform
def test_terraform_validate_reports_errors(settings, tmp_path):
    checker = TerraformValidateChecker(settings.terraform_bin, settings.tf_plugin_cache_dir, 300)
    issues = checker.run((FIXTURES / "invalid.tf").read_text(), tmp_path)
    text = " ".join(i.message for i in issues)
    assert "not_a_real_argument" in text or "Unsupported argument" in text
    assert "aws_s3_bucket.missing" in text or "Reference to undeclared resource" in text


@pytest.mark.parametrize("chunk", EXAMPLES, ids=[c.source for c in EXAMPLES])
def test_every_knowledge_base_example_passes_all_checks(chunk, settings, tmp_path):
    """The examples are what the LLM imitates, so they must be compliant."""
    tt = TemplateType(chunk.template_type)
    needed = ["checkov"] + (["terraform"] if tt == TemplateType.terraform else ["cfn-lint"])
    missing = [t for t in needed if resolve_tool(t) is None]
    if missing:
        pytest.skip(f"missing tools: {missing}")
    code = re.search(r"```(?:hcl|yaml)\n(.*?)```", chunk.text, re.S).group(1)
    assert formatter_for(tt, settings)(code) == code, "example is not `terraform fmt`-clean"
    report = run_checks(build_checkers(tt, settings), code, tmp_path)
    assert report.passed, [i.for_prompt() for i in report.errors]
