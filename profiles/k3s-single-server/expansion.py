"""Expand only the default IPv4 embedded-etcd profile. Invoked by ./expand."""

import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time


STATE = Path('/var/lib/manage-next/k3s-single-server')
DATA = Path('/var/lib/rancher/k3s/server')
BIN = '/usr/local/bin/k3s'
KUBE = [BIN, 'kubectl', '--kubeconfig=/etc/rancher/k3s/k3s.yaml', '--request-timeout=12s']
ETCD = ['etcdctl', '--command-timeout=12s',
        *(f'--{option}={DATA}/tls/etcd/{file}' for option, file in
          [('cacert', 'server-ca.crt'), ('cert', 'client.crt'), ('key', 'client.key')])]


def require(ok, message):
    if not ok:
        raise ValueError(os.environ[message])


def output(*argv):
    return subprocess.check_output(argv, text=True, stdin=subprocess.DEVNULL).strip()


def uid(kube):
    return output(*kube, 'get', 'ns', 'kube-system', '-o', 'jsonpath={.metadata.uid}')


def digest(file):
    with file.open('rb') as stream:
        h = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
        return h.hexdigest()


def backup_check(folder, cluster, live_token):
    snapshot, token = folder / 'snapshot', folder / 'token'
    # The receipt is supplied by the operator after an isolated K3s restore, not by the live seed.
    require(token.stat().st_mode & 0o077 == 0 and snapshot.stat().st_mode & 0o077 == 0
            and token.read_bytes() == live_token.read_bytes() and token.stat().st_size > 0, 'bad_backup')
    require((folder / 'restore-proof').read_text().split() == [digest(snapshot), digest(token), cluster], 'bad_backup')
    with tempfile.TemporaryDirectory() as work:
        subprocess.run(['etcdutl', 'snapshot', 'restore', str(snapshot), '--data-dir', work + '/db'], check=True)


def membership(members, ips):
    """Only a prefix of our planned peers, optionally ending in one learner, is resumable."""
    peers = {f'https://{ip}:2380': i for i, ip in enumerate(ips)}
    slots = {}
    for member in members:
        urls = member['peerURLs']
        require(len(urls) == 1 and urls[0] in peers, 'bad_members')
        slot = peers[urls[0]]
        require(slot not in slots, 'bad_members')
        slots[slot] = not member.get('isLearner', False) and bool(member.get('name'))
    require(slots.get(0) and set(slots) == set(range(len(slots)))
            and all(slots[i] for i in range(len(slots) - 1)), 'bad_members')
    return slots


def validate_endpoint(host, ips):
    require(re.fullmatch(r'(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', host), 'bad_endpoint')
    addresses = {ipaddress.ip_address(a[4][0]) for a in socket.getaddrinfo(host, 6443)}
    require(addresses and all(not (a.is_loopback or a.is_unspecified or str(a) in ips) for a in addresses), 'bad_endpoint')


def peer(ip, *args, token=None):
    # argv crosses a remote shell. Every argument is a validated address, DNS name,
    # digest, fixed command or locale; no backup paths or credentials cross in argv.
    cmd = ['ssh', '-T', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes', '-oConnectTimeout=10',
           '-oForwardAgent=no', '-oClearAllForwardings=yes', 'root@' + ip,
           'MANAGE_NEXT_LANG=' + os.environ['language'], '/root/manage-next-k3s/peer', *args]
    if token is None:
        return output(*cmd)
    with token.open('rb') as f:
        subprocess.run(cmd, check=True, stdin=f)


def expand(host, folder, targets):
    require(os.geteuid() == 0 and (STATE / 'installed').is_file() and
            (DATA / 'db/etcd/member/snap/db').is_file(), 'bad_seed')
    # Serialize coordinators without creating any claim before all preflights pass.
    lock = os.open(STATE, os.O_RDONLY)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    cluster = uid(KUBE)
    require(re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', cluster), 'bad_seed')
    seed = socket.gethostname().lower()
    seed_ip = output(*KUBE, 'get', 'node', seed, '-o', 'jsonpath={.status.addresses[?(@.type=="InternalIP")].address}')
    ips = [str(ipaddress.IPv4Address(ip)) for ip in [seed_ip, *targets]]
    require(len(set(ips)) == 3 and not any(ipaddress.ip_address(ip).is_loopback for ip in ips), 'bad_members')
    validate_endpoint(host, ips)
    kube = [*KUBE, '--server=https://' + host + ':6443']
    require(uid(kube) == cluster and output(*kube, 'get', '--raw=/readyz') == 'ok', 'bad_endpoint')
    require(output(BIN, '--version').split()[2] == os.environ['version'], 'bad_seed')
    token = DATA / 'token'
    backup_check(folder, cluster, token)
    plan = ' '.join([cluster, host, *ips])
    key = hashlib.sha256(plan.encode()).hexdigest()
    record = STATE / 'expansion'

    def slots():
        return membership(json.loads(output(*ETCD, '--endpoints=https://127.0.0.1:2379',
                                            '-w', 'json', 'member', 'list'))['members'], ips)

    members = slots()
    require(len(members) == 1 or record.exists(), 'bad_claim')
    output(*ETCD, '--endpoints=https://127.0.0.1:2379', 'endpoint', 'health')
    names = [seed]
    ids = {Path('/etc/machine-id').read_text().strip()}
    for i, ip in enumerate(targets, 1):
        name, machine, state = peer(ip, 'check', key, host, ip).split()
        require(re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', name) and name not in names and
                re.fullmatch(r'[0-9a-f]{32}', machine) and machine not in ids, 'bad_members')
        require(state == 'claimed' or state == 'clean' and i not in members and not output(
            *kube, 'get', 'node', name, '--ignore-not-found', '-o', 'name'), 'bad_claim')
        names.append(name)
        ids.add(machine)
        plan += ' ' + name + ' ' + machine
    # Persist the topology atomically before either join. Losing SSH never changes the plan.
    if record.exists():
        require(record.read_text() == plan, 'bad_claim')
    else:
        with tempfile.NamedTemporaryFile(dir=STATE, delete=False) as tmp:
            tmp.write(plan.encode())
        os.replace(tmp.name, record)
    for i, ip in enumerate(targets, 1):
        peer(ip, 'join', key, host, ip, token=token)
        deadline = time.monotonic() + 180
        while not slots().get(i):
            require(time.monotonic() < deadline, 'bad_members')
            time.sleep(2)
        output(*kube, 'wait', '--for=create', 'node/' + names[i], '--timeout=180s')
        output(*kube, 'wait', '--for=condition=Ready', 'node/' + names[i], '--timeout=180s')
        labels = json.loads(output(*kube, 'get', 'node', names[i], '-o', 'json'))['metadata']['labels']
        require(all('node-role.kubernetes.io/' + role in labels for role in ('control-plane', 'etcd')), 'bad_members')
        direct = [*KUBE, '--server=https://' + ip + ':6443', '--tls-server-name=' + host]
        require(uid(direct) == cluster and output(*direct, 'get', '--raw=/readyz') == 'ok', 'bad_endpoint')
        # Do not progress through an unhealthy two-voter window.
        endpoints = ','.join(f'https://{addr}:2379' for addr in ips[:i + 1])
        output(*ETCD, '--endpoints=' + endpoints, 'endpoint', 'health')
    require(slots() == {0: True, 1: True, 2: True} and uid(kube) == cluster, 'bad_members')
    print(os.environ['expanded'])


if __name__ == '__main__':
    try:
        require(len(sys.argv) == 6 and sys.argv[1] == '--accept-expansion', 'expansion_plan')
        expand(sys.argv[2], Path(sys.argv[3]).resolve(), sys.argv[4:6])
    except (OSError, ValueError, subprocess.CalledProcessError, KeyError) as error:
        sys.exit(str(error))
