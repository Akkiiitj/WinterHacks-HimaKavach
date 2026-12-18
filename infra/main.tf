provider "aws" {
  region = var.region
}

# -----------------------------
# Default VPC and Subnet
# -----------------------------

data "aws_vpc" "default" {
  default = true
}

data "aws_subnet" "public" {
  vpc_id            = data.aws_vpc.default.id
  availability_zone = var.availability_zone

  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}

# -----------------------------
# Ubuntu 22.04 AMI
# -----------------------------

data "aws_ami" "ubuntu" {
  most_recent = true

  owners = ["099720109477"]

  filter {
    name = "name"
    values = [
      "ubuntu/images/hvm-ssd/ubuntu-jammy-22.04-amd64-server-*"
    ]
  }

  filter {
    name   = "virtualization-type"
    values = ["hvm"]
  }
}

# -----------------------------
# Security Group
# -----------------------------

resource "aws_security_group" "backend_sg" {
  name_prefix = "backend-sg-"
  vpc_id      = data.aws_vpc.default.id

  # Backend API
  ingress {
    from_port   = 8000
    to_port     = 8000
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }

  # SSH from your laptop only
  ingress {
    from_port   = 22
    to_port     = 22
    protocol    = "tcp"
    cidr_blocks = [var.my_ip]
  }

  # Outbound internet access
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }

  tags = {
    Name = "hackathon-backend-sg"
  }
}

# -----------------------------
# EC2 Backend
# -----------------------------

resource "aws_instance" "backend" {
  ami           = data.aws_ami.ubuntu.id
  instance_type = "t3.small"

  subnet_id = data.aws_subnet.public.id

  associate_public_ip_address = true

  vpc_security_group_ids = [
    aws_security_group.backend_sg.id
  ]

  # Existing EC2 key pair for SSH
  key_name = var.key_name

  root_block_device {
    volume_size = 20
    volume_type = "gp3"
  }

  user_data = <<-EOF
    #!/bin/bash
    set -e

    # Install dependencies
    apt-get update -y
    apt-get install -y ca-certificates curl git

    # Install Docker's official repository
    install -m 0755 -d /etc/apt/keyrings

    curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
      -o /etc/apt/keyrings/docker.asc

    chmod a+r /etc/apt/keyrings/docker.asc

    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
      > /etc/apt/sources.list.d/docker.list

    apt-get update -y

    apt-get install -y \
      docker-ce \
      docker-ce-cli \
      containerd.io \
      docker-buildx-plugin \
      docker-compose-plugin

    systemctl enable --now docker

    # Clone repository
    git clone \
      https://github.com/Akkiiitj/WinterHacks-HimaKavach.git \
      /app

    cd /app

    # Hackathon-only secret injection
    printf '%s\n' 'TAVILY_API_KEY=${var.tavily_api_key}' > .env
    chmod 600 .env

    # Verify Docker Compose
    docker compose version

    # Build and start backend
    docker compose -f docker-compose.prod.yml up -d --build

  EOF

  tags = {
    Name = "hackathon-backend"
  }
}

# -----------------------------
# API Gateway
# -----------------------------

resource "aws_apigatewayv2_api" "http_api" {
  name          = "hackathon-backend-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_stage" "default_stage" {
  api_id      = aws_apigatewayv2_api.http_api.id
  name        = "$default"
  auto_deploy = true
}

resource "aws_apigatewayv2_integration" "backend_integration" {
  api_id = aws_apigatewayv2_api.http_api.id

  integration_type       = "HTTP_PROXY"
  integration_method     = "ANY"
  integration_uri        = "http://${aws_instance.backend.public_ip}:8000"
  payload_format_version = "1.0"
}

resource "aws_apigatewayv2_route" "default_route" {
  api_id = aws_apigatewayv2_api.http_api.id

  route_key = "$default"

  target = "integrations/${aws_apigatewayv2_integration.backend_integration.id}"
}