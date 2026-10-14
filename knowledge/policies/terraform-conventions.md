---
kind: policy
template_type: terraform
title: Terraform conventions
---

## File structure
Produce one self-contained file that runs with `terraform init`, `plan` and `apply` with no variable input. Start with a `terraform` block that pins `required_providers` (`hashicorp/aws` `~> 5.0`, plus `hashicorp/random` / `hashicorp/archive` only if used). Then add one `provider "aws"` block with the exact region given in the instructions.
Do not declare a `backend` or `cloud` block. The platform injects remote state.
Every `variable` must have a `default`, because plans run non-interactively.

## AWS provider v5 style
Use the split S3 resources: `aws_s3_bucket_server_side_encryption_configuration`, `aws_s3_bucket_public_access_block`, `aws_s3_bucket_versioning`, `aws_s3_bucket_lifecycle_configuration`. Do not use the deprecated inline `server_side_encryption_configuration`, `versioning` or `acl` arguments on `aws_s3_bucket`.
For security group rules, prefer `aws_vpc_security_group_ingress_rule` / `aws_vpc_security_group_egress_rule` over inline blocks.
Build IAM JSON with `data "aws_iam_policy_document"` or `jsonencode()`. Do not use raw heredoc JSON.

## Naming
Use `bucket_prefix` / `name_prefix` / `identifier_prefix` rather than fixed physical names where the resource supports it, so repeated deployments do not collide. Use snake_case resource labels.

## Lambda code
Package Lambda code with `data "archive_file"` using inline `source { content = ..., filename = ... }` blocks and `output_path = "${path.module}/build/<name>.zip"`. Set `filename = data.archive_file.<name>.output_path` and `source_code_hash = data.archive_file.<name>.output_base64sha256`.

## Outputs
Add `output` blocks for identifiers a user will need (bucket name, ARNs, endpoints). Mark sensitive values with `sensitive = true`.
