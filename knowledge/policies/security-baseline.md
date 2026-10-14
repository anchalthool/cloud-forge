---
kind: policy
template_type: any
title: Security baseline
---

## S3 encryption
Every S3 bucket must declare server-side encryption explicitly.
Terraform: add an `aws_s3_bucket_server_side_encryption_configuration` resource for each bucket (SSE `AES256`, or `aws:kms` when a KMS key is requested).
CloudFormation: set `BucketEncryption.ServerSideEncryptionConfiguration` on the bucket.
Enforced by: CKV2_ORG_1 (Terraform), CKV2_ORG_2 (CloudFormation).

## S3 public access
Every S3 bucket must block all public access. All four settings must be true: block public ACLs, block public policy, ignore public ACLs, restrict public buckets.
Terraform: an `aws_s3_bucket_public_access_block` resource per bucket. CloudFormation: `PublicAccessBlockConfiguration` on the bucket.
Never grant `public-read` or `public-read-write` ACLs. If the request asks for a public website, keep the bucket private and explain in a comment that a CloudFront distribution with origin access control is the approved pattern.
Enforced by: CKV2_AWS_6, CKV_AWS_53, CKV_AWS_54, CKV_AWS_55, CKV_AWS_56, CKV_AWS_20, CKV_AWS_57.

## Network ingress
Security groups must never allow ingress from 0.0.0.0/0 (or ::/0) to SSH (22), RDP (3389), or all ports. Restrict administrative access to a specific CIDR, or use SSM Session Manager instead of SSH.
Public ingress is acceptable only for HTTP/HTTPS (80/443) on load balancers or web tiers.
Every security group and rule should have a description.
Enforced by: CKV_AWS_24, CKV_AWS_25, CKV_AWS_277.

## Encryption at rest
EBS volumes and EC2 root volumes must be encrypted. RDS instances must set storage encryption. DynamoDB tables must enable server-side encryption. SQS queues must enable SSE (SQS-managed SSE is acceptable).
Enforced by: CKV_AWS_3, CKV_AWS_8, CKV_AWS_16.

## Databases
RDS instances must not be publicly accessible and must live in private subnets. They should be reachable only from security groups or CIDRs inside the VPC.
Enforced by: CKV_AWS_17.

## IAM least privilege
IAM policies must never allow `"Action": "*"`, `"*:*"`, or full `iam:*`. Grant only the specific actions the workload needs, scoped to specific resource ARNs where the service supports it.
Role trust policies must name a specific service or account principal, never `"*"`.
Templates that create IAM resources need an explicit human acknowledgement at approval time.
Enforced by: CKV_AWS_1, CKV_AWS_62, CKV_AWS_63, CKV2_AWS_40, CKV_AWS_60, CKV_AWS_61, plus a static check for wildcard actions.

## Secrets
Never hard-code passwords, keys or secrets in templates.
RDS: use `manage_master_user_password = true` (Terraform) or `ManageMasterUserPassword: true` (CloudFormation) so the password lives in Secrets Manager.
Secrets Manager: use `random_password` (Terraform) or `GenerateSecretString` (CloudFormation).
Never put AWS access keys in the provider block.
Enforced by: static `hardcoded-secret` check, CKV_AWS_41.

## Forbidden constructs
These are rejected before any tool runs, because they execute code or read files on the deployment server, or pull in code nobody reviewed:
- Terraform: provisioners, `external` / `http` / `local_file` data sources, `null_resource`, any resource type that is not `aws_*` or `random_*`, modules, the `file()` / `templatefile()` / `filebase64*()` functions, local `source` / `filename` paths (except an inline `archive_file`), and `backend` blocks.
- CloudFormation: `Transform` (SAM / macros), `Custom::*` and `AWS::CloudFormation::CustomResource`, `AWS::CloudFormation::Macro`, and nested `AWS::CloudFormation::Stack`.

## Cost
These are development environments. Prefer cost-optimized defaults: on-demand / pay-per-request capacity, the smallest current-generation instance classes (t4g / t3), single-AZ databases, gp3 storage, and no NAT gateways unless the request needs private egress.

## Tagging
Tag every taggable resource with `ManagedBy = "cloudforge"` and an `Environment` tag (default `dev`). In Terraform, prefer `default_tags` on the provider.
