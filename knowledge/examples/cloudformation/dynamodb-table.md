---
kind: example
template_type: cloudformation
services: [dynamodb, database, nosql]
title: On-demand DynamoDB table with encryption and point-in-time recovery
---

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: On-demand DynamoDB table with SSE and point-in-time recovery.

Resources:
  OrdersTable:
    Type: AWS::DynamoDB::Table
    DeletionPolicy: Delete
    UpdateReplacePolicy: Delete
    Properties:
      BillingMode: PAY_PER_REQUEST
      AttributeDefinitions:
        - AttributeName: pk
          AttributeType: S
        - AttributeName: sk
          AttributeType: S
      KeySchema:
        - AttributeName: pk
          KeyType: HASH
        - AttributeName: sk
          KeyType: RANGE
      SSESpecification:
        SSEEnabled: true
      PointInTimeRecoverySpecification:
        PointInTimeRecoveryEnabled: true
      Tags:
        - Key: ManagedBy
          Value: cloudforge

Outputs:
  TableName:
    Value: !Ref OrdersTable
  TableArn:
    Value: !GetAtt OrdersTable.Arn
```
