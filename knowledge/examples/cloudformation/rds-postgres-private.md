---
kind: example
template_type: cloudformation
services: [rds, database, postgres, vpc, security-group, secrets-manager]
title: Private, encrypted RDS PostgreSQL with a managed master password
---

```yaml
AWSTemplateFormatVersion: "2010-09-09"
Description: Private, encrypted PostgreSQL with the master password in Secrets Manager.

Resources:
  DbVpc:
    Type: AWS::EC2::VPC
    Properties:
      CidrBlock: 10.20.0.0/16
      EnableDnsSupport: true
      EnableDnsHostnames: true

  DbSubnetA:
    Type: AWS::EC2::Subnet
    Properties:
      VpcId: !Ref DbVpc
      CidrBlock: 10.20.0.0/24
      AvailabilityZone: !Select [0, !GetAZs ""]

  DbSubnetB:
    Type: AWS::EC2::Subnet
    Properties:
      VpcId: !Ref DbVpc
      CidrBlock: 10.20.1.0/24
      AvailabilityZone: !Select [1, !GetAZs ""]

  DbSubnetGroup:
    Type: AWS::RDS::DBSubnetGroup
    Properties:
      DBSubnetGroupDescription: Private subnets for the app database
      SubnetIds:
        - !Ref DbSubnetA
        - !Ref DbSubnetB

  DbSecurityGroup:
    Type: AWS::EC2::SecurityGroup
    Properties:
      GroupDescription: PostgreSQL access from inside the VPC only
      VpcId: !Ref DbVpc
      SecurityGroupIngress:
        - Description: PostgreSQL from the VPC
          IpProtocol: tcp
          FromPort: 5432
          ToPort: 5432
          CidrIp: !GetAtt DbVpc.CidrBlock

  AppDatabase:
    Type: AWS::RDS::DBInstance
    DeletionPolicy: Snapshot
    UpdateReplacePolicy: Snapshot
    Properties:
      Engine: postgres
      DBInstanceClass: db.t4g.micro
      AllocatedStorage: "20"
      StorageType: gp3
      StorageEncrypted: true
      DBName: app
      MasterUsername: app_admin
      ManageMasterUserPassword: true
      DBSubnetGroupName: !Ref DbSubnetGroup
      VPCSecurityGroups:
        - !Ref DbSecurityGroup
      PubliclyAccessible: false
      MultiAZ: false
      BackupRetentionPeriod: 7
      AutoMinorVersionUpgrade: true
      CopyTagsToSnapshot: true
      DeletionProtection: false

Outputs:
  DbEndpoint:
    Value: !GetAtt AppDatabase.Endpoint.Address
  DbMasterSecretArn:
    Value: !GetAtt AppDatabase.MasterUserSecret.SecretArn
```
