provider "aws" {
  region = "us-east-1"
}

resource "aws_s3_bucket" "b" {
  bucket_prefix = "x-"
  not_a_real_argument = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "b" {
  bucket = aws_s3_bucket.missing.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}
