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
expansion_plan='Expansion adds two server nodes to this cluster. Budget at least 2 vCPUs, 2 GiB RAM and an SSD per node, plus workload, backup and load balancer costs. Prepare a TLS-verified API endpoint and rehearse restoring both the datastore and application data. Two voters cannot tolerate an outage. Three protect the control plane, not local disks or external connectivity.
After reviewing the expansion guide and approving this topology and its cost:
./expand --accept-expansion API_DNS BACKUP_DIRECTORY PEER_2_IPV4 PEER_3_IPV4'
bad_seed='Run on the original, version-matched embedded-etcd profile as root.'
bad_endpoint='The API endpoint must be independent of all three nodes, TLS-verified and ready in the same cluster.'
bad_backup='Recovery check failed. Verify the private snapshot, matching token and isolated restore receipt.'
bad_restore_token='Cannot stage the saved server token. Check the private backup token, the clean data directory and any existing token; do not overwrite it.'
bad_members='Unexpected or unhealthy etcd membership or node identity. Do not initialize a new cluster.'
bad_claim='Expansion plan conflicts with an existing claim, node or concurrent operation.'
bad_capacity='Each new server needs at least 2 vCPUs and 2 GiB RAM, plus workload capacity.'
expanded='Three healthy etcd voters and the original API identity verified. Failover requires a separate outage test.'
outage_pass='PASS: original application, configuration, Secret and volume data preserved; new ConfigMap written and read through the stable API with the first server stopped.'
