# K3s on one VPS

[English](README.md) · [Nederlands](README.nl.md)

## Before ordering the server

Run `profiles/k3s-single-server/plan` on your workstation. English is the default; set `MANAGE_NEXT_LANG=nl` for Dutch. Allow at least 2 vCPUs and 2 GiB RAM for K3s, extra capacity for workloads, and SSD storage for etcd.

The control plane and workloads share one server. If a pod fails, another healthy replica behind its Service can serve new requests; an in-flight request may fail. If the VPS fails, **all** replicas go down. The control plane, network connection and local disk each lack a redundant counterpart. Do not select this profile if you need node-level high availability.

## Install or resume

1. Review the plan before approving deployment or costs. Provisioning, the firewall and first SSH login belong to the provider onboarding, not this profile. Allow inbound SSH only from your management address; keep cluster ports private.
2. Over a verified SSH connection, transfer the **entire profile directory**, including `messages` and `locale/`, to a clean Ubuntu server (amd64 or arm64) with systemd, curl and outbound HTTPS. Protect the transferred directory from other writers before executing it as root.
3. **On that server**, run `sudo ./install --accept-single-node` from the directory. Use `sudo MANAGE_NEXT_LANG=nl ./install --accept-single-node` for Dutch. The installer verifies the pinned K3s binary and upstream installer by SHA-256. After interruption, repeat the same command on the same node. Do not delete the datastore or server token.
4. Check `sudo k3s kubectl get nodes` over SSH. Expect one `Ready` server. Keep the admin kubeconfig and server token on the node; do not copy them to onboarding.

This profile starts one embedded-etcd member instead of SQLite. Additional servers can later join the **same** cluster without a datastore conversion. Expansion requires a backup and a stable API endpoint; this profile does not perform it.

## Verify locally

Use Linux with Bash, `qemu-system-x86_64`, `qemu-img`, `xorrisofs`, curl, coreutils, 4 GiB of guest memory and space for a disposable VM. KVM is optional. The guest needs outbound HTTPS for K3s and container images. From the project root:

```sh
image="${TMPDIR:-/tmp}/noble-server-cloudimg-amd64.img"
curl -fL 'https://cloud-images.ubuntu.com/noble/20261017/noble-server-cloudimg-amd64.img' -o "$image"
tests/k3s-single-server/languages
tests/k3s-single-server/run "$image"
```

The first check compares language keys, paired guides and actual CLI output. The second verifies the base image digest and boots a fresh disk without host port forwarding, SSH keys or an existing kubeconfig. The guest installs the profile twice, starts two HTTP replicas and probes the Service while deleting one pod. Cordoning the node keeps the replacement `Pending`: only the survivor can answer. After uncordoning, both replicas must become ready. Look for `PASS mn-k3s-podtest` and exit code 0. Only the downloaded base image is retained. Use `MANAGE_NEXT_LANG=nl` to run the acceptance test in Dutch; output from upstream tools is unchanged.
