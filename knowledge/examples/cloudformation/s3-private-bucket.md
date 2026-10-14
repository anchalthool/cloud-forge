---
kind: example
template_type: cloudformation
services: [s3]
title: Private, encrypted, versioned S3 bucket
---

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: Private, encrypted, versioned S3 bucket for application logs.

Resources:
  LogsBucket:
    Type: AWS::S3::Bucket
    DeletionPolicy: Delete
    UpdateReplacePolicy: Delete
    Properties:
      BucketEncryption:
        ServerSideEncryptionConfiguration:
          - ServerSideEncryptionByDefault:
              SSEAlgorithm: AES256
      PublicAccessBlockConfiguration:
        BlockPublicAcls: true
        BlockPublicPolicy: true
        IgnorePublicAcls: true
        RestrictPublicBuckets: true
      VersioningConfiguration:
        Status: Enabled
      LifecycleConfiguration:
        Rules:
          - Id: expire-noncurrent-versions
            Status: Enabled
            NoncurrentVersionExpiration:
              NoncurrentDays: 30
      Tags:
        - Key: ManagedBy
          Value: cloudforge
        - Key: Environment
          Value: dev

Outputs:
  BucketName:
    Value: !Ref LogsBucket
  BucketArn:
    Value: !GetAtt LogsBucket.Arn
```
