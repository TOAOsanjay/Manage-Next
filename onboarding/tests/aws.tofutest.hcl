mock_provider "aws" {}

run "one_restricted_ec2" {
  command = plan
  assert {
    condition     = aws_instance.node.associate_public_ip_address && one(aws_instance.node.root_block_device).encrypted && one(aws_instance.node.root_block_device).delete_on_termination && one(aws_instance.node.root_block_device).volume_size == 32
    error_message = jsondecode(file("messages.json")).aws_disk_test
  }
  assert {
    condition     = one(aws_security_group.ssh.ingress).from_port == 22 && one(aws_security_group.ssh.ingress).to_port == 22 && one(one(aws_security_group.ssh.ingress).cidr_blocks) == var.admin_cidr
    error_message = jsondecode(file("messages.json")).ssh_test
  }
}
