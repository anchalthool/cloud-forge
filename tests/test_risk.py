from app.risk import cfn_capabilities, load_cfn, requires_iam, tf_blocks, tf_iam_resources
from tests.conftest import GOOD_TF, IAM_TF


def test_cfn_loader_understands_short_form_tags():
    doc = load_cfn("Resources:\n  B:\n    Type: AWS::S3::Bucket\n"
                   "Outputs:\n  A:\n    Value: !GetAtt B.Arn\n  N:\n    Value: !Ref B\n")
    assert doc["Outputs"]["A"]["Value"] == {"Fn::GetAtt": ["B", "Arn"]}
    assert doc["Outputs"]["N"]["Value"] == {"Ref": "B"}


def test_capabilities_are_least_privilege():
    no_iam = load_cfn("Resources:\n  Q:\n    Type: AWS::SQS::Queue\n")
    iam = load_cfn("Resources:\n  R:\n    Type: AWS::IAM::Role\n    Properties: {}\n")
    named = load_cfn("Resources:\n  R:\n    Type: AWS::IAM::Role\n    Properties:\n      RoleName: x\n")
    assert cfn_capabilities(no_iam) == []
    assert cfn_capabilities(iam) == ["CAPABILITY_IAM"]
    assert cfn_capabilities(named) == ["CAPABILITY_IAM", "CAPABILITY_NAMED_IAM"]


def test_terraform_iam_detection():
    assert tf_iam_resources(IAM_TF) == ["aws_iam_role.app"]
    assert requires_iam(IAM_TF, "terraform")
    assert not requires_iam(GOOD_TF, "terraform")


def test_tf_blocks_ignores_braces_in_strings_and_comments():
    hcl = 'provider "aws" {\n  # comment with { brace\n  region = "us-east-1"\n  x = "}"\n}\nresource "a" "b" {}\n'
    bodies = tf_blocks(hcl, r'provider\s+"aws"')
    assert len(bodies) == 1
    assert 'region = "us-east-1"' in bodies[0]
    assert "resource" not in bodies[0]
