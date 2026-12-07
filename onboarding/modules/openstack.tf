terraform {
  required_providers {
    openstack = { source = "terraform-provider-openstack/openstack", version = "= 3.5.1" }
  }
}

variable "cloud" { type = string }
variable "project_id" { type = string }
variable "image_id" { type = string }
variable "transip" { type = bool }

provider "openstack" {
  cloud     = var.cloud
  tenant_id = var.project_id
  region    = var.region
}

resource "openstack_compute_keypair_v2" "admin" {
  name       = var.name
  public_key = var.public_key
}

resource "openstack_networking_secgroup_v2" "ssh" {
  name                 = var.name
  description          = "SSH for ${var.name}"
  delete_default_rules = true
}

resource "openstack_networking_secgroup_rule_v2" "ssh" {
  security_group_id = openstack_networking_secgroup_v2.ssh.id
  direction         = "ingress"
  ethertype         = "IPv4"
  protocol          = "tcp"
  port_range_min    = 22
  port_range_max    = 22
  remote_ip_prefix  = var.admin_cidr
}

resource "openstack_networking_secgroup_rule_v2" "out" {
  security_group_id = openstack_networking_secgroup_v2.ssh.id
  direction         = "egress"
  ethertype         = "IPv4"
  remote_ip_prefix  = "0.0.0.0/0"
}

resource "openstack_compute_instance_v2" "node" {
  name            = var.name
  image_id        = var.transip ? null : var.image_id
  flavor_name     = var.size
  key_pair        = openstack_compute_keypair_v2.admin.name
  security_groups = [openstack_networking_secgroup_v2.ssh.name]
  network {
    name = var.transip ? "net-public" : "ext-net1"
  }
  dynamic "block_device" {
    for_each = var.transip ? [var.image_id] : []
    content {
      uuid                  = block_device.value
      source_type           = "image"
      destination_type      = "volume"
      boot_index            = 0
      volume_size           = 32
      delete_on_termination = true
    }
  }
}

output "public_ipv4" { value = openstack_compute_instance_v2.node.access_ip_v4 }
