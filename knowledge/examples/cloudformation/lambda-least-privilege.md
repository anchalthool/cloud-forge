---
kind: example
template_type: cloudformation
services: [lambda, iam, cloudwatch, logs]
title: Lambda function with a least-privilege execution role
---

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: Python Lambda with a role that can only write to its own log group.

Resources:
  HelloLogGroup:
    Type: AWS::Logs::LogGroup
    DeletionPolicy: Delete
    UpdateReplacePolicy: Delete
    Properties:
      LogGroupName: !Sub "/aws/lambda/${AWS::StackName}-hello"
      RetentionInDays: 14

  HelloRole:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Version: "2012-10-17"
        Statement:
          - Effect: Allow
            Principal:
              Service: lambda.amazonaws.com
            Action: sts:AssumeRole
      Policies:
        - PolicyName: write-own-logs
          PolicyDocument:
            Version: "2012-10-17"
            Statement:
              - Effect: Allow
                Action:
                  - logs:CreateLogStream
                  - logs:PutLogEvents
                Resource: !Sub "${HelloLogGroup.Arn}"

  HelloFunction:
    Type: AWS::Lambda::Function
    DependsOn: HelloLogGroup
    Properties:
      FunctionName: !Sub "${AWS::StackName}-hello"
      Runtime: python3.12
      Handler: index.handler
      Role: !GetAtt HelloRole.Arn
      MemorySize: 128
      Timeout: 10
      Code:
        ZipFile: |
          import json

          def handler(event, context):
              return {"statusCode": 200, "body": json.dumps({"message": "hello"})}

Outputs:
  FunctionName:
    Value: !Ref HelloFunction
  FunctionArn:
    Value: !GetAtt HelloFunction.Arn
```
