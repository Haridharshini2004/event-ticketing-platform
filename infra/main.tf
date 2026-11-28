terraform {
  required_version = ">= 1.6"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { Project = var.name }
  }
}

data "aws_vpc" "default" {
  default = true
}

data "aws_subnets" "default" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
}

data "aws_ssm_parameter" "al2023" {
  name = "/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64"
}

# --- network ---

resource "aws_security_group" "api" {
  name_prefix = "${var.name}-api-"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description = "HTTP: Let's Encrypt challenges and the redirect to HTTPS"
    from_port   = 80
    to_port     = 80
    protocol    = "tcp"
    cidr_blocks = var.http_cidrs
  }

  ingress {
    description = "HTTPS, terminated by Caddy"
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = var.http_cidrs
  }

  ingress {
    description = "SSH, from the operator only"
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.ssh_cidr]
  }

  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_security_group" "db" {
  name_prefix = "${var.name}-db-"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "Postgres, from the API instance only"
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.api.id]
  }
}

# --- database ---

resource "random_password" "db" {
  length  = 32
  special = false
}

resource "aws_db_subnet_group" "db" {
  name_prefix = "${var.name}-"
  subnet_ids  = data.aws_subnets.default.ids
}

resource "aws_db_instance" "db" {
  identifier_prefix = "${var.name}-"
  engine            = "postgres"
  engine_version    = "16"
  instance_class    = var.db_instance_class
  allocated_storage = 20
  storage_encrypted = true

  db_name  = "event_ticketing"
  username = "ticketing"
  password = random_password.db.result

  db_subnet_group_name   = aws_db_subnet_group.db.name
  vpc_security_group_ids = [aws_security_group.db.id]
  publicly_accessible    = false

  backup_retention_period   = 1
  deletion_protection       = var.deletion_protection
  skip_final_snapshot       = false
  final_snapshot_identifier = "${var.name}-final"
}

# --- image storage ---

resource "aws_s3_bucket" "images" {
  bucket_prefix = "${var.name}-images-"
}

resource "aws_s3_bucket_public_access_block" "images" {
  bucket                  = aws_s3_bucket.images.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

# --- instance role: the app gets S3 access without stored keys ---

resource "aws_iam_role" "api" {
  name_prefix = "${var.name}-api-"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Action    = "sts:AssumeRole"
      Principal = { Service = "ec2.amazonaws.com" }
    }]
  })
}

resource "aws_iam_role_policy" "images" {
  role = aws_iam_role.api.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect   = "Allow"
      Action   = ["s3:GetObject", "s3:PutObject"]
      Resource = "${aws_s3_bucket.images.arn}/events/*"
    }]
  })
}

resource "aws_iam_instance_profile" "api" {
  name_prefix = "${var.name}-api-"
  role        = aws_iam_role.api.name
}

# --- API instance ---

resource "aws_instance" "api" {
  ami                         = data.aws_ssm_parameter.al2023.value
  instance_type               = var.instance_type
  subnet_id                   = data.aws_subnets.default.ids[0]
  vpc_security_group_ids      = [aws_security_group.api.id]
  associate_public_ip_address = true
  iam_instance_profile        = aws_iam_instance_profile.api.name
  key_name                    = var.key_name

  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 2 # containers need the instance role
  }

  root_block_device {
    volume_size = 20
    encrypted   = true
  }

  user_data = <<-SCRIPT
    #!/bin/bash
    set -eux
    dnf install -y docker git
    systemctl enable --now docker
    usermod -aG docker ec2-user
    mkdir -p /usr/local/lib/docker/cli-plugins
    base=https://github.com
    curl -fsSL "$base/docker/compose/releases/download/v2.32.4/docker-compose-linux-x86_64" \
      -o /usr/local/lib/docker/cli-plugins/docker-compose
    curl -fsSL "$base/docker/buildx/releases/download/v0.19.3/buildx-v0.19.3.linux-amd64" \
      -o /usr/local/lib/docker/cli-plugins/docker-buildx
    chmod +x /usr/local/lib/docker/cli-plugins/*
  SCRIPT

  lifecycle {
    ignore_changes = [ami] # a new AMI release must not replace the server
  }
}

# A fixed address, so the domain's DNS record survives instance replacement.
resource "aws_eip" "api" {
  instance = aws_instance.api.id
  domain   = "vpc"
}

# --- cost guard ---

resource "aws_budgets_budget" "monthly" {
  name         = "${var.name}-monthly"
  budget_type  = "COST"
  limit_amount = tostring(var.monthly_budget_usd)
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 80
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.budget_email]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "FORECASTED"
    subscriber_email_addresses = [var.budget_email]
  }
}

# --- optional managed Redis (-var managed_redis=true) ---
# A primary and a replica in different AZs with automatic failover, so losing
# one node or the API instance keeps queues, idempotency keys and counters.

resource "aws_security_group" "redis" {
  count       = var.managed_redis ? 1 : 0
  name_prefix = "${var.name}-redis-"
  vpc_id      = data.aws_vpc.default.id

  ingress {
    description     = "Redis, from the API instance only"
    from_port       = 6379
    to_port         = 6379
    protocol        = "tcp"
    security_groups = [aws_security_group.api.id]
  }
}

resource "aws_elasticache_subnet_group" "redis" {
  count      = var.managed_redis ? 1 : 0
  name       = "${var.name}-redis"
  subnet_ids = data.aws_subnets.default.ids
}

resource "random_password" "redis" {
  count   = var.managed_redis ? 1 : 0
  length  = 32
  special = false
}

resource "aws_elasticache_replication_group" "redis" {
  count                = var.managed_redis ? 1 : 0
  replication_group_id = "${var.name}-redis"
  description          = "${var.name} cache, queue, idempotency and Celery broker"
  engine               = "redis"
  engine_version       = "7.1"
  node_type            = var.redis_node_type
  parameter_group_name = "default.redis7" # volatile-lru: keys without a TTL (stock counters) are never evicted
  port                 = 6379

  num_cache_clusters         = 2
  automatic_failover_enabled = true
  multi_az_enabled           = true

  subnet_group_name  = aws_elasticache_subnet_group.redis[0].name
  security_group_ids = [aws_security_group.redis[0].id]

  at_rest_encryption_enabled = true
  transit_encryption_enabled = true
  auth_token                 = random_password.redis[0].result

  snapshot_retention_limit = 1
}

locals {
  redis_base_url = var.managed_redis ? format(
    "rediss://:%s@%s:6379",
    random_password.redis[0].result,
    aws_elasticache_replication_group.redis[0].primary_endpoint_address,
  ) : null
}
