mock_provider "azurerm" {
  mock_resource "azurerm_subnet" {
    defaults = { id = "/subscriptions/00000000-0000-4000-8000-000000000001/resourceGroups/mn/providers/Microsoft.Network/virtualNetworks/mn/subnets/mn" }
  }
  mock_resource "azurerm_network_security_group" {
    defaults = { id = "/subscriptions/00000000-0000-4000-8000-000000000001/resourceGroups/mn/providers/Microsoft.Network/networkSecurityGroups/mn" }
  }
  mock_resource "azurerm_public_ip" {
    defaults = { id = "/subscriptions/00000000-0000-4000-8000-000000000001/resourceGroups/mn/providers/Microsoft.Network/publicIPAddresses/mn" }
  }
  mock_resource "azurerm_network_interface" {
    defaults = { id = "/subscriptions/00000000-0000-4000-8000-000000000001/resourceGroups/mn/providers/Microsoft.Network/networkInterfaces/mn" }
  }
}

run "one_restricted_vm" {
  command = plan
  assert {
    condition     = azurerm_linux_virtual_machine.node.disable_password_authentication && azurerm_linux_virtual_machine.node.admin_username == "ubuntu" && one(azurerm_linux_virtual_machine.node.os_disk).disk_size_gb == 32
    error_message = jsondecode(file("messages.json")).azure_disk_test
  }
  assert {
    condition     = length(azurerm_network_security_group.ssh.security_rule) == 2 && alltrue([for r in azurerm_network_security_group.ssh.security_rule : r.access == "Allow" ? (r.destination_port_range == "22" && r.source_address_prefix == var.admin_cidr && r.priority == 100) : (r.access == "Deny" && r.priority == 110 && r.destination_port_range == "*")])
    error_message = jsondecode(file("messages.json")).azure_rules_test
  }
}
