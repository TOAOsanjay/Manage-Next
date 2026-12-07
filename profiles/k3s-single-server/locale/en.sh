plan_text='K3s on one VPS — the same server runs the control plane and your workloads.
Allow at least 2 vCPUs and 2 GiB of RAM for K3s, plus capacity for your workloads and an SSD for etcd. This profile does not provision provider resources.

What happens if something fails?
• One pod fails: another healthy replica behind the same Service can handle new requests. An in-flight request may fail.
• The VPS fails: all replicas and the control plane go down together. There is no second VPS.
• The control plane fails: there is no second API server or datastore member to accept changes or replace pods.
• The network connection fails: there is no second route to the service. Replicas do not make local storage redundant either.

This is not a highly available cluster. It starts with one embedded-etcd member so servers can join this same cluster later. No additional nodes are provisioned now.
Restrict inbound traffic before deployment: allow SSH only from the management address and keep cluster ports private. Review this plan before approving deployment or costs.'
consent_required='Not installed. After approval, use: ./install --accept-single-node'
root_required='Run the installer as root on the target node.'
systemd_required='A Linux node with systemd is required.'
unsupported_arch='Supported architectures: amd64 and arm64.'
existing_install='Existing installation found (%s); nothing changed.'
checksum_error='K3s or install.sh SHA-256 mismatch; installation stopped.'
