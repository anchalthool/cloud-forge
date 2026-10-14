---
kind: policy
template_type: cloudformation
title: CloudFormation conventions
---

## File structure
Produce one YAML template starting with `AWSTemplateFormatVersion: "2010-09-09"` and a `Description`. It must deploy with no parameter input, so every `Parameter` needs a `Default`.
Use short-form intrinsic functions (`!Ref`, `!Sub`, `!GetAtt`). Do not use `Transform`, SAM resource types, macros, custom resources or nested stacks.

## Naming
Do not set explicit physical names (`BucketName`, `RoleName`, `TableName`, `QueueName`, `FunctionName`, ...) unless the request requires them. Let CloudFormation generate unique names. Setting IAM names also forces the `CAPABILITY_NAMED_IAM` acknowledgement.

## Stateful resources
Give databases, buckets and tables explicit `DeletionPolicy` and `UpdateReplacePolicy` (`Snapshot` for RDS, `Retain` or `Delete` for others, depending on the request). Dev stacks default to `Delete`, except RDS, which uses `Snapshot`.

## Secrets
RDS: `ManageMasterUserPassword: true` with a `MasterUsername`. Never set `MasterUserPassword` to a literal. Other secrets: `AWS::SecretsManager::Secret` with `GenerateSecretString`, or `{{resolve:secretsmanager:...}}` dynamic references.

## Lambda code
Use `Code.ZipFile` for small inline handlers. The execution role's inline policy should grant only `logs:CreateLogStream` and `logs:PutLogEvents` on the function's own log group, plus whatever the request specifically needs.

## Outputs
Add `Outputs` for identifiers a user will need (names, ARNs, endpoints).
