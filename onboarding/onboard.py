#!/usr/bin/env python3
"""One private working directory per installation. No provider credentials in config."""
import argparse
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile

from messages import LANGUAGE, message

HERE = Path(__file__).resolve().parent
EXTRA = {
    'hetzner': (), 'aws': ('account_id', 'subnet_id', 'image_id'),
    'azure': ('subscription_id', 'resource_group', 'image_version'),
    'transip': ('cloud', 'project_id', 'image_id'),
    'infomaniak': ('cloud', 'project_id', 'image_id'), 'local-vm': (),
}


class UsageParser(argparse.ArgumentParser):
    def format_help(self):
        return message('usage')

    def error(self, detail):
        self.exit(2, message('invalid_arguments') + '\n' + self.format_help())


def require(ok, message_key, **fields):
    if not ok:
        raise ValueError(message(message_key, **fields))


def run(cmd, *, cwd=None, capture=False, **kwargs):
    return subprocess.run(cmd, cwd=cwd, check=True, stdout=subprocess.PIPE if capture else None,
                          **kwargs).stdout


def save(path, text):
    # Persist the in-flight marker before the first provider mutation, including on power loss.
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def key(path, kind):
    require(path.suffix == '.pub', 'public_file')
    fields = path.read_text().strip().split()
    require(len(fields) >= 2 and fields[0] == kind and re.fullmatch(r'[A-Za-z0-9+/]+=*', fields[1]),
            'key_type', kind=kind)
    public = ' '.join(fields[:2])
    info = run(['ssh-keygen', '-lf', '-'], input=(public + '\n').encode(), capture=True).split()
    require(kind != 'ssh-rsa' or int(info[0]) >= 3072, 'key_size')
    return public


def prepare(a, wd):
    require(not wd.is_relative_to(HERE.parent), 'outside_checkout')
    opts = {k: getattr(a, k) for k in EXTRA[a.provider]}
    require(all(opts.values()), 'missing_option', options=', '.join('--' + k.replace('_', '-') for k in opts if not opts[k]))
    require(all(k in opts or getattr(a, k) is None for fields in EXTRA.values() for k in fields), 'unexpected_option')
    require(opts.get('image_version', '').lower() != 'latest', 'pin_image')
    local = a.provider == 'local-vm'
    require(local or (a.region and a.size and a.admin_ip), 'cloud_options')
    require(local or a.port == 22, 'cloud_port')
    require(1 <= a.port <= 65535, 'invalid_port')
    ip = ipaddress.IPv4Address(a.admin_ip or '127.0.0.1')
    public = key(a.public_key, 'ssh-rsa')
    profile = a.profile.resolve(strict=True)
    require(all((profile / cmd).is_file() and os.access(profile / cmd, os.X_OK) for cmd in ('plan', 'install')),
            'profile_commands')
    require(all(not p.is_symlink() and (p.is_dir() or p.is_file()) for p in profile.rglob('*')), 'profile_files')
    require(not wd.is_relative_to(profile), 'outside_profile')
    module = 'openstack' if a.provider in ('transip', 'infomaniak') else a.provider
    if module == 'openstack':
        opts['transip'] = a.provider == 'transip'
    name = 'mn-' + secrets.token_hex(6)
    wd.mkdir(mode=0o700, parents=True, exist_ok=False)
    try:
        shutil.copytree(profile, wd / 'profile')
        shutil.copyfile(HERE / 'common.tf', wd / 'common.tf')
        if local:
            (wd / 'main.tf').write_text('output "public_ipv4" { value = "127.0.0.1" }\n')
        else:
            shutil.copyfile(HERE / 'modules' / (module + '.tf'), wd / 'main.tf')
            shutil.copyfile(HERE / 'locks' / (module + '.hcl'), wd / '.terraform.lock.hcl')
        opts.update(name=name, region=a.region or 'local', size=a.size or 'existing', public_key=public, admin_cidr=str(ip) + '/32')
        (wd / 'terraform.tfvars.json').write_text(json.dumps(opts))
        (wd / 'admin.pub').write_text(public + '\n')
        (wd / 'installation.json').write_text(json.dumps(dict(provider=a.provider, name=name, port=a.port)))
        save(wd / 'phase', 'new')
    except BaseException:
        shutil.rmtree(wd)
        raise
    print(message('prepared', name=name, path=wd))


def tofu(wd, *args, capture=False):
    # No inherited auto-approval, alternate state/workspace, targeted plan or debug credential logs.
    env = {k: v for k, v in os.environ.items() if not k.startswith(('TF_', 'TOFU_')) or k == 'TF_PLUGIN_CACHE_DIR'}
    return run(['tofu', *args], cwd=wd, env=env, capture=capture)


def approve(text):
    require(input(message('approval', text=text)) == text, 'declined')


def inventory(wd, info):
    opts = json.loads((wd / 'terraform.tfvars.json').read_text())
    print(f"{info['name']} | {info['provider']} | {opts['region']} | {opts['size']} | SSH: {opts['admin_cidr']}", flush=True)
    print(message('inventory_' + info['provider']), flush=True)
    if info['provider'] != 'local-vm':
        print(message('permissions_' + info['provider']), flush=True)
    for option in EXTRA[info['provider']]:
        print(f'{option}: {opts[option]}', flush=True)


def provision(wd, info, phase, action):
    destroying = action == 'destroy'
    require(phase != 'uncertain', 'uncertain')
    require(phase in ('new', 'reconciled', 'provisioned'), 'unknown_phase')
    if phase == 'provisioned':
        require((wd / 'terraform.tfstate').is_file(), 'missing_state')
    inventory(wd, info)
    if not destroying:
        run(['./plan'], cwd=wd / 'profile')
    tofu(wd, 'init', '-input=false', '-lockfile=readonly')
    plan = wd / 'pending.tfplan'
    try:
        tofu(wd, 'plan', '-input=false', '-out=' + plan.name, *(['-destroy'] if destroying else []))
        if action == 'plan':
            return
        data = json.loads(tofu(wd, 'show', '-json', plan.name, capture=True))
        require(not data.get('resource_drift'), 'drift')
        changes = [r['change']['actions'] for r in data.get('resource_changes', []) if r['mode'] == 'managed']
        require(destroying or not any('delete' in change for change in changes), 'no_replace')
        require(phase != 'provisioned' or destroying or not any('create' in change for change in changes), 'unexpected_create')
        approve(message('approve_destroy' if destroying else 'approve_deploy', name=info['name']))
        save(wd / 'phase', 'uncertain')
        tofu(wd, 'apply', '-input=false', plan.name)
        if destroying:
            remaining = tofu(wd, 'state', 'list', capture=True).strip()
            require(not remaining, 'remaining')
            print(message('empty'))
        save(wd / 'phase', 'destroyed' if destroying else 'provisioned')
    finally:
        plan.unlink(missing_ok=True)


def install(wd, info, phase, host_key):
    require(phase == 'provisioned', 'need_deploy')
    require(os.environ.get('SSH_AUTH_SOCK'), 'need_agent')
    address = str(ipaddress.IPv4Address(tofu(wd, 'output', '-raw', 'public_ipv4', capture=True).decode()))
    port = info['port']
    host = address if port == 22 else f'[{address}]:{port}'
    save(wd / 'known_hosts', f"{host} {key(host_key, 'ssh-ed25519')}\n")
    ssh = ['ssh', '-F', '/dev/null', '-T', '-p', str(port), '-i', str(wd / 'admin.pub'),
           '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'PreferredAuthentications=publickey',
           '-o', 'ForwardAgent=no', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no',
           '-o', 'GlobalKnownHostsFile=/dev/null', '-o', 'UserKnownHostsFile=./known_hosts',
           '-o', 'ConnectTimeout=15', 'ubuntu@' + address]
    # No tar stream until authenticated transport and passwordless elevation both succeed.
    run([*ssh, 'cloud-init status --wait >/dev/null && sudo -n true'], cwd=wd, stdin=subprocess.DEVNULL)
    print(message('verified'), flush=True)
    with tempfile.TemporaryFile(dir=wd) as archive:
        subprocess.run(['tar', '-cf', '-', '-C', str(wd / 'profile'), '.'], stdout=archive, check=True)
        archive.seek(0)
        command = ('set -eu; d=$(mktemp -d); trap \'rm -rf -- "$d"\' EXIT; cd "$d"; tar -xf -; '
                   f'sudo -n env MANAGE_NEXT_LANG={LANGUAGE} ./install --accept-single-node')
        run([*ssh, command], cwd=wd, stdin=archive)


def main():
    os.umask(0o077)
    p = UsageParser()
    p.add_argument('--state', required=True, type=Path)
    cmds = p.add_subparsers(dest='action', required=True)
    new = cmds.add_parser('prepare')
    new.add_argument('provider', choices=EXTRA)
    new.add_argument('--public-key', required=True, type=Path)
    new.add_argument('--profile', type=Path, default=HERE.parent / 'profiles/k3s-single-server')
    for k in ['region', 'size', 'admin_ip', *sorted({k for keys in EXTRA.values() for k in keys})]:
        new.add_argument('--' + k.replace('_', '-'))
    new.add_argument('--port', type=int, default=22)
    for action in ('plan', 'deploy', 'destroy', 'status', 'reconcile'):
        cmds.add_parser(action)
    cmds.add_parser('install').add_argument('--host-key', type=Path, required=True)
    a = p.parse_args()
    wd = a.state.resolve()
    if a.action == 'prepare':
        prepare(a, wd)
        return
    require(wd.stat().st_uid == os.getuid() and wd.stat().st_mode & 0o077 == 0, 'private_state')
    with (wd / 'onboard.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = json.loads((wd / 'installation.json').read_text())
        phase = (wd / 'phase').read_text()
        if a.action == 'status':
            inventory(wd, info)
            print(message('phase', phase=message('phase_' + phase)))
            if (wd / 'terraform.tfstate').exists():
                tofu(wd, 'state', 'list')
            if phase == 'provisioned':
                print('SSH: ubuntu@' + tofu(wd, 'output', '-raw', 'public_ipv4', capture=True).decode())
        elif a.action == 'reconcile':
            require(phase == 'uncertain', 'only_interrupted')
            inventory(wd, info)
            print(message('check_inventory'))
            approve(message('approve_inventory', name=info['name']))
            save(wd / 'phase', 'reconciled')
        elif a.action == 'install':
            install(wd, info, phase, a.host_key)
        else:
            provision(wd, info, phase, a.action)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, EOFError, subprocess.CalledProcessError, KeyboardInterrupt) as exc:
        if isinstance(exc, (EOFError, KeyboardInterrupt)):
            reason = message('cancelled')
        elif isinstance(exc, ipaddress.AddressValueError):
            reason = message('invalid_address')
        elif isinstance(exc, (json.JSONDecodeError, KeyError)):
            reason = message('invalid_state')
        elif isinstance(exc, OSError):
            reason = message('file_error', code=exc.errno, path=exc.filename or '-')
        elif isinstance(exc, subprocess.CalledProcessError):
            reason = message('command_failed', command=exc.cmd[0], code=exc.returncode)
        else:
            reason = str(exc)
        sys.exit(message('stopped', reason=reason))
