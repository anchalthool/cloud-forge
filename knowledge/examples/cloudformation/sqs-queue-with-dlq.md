---
kind: example
template_type: cloudformation
services: [sqs, queue, messaging]
title: Encrypted SQS queue with a dead-letter queue
---

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: Encrypted SQS queue with a dead-letter queue.

Resources:
  JobsDeadLetterQueue:
    Type: AWS::SQS::Queue
    Properties:
      MessageRetentionPeriod: 1209600
      SqsManagedSseEnabled: true

  JobsQueue:
    Type: AWS::SQS::Queue
    Properties:
      VisibilityTimeout: 60
      SqsManagedSseEnabled: true
      RedrivePolicy:
        deadLetterTargetArn: !GetAtt JobsDeadLetterQueue.Arn
        maxReceiveCount: 5

Outputs:
  QueueUrl:
    Value: !Ref JobsQueue
  DeadLetterQueueUrl:
    Value: !Ref JobsDeadLetterQueue
```
