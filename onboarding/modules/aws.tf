terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "= 5.100.0" }
  }
}

variable "account_id" { type = string }
variable "subnet_id" { type = string }
variable "image_id" { type = string }

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.account_id]
  default_tags {
    tags = { Name = var.name, ManageNext = var.name }
  }
}

data "aws_subnet" "public" { id = var.subnet_id }

data "aws_ami" "ubuntu" {
  owners = ["099720109477"] # Canonical, commercial AWS regions
  filter {
    name   = "image-id"
    values = [var.image_id]
  }
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd*/ubuntu-noble-24.04-*"]
  }
}

resource "aws_key_pair" "admin" {
  key_name   = var.name
  public_key = var.public_key
}

resource "aws_security_group" "ssh" {
  name   = var.name
  vpc_id = data.aws_subnet.public.vpc_id
  ingress {
    protocol    = "tcp"
    from_port   = 22
    to_port     = 22
    cidr_blocks = [var.admin_cidr]
  }
  egress {
    protocol    = "-1"
    from_port   = 0
    to_port     = 0
    cidr_blocks = ["0.0.0.0/0"]
  }
}

resource "aws_instance" "node" {
  ami                         = data.aws_ami.ubuntu.id
  instance_type               = var.size
  subnet_id                   = data.aws_subnet.public.id
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.ssh.id]
  key_name                    = aws_key_pair.admin.key_name
  metadata_options {
    http_tokens = "required"
  }
  root_block_device {
    volume_type           = "gp3"
    volume_size           = 32
    encrypted             = true
    delete_on_termination = true
    tags                  = { Name = var.name }
  }
}

output "public_ipv4" { value = aws_instance.node.public_ip }
