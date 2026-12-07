# Deploy one Ubuntu node

[Nederlandse handleiding](README.nl.md)

English is the default. Set `export MANAGE_NEXT_LANG=nl` for Dutch help, inventory, confirmations, recovery and the remote installer. OpenTofu, SSH and provider errors use their own language. The confirmation phrase on screen is authoritative.

Use a trusted Linux/macOS workstation with Python ≥3.9, OpenTofu ≥1.9 and <2, OpenSSH and `tar`. Use a fresh project or dedicated resource group and a new private state directory on encrypted storage **outside Git**. Back up the entire directory. This is a single-operator installation; never run it from two copies of the state.

Select an official Ubuntu 24.04 image, at least two vCPUs, 2 GiB RAM and an SSD appropriate for the workload. Provide only a public RSA key (3072 bits or more); later SSH uses the matching key in your local agent. The trusted `profiles/k3s-single-server` directory from #5 must be present. Use `--profile PATH` for a separately checked-out copy. Its `plan` and `install` are executable code; `prepare` copies them into the installation directory. Do not edit the copy after review.

## Choose a provider and review costs

All providers require `--region`, `--size`, `--admin-ip` (one IPv4 address) and `--public-key`. Provider credentials come from the provider's normal authentication mechanism: never put credentials in the CLI arguments, `.tfvars`, logs or guest. Disable SDK debug logging. Use deployment-scoped rights; routine guest administration needs SSH and local sudo, not a cloud role.

| Provider | Extra inputs and existing resources | Permissions and cost-bearing resources |
|---|---|---|
| `hetzner` | `HCLOUD_TOKEN` for the intended project. Region means location, e.g. `fsn1`. | Project-scoped read/write token for one server, primary IPv4, firewall and public key. Server/system disk, IPv4 and traffic may incur charges. |
| `transip` | `--cloud PROFILE --project-id PROJECT_ID --image-id UBUNTU_UUID`. Select TransIP credentials in clouds.yaml and a catalog region, not an availability zone. Existing [`net-public`](https://www.transip.eu/knowledgebase/5561-getting-started-with-transip-openstack). | Project-scoped Nova/Neutron management and Glance reads; Cinder boot from image. One instance, 32 GiB boot volume, attached port/public IPv4, traffic; dedicated security group/rules and key pair. |
| `infomaniak` | Same three options, using Infomaniak credentials, region and Ubuntu image UUID. Existing [`ext-net1`](https://docs.infomaniak.cloud/tutorials/terraform/first_instance/). | Project-scoped Nova/Neutron management and Glance reads. One instance with flavor disk, attached port/public IPv4, traffic; dedicated security group/rules and key pair. |
| `azure` | `--subscription-id UUID --resource-group GROUP --image-version EXACT_VERSION`. Use Azure CLI or short-lived workload credentials. Existing empty resource group; Compute/Network pre-registered. Select an x86-64 size for `Canonical:ubuntu-24_04-lts:server`. | Compute and Network management scoped to the group, image/size reads. One VM, 32 GiB Standard SSD OS disk, Standard IPv4 and traffic. Own VNet, subnet, NIC, NSG and association. Never deletes the resource group. |
| `aws` | `--account-id ACCOUNT --subnet-id SUBNET --image-id AMI`. Use an AWS role/profile, a regional Canonical Noble AMI matching the instance architecture and an existing public subnet with a route to an internet gateway. | EC2 Describe plus create/tag/manage the instance, its EBS disk, ENI, key pair and security group. One VM, 32 GiB gp3, temporary public IPv4 and traffic. No new VPC, NAT gateway or Elastic IP. |

Confirm account/project, region, current rates and cost limit independently. The CLI shows resource quantities, not a price quote. Charges start at provisioning even if login or K3s installation subsequently fails.

```sh
export STATE="$HOME/.local/state/manage-next-node"
onboarding/onboard.py --state "$STATE" prepare hetzner --region fsn1 --size cx23 \
  --admin-ip "$ADMIN_IPV4" --public-key "$HOME/.ssh/admin.pub"
onboarding/onboard.py --state "$STATE" plan
onboarding/onboard.py --state "$STATE" deploy
onboarding/onboard.py --state "$STATE" status
```

`prepare` writes local files only. `plan` may download plugins and read cloud metadata; it never applies changes. `deploy` shows the single-node availability limitations and an up-to-date resource plan. Only typing `DEPLOY <installation-name>` applies **that saved plan**. No `--yes`. A single VPS is not HA. Public ingress is limited to SSH from the specified administrator address.

## Verify the first login and install the profile

Get `/etc/ssh/ssh_host_ed25519_key.pub` from an authenticated provider/serial console for this exact instance. If the console publishes cloud-init fingerprints only, independently compare the Ed25519 fingerprint there against `ssh-keygen -lf host.pub`. Do not trust an unverified `ssh-keyscan`, first-use prompt, or an IP address alone. If you cannot authenticate the key, stop.

```sh
onboarding/onboard.py --state "$STATE" install --host-key /trusted/path/host.pub
```

Only the matching identity may authenticate; passwords and agent forwarding are disabled. The CLI checks the pinned host key, login as `ubuntu`, cloud-init completion and passwordless sudo **before transferring any profile bytes**. Then it transfers only the profile over host-key-checked SSH and runs `sudo -n ./install --accept-single-node` inside its temporary directory. The profile checks node readiness. If SSH or profile installation is interrupted, retry `install` with the same state and verified host key; do not start a new deployment.

## Recover or clean up

1. Run `status`. Keep the same account/project, region, installation name and state. Wait for any previous provider API operation to settle. Never clear a live process's lock.
2. An interrupted provider mutation leaves `uncertain`. Both `deploy` and `destroy` stop: the provider may have accepted the create before its ID was saved. Compare `tofu -chdir="$STATE" show` against **all** provider inventory for this installation, including attached volumes, ports/IPs and partial creates. Match IDs and attachments, not names alone. Import verified owned objects missing from state with `tofu -chdir="$STATE" import RESOURCE_ADDRESS PROVIDER_ID` using that resource's documented import ID format. Do not delete ambiguous or unrelated objects. If state is missing, restore the backup first. Do not prepare a new directory.
3. Only after matching the physical inventory: run `onboarding/onboard.py --state "$STATE" reconcile`, confirm the inventory, then run `deploy` or `destroy` again. Deploy refuses replacements/deletions and unexpected creation for an already provisioned deployment. If drift is reported, verify the account and changes before reviewing a separate `tofu plan/apply -refresh-only`. SSH/profile failures do not change provider state.
4. **Destructive:** back up any data you need, run `onboarding/onboard.py --state "$STATE" destroy`, review and type `DESTROY <installation-name>`. A failed/interrupted delete returns to step 1. Retain the state directory until verification is complete.
5. Empty state does **not** prove zero charges. In the same project/region compare with the baseline: Hetzner server, primary IP, key and firewall; OpenStack instances, ports/IPs, key pair, security groups and available Cinder volumes; Azure VM, managed disks, public IP, NIC, NSG, subnet and VNet; AWS terminated instance, unattached EBS disks, ENI, public addresses, security group and key. Check any external backups/snapshots and subsequent billing records. Leave pre-existing projects, groups and subnets alone.

## What the tests prove

- `onboarding/tests/plans.sh /path/admin.pub /path/profile` checks all five configurations against the locked provider schemas and asserts on plans using **mock provider responses**. No cloud API calls.
- `python3 onboarding/tests/test_recovery.py` interrupts a real local OpenTofu apply after creation, verifies that retry is blocked until reconciliation, then checks the resource ID is unchanged and cleanup removes it. `python3 onboarding/tests/test_languages.py` checks the paired guides, catalog and CLI messages.
- `local-vm` uses an already running disposable Ubuntu VM with SSH forwarded only to `127.0.0.1`. `onboarding/tests/guest.sh NEW_STATE PORT ADMIN.pub HOST.pub DIFFERENT_HOST.pub PROFILE` exercises the real CLI, refusal, wrong host key and actual profile installation. Use an isolated test agent. Stop and remove the VM, disks and temporary identities separately; local destroy does not manage the emulator.
- Before each live trial, obtain separate approval for the specific account, region, size/image/network, one VM, time window, priced compute/storage/IP/traffic/tax estimate, ceiling and cleanup owner. Record initial inventory, interrupt and resume using physical IDs, verify a secure first login and Ready node, destroy, then compare final inventory and subsequent bill. Do not infer cloud installation, duplicate-free recovery or billing cleanup from local tests.
