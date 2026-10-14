"""Validation + policy pipeline for generated templates.

Order matters: the static check is *blocking*, so a template containing an
`external` data source, provisioner or remote module never reaches
`terraform init`.

    terraform:      static -> terraform-validate -> checkov
    cloudformation: static -> cfn-lint -> checkov
"""

from __future__ import annotations

from app.checks.base import Checker, CheckReport, Issue, run_checks
from app.checks.static import CloudFormationStaticChecker, TerraformStaticChecker
from app.checks.tools import (
    CfnLintChecker,
    CheckovChecker,
    TerraformValidateChecker,
    load_enforced_checks,
    terraform_fmt,
)
from app.config import Settings
from app.models import TemplateType

__all__ = ["CheckReport", "Checker", "Issue", "build_checkers", "run_checks", "formatter_for"]


def build_checkers(template_type: TemplateType, settings: Settings) -> list[Checker]:
    check_ids = load_enforced_checks(settings.enforced_checks_file, template_type.value)
    checkov = CheckovChecker(
        settings.checkov_bin, template_type.value, check_ids,
        settings.checkov_custom_checks_dir, settings.validate_timeout_seconds,
    )
    if template_type == TemplateType.terraform:
        return [
            TerraformStaticChecker(settings.aws_region),
            TerraformValidateChecker(settings.terraform_bin, settings.tf_plugin_cache_dir,
                                     settings.validate_timeout_seconds),
            checkov,
        ]
    return [
        CloudFormationStaticChecker(),
        CfnLintChecker(settings.cfn_lint_bin, settings.aws_region, settings.validate_timeout_seconds),
        checkov,
    ]


def formatter_for(template_type: TemplateType, settings: Settings):
    if template_type == TemplateType.terraform:
        return lambda text: terraform_fmt(text, settings.terraform_bin)
    return lambda text: text
