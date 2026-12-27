terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}

provider "aws" {
  region = "us-east-1"
  default_tags {
    tags = { Project = "expense-tracker" }
  }
}

locals {
  name = "expense-tracker"
}

# ---------- Network (no NAT Gateway) ----------
resource "aws_vpc" "main" {
  cidr_block           = "10.0.0.0/16"
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.name }
}

resource "aws_internet_gateway" "igw" {
  vpc_id = aws_vpc.main.id
}

resource "aws_subnet" "public" {
  vpc_id                  = aws_vpc.main.id
  cidr_block              = "10.0.1.0/24"
  availability_zone       = "us-east-1a"
  map_public_ip_on_launch = true
  tags                    = { Name = "${local.name}-public" }
}

resource "aws_subnet" "private" {
  for_each          = { "us-east-1a" = "10.0.11.0/24", "us-east-1b" = "10.0.12.0/24" }
  vpc_id            = aws_vpc.main.id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${local.name}-private-${each.key}" }
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.main.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.igw.id
  }
}

resource "aws_route_table" "private" {
  vpc_id = aws_vpc.main.id
}

resource "aws_route_table_association" "public" {
  subnet_id      = aws_subnet.public.id
  route_table_id = aws_route_table.public.id
}

resource "aws_route_table_association" "private" {
  for_each       = aws_subnet.private
  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

# ---------- Security groups ----------
resource "aws_security_group" "ec2" {
  name   = "${local.name}-ec2"
  vpc_id = aws_vpc.main.id
  ingress {
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = [coalesce(var.web_cidr, "${var.my_ip}/32")]
  }
  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = ["${var.my_ip}/32"]
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "rds" {
  name   = "${local.name}-rds"
  vpc_id = aws_vpc.main.id
  ingress {
    from_port       = 3306
    to_port         = 3306
    protocol        = "tcp"
    security_groups = [aws_security_group.ec2.id]
  }
}

# ---------- Registry, database, storage ----------
resource "aws_ecr_repository" "app" {
  name         = local.name
  force_delete = true
}

resource "aws_db_subnet_group" "db" {
  name       = local.name
  subnet_ids = [for s in aws_subnet.private : s.id]
}

resource "aws_db_instance" "db" {
  identifier               = local.name
  engine                   = "mysql"
  engine_version           = "8.4"
  engine_lifecycle_support = "open-source-rds-extended-support-disabled"
  instance_class           = "db.t3.micro"
  allocated_storage        = 20
  storage_type             = "gp2"
  storage_encrypted        = true
  db_name                  = var.db_name
  username                 = var.db_user
  password                 = var.db_password
  db_subnet_group_name     = aws_db_subnet_group.db.name
  vpc_security_group_ids   = [aws_security_group.rds.id]
  publicly_accessible      = false
  multi_az                 = false
  backup_retention_period  = 1
  skip_final_snapshot      = true
}

resource "aws_s3_bucket" "files" {
  bucket_prefix = "${local.name}-"
  force_destroy = true
}

resource "aws_s3_bucket_public_access_block" "files" {
  bucket                  = aws_s3_bucket.files.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# ---------- Server ----------
data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

resource "aws_instance" "app" {
  ami                         = data.aws_ssm_parameter.al2023.value
  instance_type               = "t3.micro"
  subnet_id                   = aws_subnet.public.id
  vpc_security_group_ids      = [aws_security_group.ec2.id]
  iam_instance_profile        = "LabInstanceProfile"
  key_name                    = var.key_name
  user_data_replace_on_change = true
  depends_on                  = [aws_route_table_association.public]
  tags                        = { Name = local.name }

  # lets the container read the instance role (for S3)
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2
  }

  # no "set -x": it would print secrets into the startup log
  user_data_base64 = base64gzip(<<-SCRIPT
    #!/bin/bash
    set -euo pipefail
    dnf install -y docker cronie
    systemctl enable --now docker
    systemctl enable --now crond

    umask 077
    cat > /etc/expense.env <<'ENV'
    DB_HOST=${aws_db_instance.db.address}
    DB_USER=${var.db_user}
    DB_PASS=${var.db_password}
    DB_NAME=${var.db_name}
    S3_BUCKET=${aws_s3_bucket.files.bucket}
    AWS_DEFAULT_REGION=us-east-1
    TZ=${var.app_timezone}
    ENV

    IMAGE="${aws_ecr_repository.app.repository_url}:latest"
    for i in $(seq 1 30); do
      aws ecr get-login-password --region us-east-1 | docker login --username AWS --password-stdin "$${IMAGE%%/*}" && docker pull "$IMAGE" && break
      sleep 10
    done
    docker run -d --name expenses --restart always --env-file /etc/expense.env -p 80:5000 -v expense-data:/app/data "$IMAGE"

    if [ -n "${var.duckdns_domain}" ]; then
    cat > /usr/local/bin/duckdns.sh <<'DUCK'
    #!/bin/bash
    curl -fsS --retry 10 --retry-delay 5 --retry-all-errors "https://www.duckdns.org/update?domains=${var.duckdns_domain}&token=${var.duckdns_token}&ip=" -o /var/log/duckdns.log
    DUCK
    chmod 700 /usr/local/bin/duckdns.sh
    echo "@reboot root /usr/local/bin/duckdns.sh" > /etc/cron.d/duckdns
    chmod 644 /etc/cron.d/duckdns
    /usr/local/bin/duckdns.sh || echo "DuckDNS update failed"
    fi
  SCRIPT
  )
}
