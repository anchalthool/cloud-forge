"""Checks that shell out to real tooling: terraform, cfn-lint and checkov."""

from __future__ import annotations

import json
import logging
from pathlib import Path

import yaml

from app.checks.base import ERROR, WARNING, Issue
from app.process import run

log = logging.getLogger(__name__)


def _tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])


# --------------------------------------------------------------------------- #
# terraform fmt / init / validate
# --------------------------------------------------------------------------- #
def terraform_env(plugin_cache_dir: Path) -> dict[str, str]:
    return {
        "TF_IN_AUTOMATION": "1",
        "TF_INPUT": "0",
        "TF_PLUGIN_CACHE_DIR": str(plugin_cache_dir),
        "CHECKPOINT_DISABLE": "1",
    }


def terraform_fmt(template: str, terraform_bin: str, timeout: int = 60) -> str:
    """Canonically format HCL. Returns the input unchanged if formatting fails
    (syntax errors are reported by the validate check instead)."""
    try:
        result = run([terraform_bin, "fmt", "-no-color", "-"], stdin=template, timeout=timeout)
    except Exception as exc:  # tool missing etc. Formatting is best-effort.
        log.debug("terraform fmt skipped: %s", exc)
        return template
    return result.stdout if result.ok and result.stdout.strip() else template


class TerraformValidateChecker:
    name = "terraform-validate"
    blocking = False

    def __init__(self, terraform_bin: str, plugin_cache_dir: Path, timeout: int):
        self.terraform_bin = terraform_bin
        self.plugin_cache_dir = plugin_cache_dir
        self.timeout = timeout

    def run(self, template: str, workdir: Path) -> list[Issue]:
        (workdir / "main.tf").write_text(template)
        env = terraform_env(self.plugin_cache_dir)

        init = run([self.terraform_bin, "init", "-backend=false", "-input=false", "-no-color"],
                   cwd=workdir, timeout=self.timeout, env=env)
        if not init.ok:
            return [Issue(check=self.name, severity=ERROR, rule="init",
                          message="terraform init failed:\n" + _tail(init.combined))]

        result = run([self.terraform_bin, "validate", "-json", "-no-color"],
                     cwd=workdir, timeout=self.timeout, env=env)
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError:
            if result.ok:
                return []
            return [Issue(check=self.name, severity=ERROR, rule="validate",
                          message=_tail(result.combined))]

        issues = []
        for diag in payload.get("diagnostics", []):
            message = diag.get("summary", "")
            if diag.get("detail"):
                message += f": {diag['detail']}"
            issues.append(Issue(
                check=self.name,
                severity=ERROR if diag.get("severity") == "error" else WARNING,
                message=message,
                rule="validate",
                line=(diag.get("range") or {}).get("start", {}).get("line"),
            ))
        if not payload.get("valid", result.ok) and not any(i.severity == ERROR for i in issues):
            issues.append(Issue(check=self.name, severity=ERROR, rule="validate",
                                message="terraform validate reported the configuration as invalid"))
        return issues


# --------------------------------------------------------------------------- #
# cfn-lint
# --------------------------------------------------------------------------- #
class CfnLintChecker:
    name = "cfn-lint"
    blocking = False

    def __init__(self, cfn_lint_bin: str, region: str, timeout: int):
        self.cfn_lint_bin = cfn_lint_bin
        self.region = region
        self.timeout = timeout

    def run(self, template: str, workdir: Path) -> list[Issue]:
        path = workdir / "template.yaml"
        path.write_text(template)
        result = run([self.cfn_lint_bin, "--format", "json", "--regions", self.region, "--", str(path)],
                     cwd=workdir, timeout=self.timeout)
        try:
            matches = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            return [Issue(check=self.name, severity=ERROR, rule="cfn-lint",
                          message="cfn-lint failed:\n" + _tail(result.combined))]

        issues = []
        for m in matches:
            level = str(m.get("Level", "")).lower()
            path_parts = (m.get("Location") or {}).get("Path") or []
            resource = path_parts[1] if len(path_parts) > 1 and path_parts[0] == "Resources" else None
            issues.append(Issue(
                check=self.name,
                severity=ERROR if level == "error" else WARNING,
                message=m.get("Message", ""),
                rule=(m.get("Rule") or {}).get("Id"),
                resource=resource,
                line=((m.get("Location") or {}).get("Start") or {}).get("LineNumber"),
            ))
        return issues


# --------------------------------------------------------------------------- #
# checkov (policy-as-code)
# --------------------------------------------------------------------------- #
def load_enforced_checks(path: Path, template_type: str) -> list[str]:
    data = yaml.safe_load(path.read_text()) or {}
    return [str(c) for c in data.get(template_type, [])]


class CheckovChecker:
    """Runs only the curated, enforced subset of Checkov policies (plus the
    custom org policies in policies/checkov/). Running every Checkov rule would
    fail almost any template on best-practice nits (access logging, CMK keys,
    replication...) and send the repair loop chasing noise."""

    name = "checkov"
    blocking = False

    def __init__(self, checkov_bin: str, template_type: str, check_ids: list[str],
                 custom_checks_dir: Path, timeout: int):
        self.checkov_bin = checkov_bin
        self.framework = template_type
        self.check_ids = check_ids
        self.custom_checks_dir = custom_checks_dir
        self.timeout = timeout

    def run(self, template: str, workdir: Path) -> list[Issue]:
        if not self.check_ids:
            return []
        filename = "main.tf" if self.framework == "terraform" else "template.yaml"
        path = workdir / filename
        path.write_text(template)
        cmd = [
            self.checkov_bin, "-f", str(path), "--framework", self.framework,
            "-o", "json", "--quiet", "--compact", "--skip-download",
            "--check", ",".join(self.check_ids),
        ]
        if self.custom_checks_dir.is_dir():
            cmd += ["--external-checks-dir", str(self.custom_checks_dir)]
        result = run(cmd, cwd=workdir, timeout=self.timeout,
                     env={"BC_SKIP_MAPPING": "TRUE", "CHECKOV_RUN_SCA_PACKAGE_SCAN_V2": "false"})

        try:
            payload = json.loads(result.stdout) if result.stdout.strip() else {}
        except json.JSONDecodeError:
            return [Issue(check=self.name, severity=ERROR, rule="checkov",
                          message="checkov failed:\n" + _tail(result.combined))]

        reports = payload if isinstance(payload, list) else [payload]
        issues = []
        for report in reports:
            for failed in (report.get("results") or {}).get("failed_checks", []):
                line_range = failed.get("file_line_range") or [None]
                issues.append(Issue(
                    check=self.name,
                    severity=ERROR,
                    message=failed.get("check_name", ""),
                    rule=failed.get("check_id"),
                    resource=failed.get("resource"),
                    line=line_range[0] or None,
                ))
        if result.returncode not in (0, 1) and not issues:
            issues.append(Issue(check=self.name, severity=ERROR, rule="checkov",
                                message="checkov exited abnormally:\n" + _tail(result.combined)))
        return issues
