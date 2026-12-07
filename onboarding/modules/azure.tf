terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "= 4.50.0" }
  }
}

variable "subscription_id" { type = string }
variable "resource_group" { type = string }
variable "image_version" { type = string }

provider "azurerm" {
  subscription_id                 = var.subscription_id
  resource_provider_registrations = "none"
  features {
    virtual_machine {
      delete_os_disk_on_deletion = true
    }
  }
}

resource "azurerm_virtual_network" "node" {
  name                = var.name
  address_space       = ["10.72.0.0/24"]
  location            = var.region
  resource_group_name = var.resource_group
}

resource "azurerm_subnet" "node" {
  name                 = var.name
  resource_group_name  = var.resource_group
  virtual_network_name = azurerm_virtual_network.node.name
  address_prefixes     = ["10.72.0.0/24"]
}

resource "azurerm_network_security_group" "ssh" {
  name                = var.name
  location            = var.region
  resource_group_name = var.resource_group
  security_rule {
    name                       = "admin-ssh"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "22"
    source_address_prefix      = var.admin_cidr
    destination_address_prefix = "*"
  }
  security_rule {
    name                       = "deny-other-inbound"
    priority                   = 110
    direction                  = "Inbound"
    access                     = "Deny"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }
}

resource "azurerm_subnet_network_security_group_association" "ssh" {
  subnet_id                 = azurerm_subnet.node.id
  network_security_group_id = azurerm_network_security_group.ssh.id
}

resource "azurerm_public_ip" "node" {
  name                = var.name
  resource_group_name = var.resource_group
  location            = var.region
  allocation_method   = "Static"
  sku                 = "Standard"
}

resource "azurerm_network_interface" "node" {
  name                = var.name
  location            = var.region
  resource_group_name = var.resource_group
  depends_on          = [azurerm_subnet_network_security_group_association.ssh]
  ip_configuration {
    name                          = "admin"
    subnet_id                     = azurerm_subnet.node.id
    private_ip_address_allocation = "Dynamic"
    public_ip_address_id          = azurerm_public_ip.node.id
  }
}

resource "azurerm_linux_virtual_machine" "node" {
  name                            = var.name
  resource_group_name             = var.resource_group
  location                        = var.region
  size                            = var.size
  network_interface_ids           = [azurerm_network_interface.node.id]
  admin_username                  = "ubuntu"
  disable_password_authentication = true
  admin_ssh_key {
    username   = "ubuntu"
    public_key = var.public_key
  }
  os_disk {
    name                 = "${var.name}-os"
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
    disk_size_gb         = 32
  }
  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = var.image_version
  }
}

output "public_ipv4" { value = azurerm_public_ip.node.ip_address }
