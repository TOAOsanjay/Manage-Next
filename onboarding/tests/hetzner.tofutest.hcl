mock_provider "hcloud" {
  mock_resource "hcloud_firewall" { defaults = { id = "12345" } }
}

run "one_restricted_public_server" {
  command = plan
  assert {
    condition     = length(hcloud_server.node.ssh_keys) == 1 && length(hcloud_server.node.firewall_ids) == 1 && one(hcloud_server.node.public_net).ipv4_enabled && !one(hcloud_server.node.public_net).ipv6_enabled
    error_message = jsondecode(file("messages.json")).hetzner_test
  }
  assert {
    condition     = one(hcloud_firewall.ssh.rule).port == "22" && one(one(hcloud_firewall.ssh.rule).source_ips) == var.admin_cidr
    error_message = jsondecode(file("messages.json")).ssh_test
  }
}
