terraform {
  required_providers {
    hcloud = { source = "hetznercloud/hcloud", version = "= 1.52.0" }
  }
}

resource "hcloud_ssh_key" "admin" {
  name       = var.name
  public_key = var.public_key
}

resource "hcloud_firewall" "ssh" {
  name = var.name
  rule {
    direction  = "in"
    protocol   = "tcp"
    port       = "22"
    source_ips = [var.admin_cidr]
  }
}

resource "hcloud_server" "node" {
  name         = var.name
  image        = "ubuntu-24.04"
  server_type  = var.size
  location     = var.region
  firewall_ids = [hcloud_firewall.ssh.id]
  ssh_keys     = [hcloud_ssh_key.admin.id]
  public_net {
    ipv4_enabled = true
    ipv6_enabled = false
  }
  user_data = "#cloud-config\n${jsonencode({
    ssh_pwauth = false, disable_root = true,
    users = [{ name = "ubuntu", shell = "/bin/bash", lock_passwd = true, sudo = "ALL=(ALL) NOPASSWD:ALL", ssh_authorized_keys = [var.public_key] }]
  })}"
}

output "public_ipv4" { value = hcloud_server.node.ipv4_address }
