#!/usr/bin/env python3
"""Disposable Linux loopback etcd only: no VM, production certificates, kubeconfig or K3s."""

from contextlib import ExitStack
import json
import os
from pathlib import Path
import secrets
import subprocess as sp
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'profiles/k3s-single-server'))
from expansion import backup_check, digest, membership, validate_endpoint


def until(fn):
    deadline = time.monotonic() + 15
    while True:
        try:
            return fn()
        except sp.CalledProcessError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(.15)


def rejects(fn, error=ValueError):
    try:
        fn()
    except error:
        return
    raise AssertionError('unsafe input accepted')


def run(root, stack):
    # Dedicated loopback IPs: the actual member URLs exercise the production planner.
    prefix = f'127.{secrets.randbelow(254) + 1}.{secrets.randbelow(254) + 1}.'
    ips = [prefix + str(i) for i in range(1, 5)]
    peer = [f'https://{ip}:2380' for ip in ips]
    client = [f'https://{ip}:2379' for ip in ips]
    key, cert = root / 'key', root / 'cert'
    env = {k: v for k, v in os.environ.items() if not k.startswith('ETCD')}
    env['GOMAXPROCS'] = '1'
    sp.run(['openssl', 'req', '-new', '-newkey', 'rsa:2048', '-nodes', '-x509', '-days', '1',
            '-subj', '/CN=disposable-etcd', '-keyout', key, '-out', cert, '-addext',
            'subjectAltName=IP:127.0.0.1,' + ','.join('IP:' + ip for ip in ips)], check=True, stderr=sp.DEVNULL)

    def ctl(i, *args):
        return sp.run(['etcdctl', '--command-timeout=2s', '--endpoints=' + client[i],
                       '--cacert=' + str(cert), *args], env=env, check=True,
                      stdout=sp.PIPE, stderr=sp.PIPE, text=True).stdout.strip()

    def cluster(indices):
        return ','.join(f'n{i}={peer[i]}' for i in indices)

    def start(i, indices, existing=False):
        p = sp.Popen(['etcd', '--name', f'n{i}', '--data-dir', root / f'db{i}',
                      '--initial-cluster', cluster(indices), '--initial-cluster-state', 'existing' if existing else 'new',
                      '--listen-peer-urls', peer[i], '--initial-advertise-peer-urls', peer[i],
                      '--listen-client-urls', client[i], '--advertise-client-urls', client[i],
                      '--cert-file', cert, '--key-file', key, '--peer-cert-file', cert,
                      '--peer-key-file', key, '--peer-trusted-ca-file', cert], env=env,
                     stdout=sp.DEVNULL, stderr=stack.enter_context((root / f'log{i}').open('w')))
        def stop():
            if p.poll() is None:
                p.terminate()
                p.wait(timeout=10)
        stack.callback(stop)
        return stop

    def members():
        return json.loads(ctl(0, '-w', 'json', 'member', 'list'))['members']

    stop_seed = start(0, [0])
    until(lambda: ctl(0, 'put', 'before', 'original'))
    assert membership(members(), ips[:3]) == {0: True}
    backup = root / 'backup'
    backup.mkdir(mode=0o700)
    snap, token, receipt = [backup / name for name in ('snapshot', 'token', 'restore-proof')]
    ctl(0, 'snapshot', 'save', snap)
    token.write_text('fixture token\n')
    live_token = root / 'live-token'
    live_token.write_bytes(token.read_bytes())
    identity = 'fixture-cluster'
    receipt.write_text(f'{digest(snap)} {digest(token)} {identity}\n')
    backup_check(backup, identity, live_token)
    rejects(lambda: backup_check(backup, 'other-cluster', live_token))
    live_token.write_text('rotated\n')
    rejects(lambda: backup_check(backup, identity, live_token))
    live_token.write_bytes(token.read_bytes())
    sp.run(['etcdutl', 'snapshot', 'restore', snap, '--name', 'n3', '--data-dir', root / 'db3',
            '--initial-cluster', cluster([3]), '--initial-advertise-peer-urls', peer[3]], check=True, env=env)
    stop_copy = start(3, [3])
    assert until(lambda: ctl(3, 'get', 'before', '--print-value-only')) == 'original'
    stop_copy()
    with snap.open('r+b') as f:
        f.seek(-1, 2)
        last = f.read(1)[0]
        f.seek(-1, 2)
        f.write(bytes([last ^ 1]))
    receipt.write_text(f'{digest(snap)} {digest(token)} {identity}\n')
    rejects(lambda: backup_check(backup, identity, live_token), sp.CalledProcessError)
    for i in (1, 2):
        until(lambda: ctl(0, 'member', 'add', f'n{i}', '--peer-urls=' + peer[i], '--learner'))
        partial = members()  # An interrupted join: allocated learner has never started.
        assert membership(partial, ips[:3]) == {j: j < i for j in range(i + 1)}
        rejects(lambda: membership(partial, [ips[0], ips[3], ips[2]]))
        learner = next(m for m in partial if m.get('isLearner'))
        start(i, range(i + 1), existing=True)
        until(lambda: ctl(0, 'member', 'promote', format(learner['ID'], 'x')))
        assert membership(members(), ips[:3]) == dict.fromkeys(range(i + 1), True)
    stop_seed()
    until(lambda: ctl(1, 'put', 'during', 'new'))
    assert ctl(2, 'get', 'during', '--print-value-only') == 'new'
    assert ctl(2, 'get', 'before', '--print-value-only') == 'original'
    rejects(lambda: validate_endpoint(ips[0], ips[:3]))
    print('PASS etcd snapshot restore/read, corrupt snapshot and mismatched token/identity rejection, two interrupted learner joins, two-voter write/read. Not a Kubernetes API test.')


if __name__ == '__main__':
    os.umask(0o077)
    os.environ.update({k: k for k in ('bad_backup', 'bad_members', 'bad_endpoint')})
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        try:
            run(Path(tmp), stack)
        except Exception:
            for log in Path(tmp).glob('log*'):
                print(log.name, *log.read_text().splitlines()[-4:], sep='\n', file=sys.stderr)
            raise
