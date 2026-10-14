---
kind: example
template_type: terraform
services: [lambda, iam, cloudwatch, logs]
title: Lambda function with a least-privilege execution role
---
A Python Lambda packaged from inline source, with its own log group and an
execution role that can only write to that log group.

```hcl
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.4"
    }
  }
}

provider "aws" {
  region = "us-east-1"

  default_tags {
    tags = {
      ManagedBy   = "cloudforge"
      Environment = "dev"
    }
  }
}

locals {
  function_name = "hello-handler"
}

data "archive_file" "hello" {
  type        = "zip"
  output_path = "${path.module}/build/hello.zip"

  source {
    filename = "index.py"
    content  = <<-PY
      import json

      def handler(event, context):
          return {"statusCode": 200, "body": json.dumps({"message": "hello"})}
    PY
  }
}

data "aws_iam_policy_document" "assume_lambda" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "hello" {
  name_prefix        = "hello-lambda-"
  assume_role_policy = data.aws_iam_policy_document.assume_lambda.json
}

resource "aws_cloudwatch_log_group" "hello" {
  name              = "/aws/lambda/${local.function_name}"
  retention_in_days = 14
}

data "aws_iam_policy_document" "hello_logs" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.hello.arn}:*"]
  }
}

resource "aws_iam_role_policy" "hello_logs" {
  name   = "write-own-logs"
  role   = aws_iam_role.hello.id
  policy = data.aws_iam_policy_document.hello_logs.json
}

resource "aws_lambda_function" "hello" {
  function_name    = local.function_name
  role             = aws_iam_role.hello.arn
  runtime          = "python3.12"
  handler          = "index.handler"
  filename         = data.archive_file.hello.output_path
  source_code_hash = data.archive_file.hello.output_base64sha256
  memory_size      = 128
  timeout          = 10

  depends_on = [aws_cloudwatch_log_group.hello, aws_iam_role_policy.hello_logs]
}

output "function_name" {
  value = aws_lambda_function.hello.function_name
}

output "function_arn" {
  value = aws_lambda_function.hello.arn
}
```
