terraform {
  required_version = ">= 1.9.0, < 2.0.0"
}

variable "name" { type = string }
variable "region" { type = string }
variable "size" { type = string }
variable "public_key" { type = string }
variable "admin_cidr" { type = string }
