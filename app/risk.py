"""Template parsing helpers and high-risk resource detection.

The approval step requires an explicit `acknowledge_iam=true` whenever a
template creates or changes IAM resources, and CloudFormation capabilities
are derived from the template instead of always being granted.
"""

from __future__ import annotations

import re
from typing import Any

import yaml


# --------------------------------------------------------------------------- #
# CloudFormation
# --------------------------------------------------------------------------- #
class _CfnLoader(yaml.SafeLoader):
    """SafeLoader that understands CloudFormation short-form tags
    (!Ref, !Sub, !GetAtt, ...) by turning them into {"Fn::X": value}."""


def _cfn_tag(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.ScalarNode):
        value: Any = loader.construct_scalar(node)
    elif isinstance(node, yaml.SequenceNode):
        value = loader.construct_sequence(node, deep=True)
    else:
        value = loader.construct_mapping(node, deep=True)
    if tag_suffix == "Ref":
        return {"Ref": value}
    if tag_suffix == "GetAtt" and isinstance(value, str):
        value = value.split(".", 1)
    return {f"Fn::{tag_suffix}": value}


_CfnLoader.add_multi_constructor("!", _cfn_tag)


class TemplateParseError(ValueError):
    pass


def load_cfn(text: str) -> dict[str, Any]:
    try:
        data = yaml.load(text, Loader=_CfnLoader)  # noqa: S506 - SafeLoader subclass
    except yaml.YAMLError as exc:
        raise TemplateParseError(f"Invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise TemplateParseError("Template must be a YAML mapping")
    return data


# Properties that give an IAM resource a custom physical name; CloudFormation
# requires CAPABILITY_NAMED_IAM when any of these are set.
_IAM_NAME_PROPS = {
    "RoleName", "ManagedPolicyName", "PolicyName", "UserName",
    "GroupName", "InstanceProfileName",
}


def cfn_iam_resources(template: dict[str, Any]) -> list[str]:
    resources = template.get("Resources") or {}
    return [
        f"{logical_id} ({res.get('Type')})"
        for logical_id, res in resources.items()
        if isinstance(res, dict) and str(res.get("Type", "")).startswith("AWS::IAM::")
    ]


def cfn_capabilities(template: dict[str, Any]) -> list[str]:
    """Least capabilities needed for this template (none if no IAM)."""
    resources = template.get("Resources") or {}
    iam = [
        r for r in resources.values()
        if isinstance(r, dict) and str(r.get("Type", "")).startswith("AWS::IAM::")
    ]
    if not iam:
        return []
    named = any(_IAM_NAME_PROPS & set((r.get("Properties") or {}).keys()) for r in iam)
    return ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"] if named else ["CAPABILITY_IAM"]


# --------------------------------------------------------------------------- #
# Terraform
# --------------------------------------------------------------------------- #
_TF_RESOURCE = re.compile(r'^\s*resource\s+"([A-Za-z0-9_]+)"\s+"([A-Za-z0-9_-]+)"', re.MULTILINE)


def tf_resources(hcl: str) -> list[tuple[str, str]]:
    return _TF_RESOURCE.findall(hcl)


def tf_iam_resources(hcl: str) -> list[str]:
    return [f"{t}.{n}" for t, n in tf_resources(hcl) if t.startswith("aws_iam_")]


def tf_blocks(hcl: str, header: str) -> list[str]:
    """Return the bodies of top-level blocks whose header matches the regex
    `header` (e.g. r'provider\\s+"aws"'). Brace matching skips quoted
    strings and comments, which is enough for well-formed generated HCL."""
    bodies = []
    for match in re.finditer(rf"^\s*{header}\s*\{{", hcl, re.MULTILINE):
        start = match.end()
        depth, i, in_str = 1, start, False
        while i < len(hcl) and depth:
            ch = hcl[i]
            if in_str:
                if ch == "\\":
                    i += 1
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "#" or hcl.startswith("//", i):
                nl = hcl.find("\n", i)
                i = len(hcl) if nl == -1 else nl
                continue
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1
        bodies.append(hcl[start:i - 1])
    return bodies


def requires_iam(template: str, template_type: str) -> bool:
    if template_type == "terraform":
        return bool(tf_iam_resources(template))
    try:
        return bool(cfn_iam_resources(load_cfn(template)))
    except TemplateParseError:
        return False
