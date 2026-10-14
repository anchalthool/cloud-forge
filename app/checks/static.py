"""Fast, dependency-free guardrails that run before any external tool.

These close the gaps that matter most when an LLM writes infrastructure code
from untrusted input:

* Terraform can execute arbitrary code at *plan* time via the `external`
  data source, and at apply time via provisioners. Remote modules download
  arbitrary code, and `file()` / `source` / `filename` can read or upload
  files from the server. Resource types are therefore allowlisted (aws_*,
  random_*), and all of the above is rejected.
* CloudFormation custom resources, macros/transforms and nested stacks run
  code or pull in templates that were never reviewed. All rejected.
* Hard-coded secrets and wildcard admin IAM policies are rejected.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from app.checks.base import ERROR, Issue
from app.risk import TemplateParseError, load_cfn, tf_blocks

NAME = "static"


# --------------------------------------------------------------------------- #
# Terraform
# --------------------------------------------------------------------------- #
_TF_FORBIDDEN: list[tuple[str, str]] = [
    (r'data\s+"external"',
     "The `external` data source runs arbitrary programs during plan; it is not allowed."),
    (r'data\s+"http"',
     "The `http` data source can exfiltrate data during plan; it is not allowed."),
    (r'provisioner\s+"[^"]+"',
     "Provisioners run arbitrary commands; they are not allowed."),
    (r'^\s*module\s+"',
     "Modules are not allowed: remote module sources download unreviewed code. "
     "Write the resources inline."),
    (r"\b(file|fileset|filebase64|filebase64sha256|filebase64sha512|filemd5|filesha1|"
     r"filesha256|filesha512|templatefile)\s*\(",
     "Reading files from the local filesystem is not allowed. Inline the content "
     "(heredoc / jsonencode) instead."),
    (r'^\s*(source_file|source_dir)\s*=',
     "archive_file may only package inline `source { content = ... }` blocks, "
     "not files from the local filesystem."),
]

# Allowlist (not blocklist) of resource / data source types. Anything from
# another provider - local, null, external, http, tls, ... - is rejected.
_TF_ALLOWED_TYPE_PREFIXES = ("aws_", "random_")
_TF_ALLOWED_DATA_SOURCES = {"archive_file"}
_TF_ALLOWED_PROVIDER_SOURCES = {"hashicorp/aws", "hashicorp/random", "hashicorp/archive"}
_TF_ALLOWED_PROVIDERS = {"aws", "random", "archive"}

_TF_BLOCK_TYPE = re.compile(r'^\s*(resource|data)\s+"([A-Za-z0-9_-]+)"', re.MULTILINE)
_TF_SOURCE_ATTR = re.compile(r'^\s*source\s*=\s*"([^"]*)"', re.MULTILINE)
_TF_FILENAME_ATTR = re.compile(r'^\s*filename\s*=\s*(.+?)\s*$', re.MULTILINE)
_TF_OUTPUT_PATH_ATTR = re.compile(r'^\s*output_path\s*=\s*"([^"]*)"', re.MULTILINE)
_TF_HARDCODED_SECRET = re.compile(
    r'^\s*(password|master_password|secret_key|access_key|secret_string)\s*=\s*"(?!\$\{)[^"]+"',
    re.MULTILINE,
)


class TerraformStaticChecker:
    name = NAME
    blocking = True

    def __init__(self, region: str):
        self.region = region

    def run(self, template: str, workdir: Path) -> list[Issue]:
        issues: list[Issue] = []

        def err(message: str, rule: str, line: int | None = None) -> None:
            issues.append(Issue(check=self.name, severity=ERROR, message=message, rule=rule, line=line))

        if not template.strip():
            err("Template is empty.", "empty")
            return issues

        for pattern, message in _TF_FORBIDDEN:
            for m in re.finditer(pattern, template, re.MULTILINE):
                err(message, "forbidden-construct", _line(template, m.start()))

        for m in _TF_BLOCK_TYPE.finditer(template):
            kind, rtype = m.groups()
            allowed = rtype.startswith(_TF_ALLOWED_TYPE_PREFIXES) or (
                kind == "data" and rtype in _TF_ALLOWED_DATA_SOURCES
            )
            if not allowed:
                err(f'{kind} "{rtype}" is not allowed. Only AWS (aws_*) and random_* '
                    "resources, plus the archive_file data source, may be used.",
                    "type-allowlist", _line(template, m.start()))

        for m in _TF_SOURCE_ATTR.finditer(template):
            if m.group(1) not in _TF_ALLOWED_PROVIDER_SOURCES:
                err(f'`source = "{m.group(1)}"` is not allowed. Local file uploads and '
                    "non-allowlisted providers are blocked.",
                    "source-allowlist", _line(template, m.start()))

        # Inside archive_file, `source { filename = "index.py" }` is just the
        # name inside the zip, so those blocks are excluded from this check.
        scrubbed = template
        for body in tf_blocks(template, r'data\s+"archive_file"\s+"[^"]+"'):
            scrubbed = scrubbed.replace(body, "")
        for m in _TF_FILENAME_ATTR.finditer(scrubbed):
            if not re.fullmatch(r"data\.archive_file\.[A-Za-z0-9_-]+\.output_path", m.group(1)):
                err(f"`filename = {m.group(1)}` is not allowed: it must reference "
                    "data.archive_file.<name>.output_path (no arbitrary local paths).", "filename")

        for m in _TF_OUTPUT_PATH_ATTR.finditer(template):
            path = m.group(1)
            if not path.startswith("${path.module}/") or ".." in path:
                err('archive_file output_path must be inside "${path.module}/" '
                    "with no '..'.", "output-path", _line(template, m.start()))

        for m in re.finditer(r'^\s*provider\s+"([A-Za-z0-9_-]+)"', template, re.MULTILINE):
            if m.group(1) not in _TF_ALLOWED_PROVIDERS:
                err(f"Provider '{m.group(1)}' is not allowed (allowed: "
                    f"{', '.join(sorted(_TF_ALLOWED_PROVIDERS))}).",
                    "provider-allowlist", _line(template, m.start()))

        for body in tf_blocks(template, r"terraform"):
            if re.search(r'^\s*(backend\s+"|cloud\s*\{)', body, re.MULTILINE):
                err("Do not declare a backend or cloud block; state storage is managed by the platform.",
                    "no-backend")

        aws_providers = tf_blocks(template, r'provider\s+"aws"')
        if not aws_providers:
            err(f'Missing `provider "aws"` block with region = "{self.region}".', "provider-aws")
        for body in aws_providers:
            region = re.search(r'^\s*region\s*=\s*"([^"]+)"', body, re.MULTILINE)
            if not region or region.group(1) != self.region:
                err(f'The aws provider must set region = "{self.region}".', "provider-region")

        for m in _TF_HARDCODED_SECRET.finditer(template):
            err(f"Hard-coded secret in `{m.group(1)}`. Use `manage_master_user_password = true`, "
                "a `random_password` resource, or a Secrets Manager reference instead.",
                "hardcoded-secret", _line(template, m.start()))
        return issues


# --------------------------------------------------------------------------- #
# CloudFormation
# --------------------------------------------------------------------------- #
_CFN_FORBIDDEN_TYPES = {
    "AWS::CloudFormation::CustomResource": "Custom resources invoke arbitrary Lambda code.",
    "AWS::CloudFormation::Macro": "Macros transform templates with arbitrary code.",
    "AWS::CloudFormation::Stack": "Nested stacks load templates that were not reviewed.",
}
_CFN_SECRET_PROPS = {"MasterUserPassword", "Password", "SecretString"}


class CloudFormationStaticChecker:
    name = NAME
    blocking = True

    def run(self, template: str, workdir: Path) -> list[Issue]:
        issues: list[Issue] = []

        def err(message: str, rule: str, resource: str | None = None) -> None:
            issues.append(Issue(check=self.name, severity=ERROR, message=message,
                                rule=rule, resource=resource))

        try:
            doc = load_cfn(template)
        except TemplateParseError as exc:
            err(str(exc), "parse")
            return issues

        resources = doc.get("Resources")
        if not isinstance(resources, dict) or not resources:
            err("Template must contain a non-empty `Resources` section.", "resources")
            return issues

        if "Transform" in doc:
            err("`Transform` (SAM / macros) is not allowed; write plain CloudFormation resources.",
                "no-transform")

        for logical_id, res in resources.items():
            if not isinstance(res, dict):
                err("Resource must be a mapping.", "resource-shape", logical_id)
                continue
            rtype = str(res.get("Type", ""))
            if rtype in _CFN_FORBIDDEN_TYPES:
                err(f"{rtype} is not allowed: {_CFN_FORBIDDEN_TYPES[rtype]}", "forbidden-type", logical_id)
            elif rtype.startswith("Custom::"):
                err("Custom resources invoke arbitrary Lambda code; not allowed.",
                    "forbidden-type", logical_id)

            props = res.get("Properties") or {}
            for key, value in _walk(props):
                if key in _CFN_SECRET_PROPS and isinstance(value, str) and not value.startswith("{{resolve:"):
                    err(f"Hard-coded secret in `{key}`. Use ManageMasterUserPassword, "
                        "GenerateSecretString, or a '{{resolve:secretsmanager:...}}' reference.",
                        "hardcoded-secret", logical_id)

            for statement in _iam_statements(props):
                if statement.get("Effect") != "Allow":
                    continue
                actions = statement.get("Action")
                actions = actions if isinstance(actions, list) else [actions]
                if any(a in ("*", "*:*") for a in actions):
                    err('IAM statement allows Action "*". Grant only the specific actions needed.',
                        "iam-wildcard-action", logical_id)
        return issues


# --------------------------------------------------------------------------- #
def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _walk(node: Any):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


def _iam_statements(node: Any):
    for key, value in _walk(node):
        if key == "Statement":
            for stmt in value if isinstance(value, list) else [value]:
                if isinstance(stmt, dict):
                    yield stmt
