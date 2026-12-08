# Expand one K3s server to three

[English](expand.md) · [Nederlands](expand.nl.md)

Use the existing profile, not three installations of `install`. The original server keeps its datastore, token, workloads and local volumes. Two new servers join it **one at a time**. The two-voter stage needs both servers online; do not stop either. Three healthy voters tolerate one server outage. This does not replicate application disks, preserve in-flight requests or make the load balancer, hosts or network redundant.

## Before approving costs or membership changes

- Record the original server and the private IPv4 addresses, SSH host keys and unique hostnames of the two new Ubuntu/systemd servers. Budget at least 2 vCPUs, 2 GiB RAM and an SSD **per server**, plus workload headroom, backup space, transfer and an independent TCP load balancer. Obtain the actual provider quote. Nothing here orders infrastructure.
- This path is for the unmodified, pinned single-server installation (except the endpoint SAN), not SQLite, an external datastore, custom cluster flags, multi-address nodes or replacing a lost voter. Check the original application, configuration, Secret and persistent-data reads before proceeding. Keep their identifiers and expected values privately for comparison.
- Prepare a stable DNS name pointing to the balancer, **not** to any server IP. Use TCP passthrough on 6443 to ready servers on 6443, initially just the seed; configure health checks and the two planned backends. All three machines and API clients must resolve and reach this address. For the seed to serve the name, add it to `tls-san` in the K3s configuration, preserving any existing entries. If a restart is needed, back up first and schedule the single-server outage separately. Never skip TLS verification. Limit SSH to management, TCP 2379–2380 to the servers, TCP 6443/10250 and the profile’s VXLAN UDP 8472 to the required private peers/clients. Never expose etcd or VXLAN publicly.
- Stage the **entire** updated profile at `/root/manage-next-k3s` on each machine, root-owned and not writable by others. Allow outbound HTTPS for the pinned installer. On the seed install Python 3 and trusted `etcdctl`/`etcdutl` matching embedded etcd. Verify root SSH access from the seed to the two target IPs using independently verified `known_hosts`; agent forwarding is not needed. Keep kubeconfig on the seed. The coordinator transfers only the server token over those verified connections, never as a command argument.

## Prepare a recoverable backup

1. On the seed run `k3s etcd-snapshot save --name before-expansion` and identify the resulting **uncompressed** snapshot with `k3s etcd-snapshot ls`. Put an off-node private copy of that exact file and `/var/lib/rancher/k3s/server/token` in a `0700` directory as `snapshot` and `token` (both `0600`). Also back up K3s configuration and your **application volume bytes** with the application's consistency procedure; an etcd snapshot only holds Kubernetes state.
2. Rehearse as root on a **clean, isolated recovery machine**, never on the source cluster. Stage the complete profile there at `/root/manage-next-k3s` and use the same verified K3s binary. From the private backup directory, stage its saved server token **before** reset. K3s `v1.37.3+k3s1` checks `server/token` under its data directory even with `--token-file`. The helper creates a private (`0600`) copy or accepts an identical private token. If it refuses, stop; do not remove or replace an existing token. Use a trusted root-controlled data directory. The profile uses the default below; if using another path for this isolated rehearsal, use that same absolute path for staging, reset and restart.

```sh
data_dir=/var/lib/rancher/k3s
/root/manage-next-k3s/stage-restore-token "$PWD/token" "$data_dir" &&
    k3s server --data-dir="$data_dir" --cluster-reset --cluster-reset-restore-path="$PWD/snapshot" --token-file="$PWD/token" --secrets-encryption --disable=traefik,servicelb
```

Only if that command succeeds, start `k3s server --data-dir="$data_dir" --token-file="$PWD/token" --secrets-encryption --disable=traefik,servicelb` there from the same shell, **without reset**. Restore volume backups separately. Check the original application objects, decrypt/read a known Secret and read known data.

3. Only after those checks, record the receipt from a second shell **on the restored machine**, in the private backup directory. This is operator evidence, not an independently signed attestation:

```sh
umask 077
uid=$(k3s kubectl --kubeconfig=/etc/rancher/k3s/k3s.yaml get namespace kube-system -o jsonpath='{.metadata.uid}') && test -n "$uid" && printf '%s %s %s\n' "$(sha256sum snapshot | cut -d' ' -f1)" "$(sha256sum token | cut -d' ' -f1)" "$uid" > restore-proof
```

Keep the off-node originals safe. Make the three files privately available on the seed (example: `/root/verified-backup`); allow scratch space for one restored datastore in `TMPDIR`. The gate compares the token and cluster UID, checks both file digests and performs a checksum-verified offline `etcdutl snapshot restore` in a temporary directory. It does not roll back live data. Repeat the rehearsal if the backup or token changes.

## Join or resume

Read `./expand` without arguments for the plan. **On the original seed only**, after approving the two hosts, backup, endpoint, cost and timing, substitute your DNS name and private IPs:

```sh
sudo /root/manage-next-k3s/expand --accept-expansion api.cluster.example /root/verified-backup 10.10.0.12 10.10.0.13
```

The command checks the seed, endpoint identity, backup, both targets and etcd membership before claiming the topology. It waits for each voter, ready Node, direct API and healthy datastore before advancing. Re-run the **same command**, with the same machines and order, after interruption. An installed unit is started, not reinitialized. During a quorum loss the preflight cannot query the API: bring the already-joined server and its original disk back online (`systemctl start k3s` on that server if its unit is stopped), then retry. If membership, identity or token differs, stop and investigate; do not remove a member, delete data, reset or run `install` to get past the guard.

## What counts as outage evidence

On a **new disposable** lab with the above topology and working load balancer, set the seed hostname and NoCloud instance ID to `mn-expand-lab-1`. Transfer the checkout to the seed. As root, before taking the backup, run `tests/k3s-expansion/probe seed api.cluster.example`. It creates an application, configuration, Secret and local-volume file. Rehearse recovery, run the expansion, repeat it, then run `tests/k3s-expansion/probe outage api.cluster.example`. The probe compares the original identities, specs and bytes, stops the seed service, creates and reads a new ConfigMap through the unchanged TLS endpoint while the service is inactive, then starts the seed again. Dispose of the lab and its credentials. Report the actual topology: co-located servers demonstrate process failure, not host failure.

Without a three-server lab, run `tests/k3s-single-server/languages`, `tests/k3s-expansion/peer-resume`, `tests/k3s-expansion/restore-token` and `tests/k3s-expansion/rollout-diag` (Bash) and `python3 tests/k3s-expansion/datastore.py` (Linux, OpenSSL, etcd, etcdctl, etcdutl). These exercise language/approval, interrupted installer state, fresh-target token staging and the redaction-safe rollout diagnostic against synthetic input and a stub `kubectl`; `datastore.py` exercises real loopback etcd recovery/quorum. **None proves Kubernetes API failover or a real restore.**

References: [K3s embedded-etcd membership](https://docs.k3s.io/datastore/ha-embedded), [K3s snapshot recovery](https://docs.k3s.io/cli/etcd-snapshot).
