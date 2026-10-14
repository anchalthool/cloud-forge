---
kind: example
template_type: terraform
services: [rds, database, postgres, vpc, security-group, secrets-manager]
title: Private, encrypted RDS PostgreSQL with a managed master password
---
A single-AZ PostgreSQL instance in private subnets. Storage is encrypted, the
master password is managed in Secrets Manager, and only traffic from inside
the VPC can reach port 5432.

```hcl
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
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

data "aws_availability_zones" "available" {
  state = "available"
}

resource "aws_vpc" "db" {
  cidr_block           = "10.20.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
}

resource "aws_subnet" "db" {
  count             = 2
  vpc_id            = aws_vpc.db.id
  cidr_block        = cidrsubnet(aws_vpc.db.cidr_block, 8, count.index)
  availability_zone = data.aws_availability_zones.available.names[count.index]
}

resource "aws_db_subnet_group" "db" {
  name_prefix = "app-db-"
  subnet_ids  = aws_subnet.db[*].id
}

resource "aws_security_group" "db" {
  name_prefix = "app-db-"
  description = "PostgreSQL access from inside the VPC only"
  vpc_id      = aws_vpc.db.id
}

resource "aws_vpc_security_group_ingress_rule" "db_postgres" {
  security_group_id = aws_security_group.db.id
  description       = "PostgreSQL from the VPC"
  cidr_ipv4         = aws_vpc.db.cidr_block
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
}

resource "aws_db_instance" "app" {
  identifier_prefix           = "app-db-"
  engine                      = "postgres"
  instance_class              = "db.t4g.micro"
  allocated_storage           = 20
  storage_type                = "gp3"
  storage_encrypted           = true
  db_name                     = "app"
  username                    = "app_admin"
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.db.name
  vpc_security_group_ids      = [aws_security_group.db.id]
  publicly_accessible         = false
  multi_az                    = false
  backup_retention_period     = 7
  auto_minor_version_upgrade  = true
  copy_tags_to_snapshot       = true
  deletion_protection         = false
  skip_final_snapshot         = true
}

output "db_endpoint" {
  value = aws_db_instance.app.address
}

output "db_master_secret_arn" {
  value = aws_db_instance.app.master_user_secret[0].secret_arn
}
```
