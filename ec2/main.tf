# The server: one Ubuntu 24.04 instance that runs docker-compose.yml (Postgres,
# backend, Caddy for HTTPS, nightly backup), with a fixed public address.

data "aws_caller_identity" "current" {}

locals {
  name       = "${var.project_name}-${var.environment}"
  account_id = data.aws_caller_identity.current.account_id
  app_dir    = "/srv/school"
}

# Ubuntu image architecture to match the instance type: amd64 (x86_64) for t3/t3a,
# arm64 if a Graviton type (t4g, ...) is ever chosen.
data "aws_ec2_instance_type" "server" {
  instance_type = var.instance_type
}

locals {
  arch = contains(data.aws_ec2_instance_type.server.supported_architectures, "arm64") ? "arm64" : "amd64"
}

# Canonical's current Ubuntu 24.04 image for that architecture.
data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/${local.arch}/hvm/ebs-gp3/ami-id"
}

resource "aws_instance" "server" {
  ami                    = data.aws_ssm_parameter.ubuntu.value
  instance_type          = var.instance_type
  subnet_id              = aws_subnet.public.id
  vpc_security_group_ids = [aws_security_group.server.id]
  iam_instance_profile   = aws_iam_instance_profile.server.name
  ebs_optimized          = true # t3 is EBS-optimized anyway; explicit for scanners

  # Needed so the first-boot script has internet before the Elastic IP is attached.
  # Once attached, the Elastic IP replaces this address (only one is ever billed).
  associate_public_ip_address = true

  # The database lives on this disk: guard against deleting the server by accident.
  disable_api_termination = true

  metadata_options {
    http_tokens   = "required" # IMDSv2 only
    http_endpoint = "enabled"
  }

  root_block_device {
    volume_type = "gp3"
    volume_size = var.root_volume_size
    encrypted   = true

    tags = {
      Name   = "${local.name}-server-root"
      Backup = "daily" # picked up by the snapshot policy in backups.tf
    }
  }

  user_data = templatefile("${path.module}/user-data.sh.tftpl", {
    app_dir = local.app_dir
    bucket  = aws_s3_bucket.app.bucket
    region  = var.region
  })

  lifecycle {
    # A new Ubuntu image or edited start-up script must not replace the server (and
    # its database). To rebuild on purpose: terraform apply -replace=aws_instance.server
    # ebs_optimized: t3 is EBS-optimized by default but AWS reports false for it, and
    # changing it forces a replacement, so drift on it is ignored too.
    ignore_changes = [ami, user_data, ebs_optimized]
  }

  tags = {
    Name = "${local.name}-server"
  }
}

# A fixed address for the domain's A record; it survives stopping and starting.
resource "aws_eip" "server" {
  domain   = "vpc"
  instance = aws_instance.server.id

  tags = {
    Name = "${local.name}-eip"
  }

  depends_on = [aws_internet_gateway.main]
}

# ------------------------------------------------------------ the server's role

resource "aws_iam_role" "server" {
  name = "${local.name}-server"

  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "ec2.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

# Session Manager shell (instead of SSH) and remote commands for deploys.
resource "aws_iam_role_policy_attachment" "server_ssm" {
  role       = aws_iam_role.server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}

# Pull the backend image from ECR.
resource "aws_iam_role_policy_attachment" "server_ecr" {
  role       = aws_iam_role.server.name
  policy_arn = "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryReadOnly"
}

# Read release files, write database backups.
resource "aws_iam_role_policy" "server_bucket" {
  name = "app-bucket"
  role = aws_iam_role.server.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "List"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.app.arn
      },
      {
        Sid      = "ReadReleases"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.app.arn}/releases/*"
      },
      {
        Sid      = "ReadWriteBackups"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = "${aws_s3_bucket.app.arn}/backups/*"
      },
    ]
  })
}

# Send Session Manager recordings to the sessions log group (access.tf).
resource "aws_iam_role_policy" "server_session_logs" {
  name = "session-logs"
  role = aws_iam_role.server.id

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "WriteSessionLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
        Resource = "${aws_cloudwatch_log_group.sessions.arn}:*"
      },
      {
        Sid      = "FindLogGroup"
        Effect   = "Allow"
        Action   = "logs:DescribeLogGroups"
        Resource = "*"
      },
    ]
  })
}

resource "aws_iam_instance_profile" "server" {
  name = "${local.name}-server"
  role = aws_iam_role.server.name
}
