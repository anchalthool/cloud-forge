import os
import boto3


def validate_cloudformation_template(file_path):
    client = boto3.client(
        "cloudformation",
        region_name=os.getenv("AWS_REGION")
    )

    with open(file_path, "r") as file:
        template_body = file.read()

    client.validate_template(
        TemplateBody=template_body
    )

    return {
        "success": True,
        "step": "validate",
        "output": "CloudFormation template is valid"
    }


def deploy_cloudformation_template(file_path, request_id):
    client = boto3.client(
        "cloudformation",
        region_name=os.getenv("AWS_REGION")
    )

    with open(file_path, "r") as file:
        template_body = file.read()

    stack_name = f"ai-infra-{request_id[:8]}"

    response = client.create_stack(
        StackName=stack_name,
        TemplateBody=template_body,
        Capabilities=["CAPABILITY_NAMED_IAM", "CAPABILITY_IAM"]
    )

    return {
        "success": True,
        "stack_name": stack_name,
        "stack_id": response["StackId"]
    }