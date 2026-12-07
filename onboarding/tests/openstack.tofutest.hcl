mock_provider "openstack" {}

run "one_restricted_instance" {
  command = plan
  assert {
    condition     = openstack_networking_secgroup_v2.ssh.delete_default_rules && openstack_networking_secgroup_rule_v2.ssh.port_range_min == 22 && openstack_networking_secgroup_rule_v2.ssh.port_range_max == 22 && openstack_networking_secgroup_rule_v2.ssh.remote_ip_prefix == var.admin_cidr
    error_message = jsondecode(file("messages.json")).ssh_test
  }
  assert {
    condition     = var.transip ? (one(openstack_compute_instance_v2.node.network).name == "net-public" && one(openstack_compute_instance_v2.node.block_device).delete_on_termination && one(openstack_compute_instance_v2.node.block_device).volume_size == 32) : (one(openstack_compute_instance_v2.node.network).name == "ext-net1" && length(openstack_compute_instance_v2.node.block_device) == 0 && openstack_compute_instance_v2.node.image_id == var.image_id)
    error_message = jsondecode(file("messages.json")).openstack_disk_test
  }
}
