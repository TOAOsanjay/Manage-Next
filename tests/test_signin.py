"""Sign-in and recovery ceremonies acceptance (#130): one loopback ceremony
server per solution, uniform denials, single-use credentials, scoped
handoffs and operator maintenance behind a fresh-authentication ceremony.

The block is Rust-native (Phase 2): the acceptance surface is the addon
binary over loopback HTTP plus PTY maintenance subcommands, the same
black-box shape the harness adapter uses for the audit block. This module
witnesses the full #130 coverage: the activation gate (named identity
ownership plus approved policy and activation decision references) in
English and Dutch, the code/authenticator/passkey/recovery ceremonies with
enumeration-safe answers, second-factor gating, the shared rate limit,
delivery-adapter outages, scoped sign-ins and single-use handoffs, the
cross-site and retired-link defenses, role hints, metadata-only state with
purge/consume maintenance, the hosted-mode contract and catalog parity.

Run: python3 -m unittest discover -s tests -p test_signin.py
Requires: ( cd rust && cargo build -p addon-signin )
"""

import base64
import errno
import hashlib
import hmac
import json
import os
import pty
import re
import select
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import unittest
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from string import Formatter

ROOT = Path(__file__).resolve().parents[1]
CATALOGS = {lang: json.loads((ROOT / 'locales' / f'signin.{lang}.json').read_text(encoding='utf-8'))
            for lang in ('en', 'nl')}
CSP = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
HOST_TOKEN = 'synthetic-host' + '-token'
PASSPHRASE = 'synthetic-operator-passphrase' + '-do-not-display'
WRONG_PASSPHRASE = 'synthetic-wrong-passphrase-do-not-display'
SALT = b'synthetic-salt16'
CREDENTIAL = {'salt': SALT.hex(),
              'verifier': hashlib.scrypt(PASSPHRASE.encode(), salt=SALT, n=2 ** 15, r=8, p=1,
                                         dklen=64, maxmem=64 * 1024 ** 2).hex()}
TOTP_SECRET = 'JBSWY3DP' + 'EHPK3PXP'
SCOPE_TOTP_SECRET = 'KRSXG5CT' + 'MVRXEZLU'
RECOVERY_CODES = ('break-glass-one', 'break-glass-two')
VAULT_CODE = 'vault-recovery'
SEED_HEX = '11' * 32
STATE_KEYS = {'kind', 'id', 'identity', 'scope', 'expires', 'window_start', 'attempts'}
HEX32 = re.compile(r'[0-9a-f]{32}')
HEX64 = re.compile(r'[0-9a-f]{64}')
HEX128 = re.compile(r'[0-9a-f]{128}')
COOKIE = re.compile(r'mn_session=([0-9a-f]{32}); HttpOnly; SameSite=Strict; Path=/')
CANONICAL_TIME = re.compile(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z')
DENIED = '{"outcome":"denied"}'
SENT = '{"outcome":"sent"}'


def binary():
    override = os.environ.get('MN_SIGNIN_BIN')
    path = Path(override) if override else ROOT / 'rust' / 'target' / 'debug' / 'mn-signin'
    if not path.is_file():
        raise RuntimeError(f'Rust binary not found at {path}; build it with '
                           f"'cargo build -p addon-signin' in rust/")
    return str(path)


def spawn_env(lang='en', **extra):
    env = dict(os.environ, MN_ROOT=str(ROOT), SIGNIN_LANG=lang)
    env.pop('MN_VALIDATE_ONLY', None)
    env.update(extra)
    return env


def digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def solution(**overrides):
    """A complete synthetic ceremony solution; overrides replace top-level keys."""
    data = {
        'version': 1,
        'name': 'Sample',
        'identity_owner': 'Sanjay',
        'policy_reference': 'signin-policy-v1',
        'activation_decision': 'synthetic-decision-signin-1',
        'methods': ['code', 'authenticator', 'recovery', 'passkey'],
        'rate_limit': {'window_seconds': 60, 'max_attempts': 50},
        'code_ttl_seconds': 300,
        'session_ttl_seconds': 900,
        'handoff_ttl_seconds': 120,
        'role_hint_ttl_seconds': 300,
        'delivery': {'outbox': 'delivery/outbox.json'},
        'state': 'signin-state.json',
        'operators': {'sanjay': dict(CREDENTIAL)},
        'readers': ['reader'],
        'identities': {
            'ada': {'workspace': 'Ada workspace', 'role': 'owner',
                    'authenticator': TOTP_SECRET},
            'bob': {'workspace': 'Bob workspace', 'role': 'member'},
            'vera': {'workspace': 'Vera workspace', 'role': 'auditor',
                     'authenticator': TOTP_SECRET, 'second_factor': 'authenticator'},
            'rex': {'workspace': 'Rex workspace', 'role': 'recovering',
                    'authenticator': TOTP_SECRET, 'second_factor': 'authenticator',
                    'recovery_codes': [digest(code) for code in RECOVERY_CODES]},
        },
        'scopes': {
            'team': {'members': ['ada', 'vera'], 'workspace': 'Team workspace',
                     'authenticator': {'holder': 'ada', 'secret': SCOPE_TOTP_SECRET}},
            'vault': {'members': ['rex'], 'workspace': 'Vault workspace',
                      'recovery_codes': [digest(VAULT_CODE)]},
        },
        'retired_links': ['old-link'],
    }
    data.update(overrides)
    return data


def write_solution(root, **overrides):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / 'delivery').mkdir(exist_ok=True)
    config = root / 'signin.json'
    config.write_text(json.dumps(solution(**overrides)), encoding='utf-8')
    return config


def totp(secret=TOTP_SECRET, step=0):
    """RFC 6238 TOTP: HMAC-SHA1, 30 s step, 6 digits, dynamic truncation."""
    counter = int(time.time()) // 30 + step
    mac = hmac.new(base64.b32decode(secret), struct.pack('>q', counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    binary = ((mac[offset] & 0x7F) << 24) | (mac[offset + 1] << 16) \
        | (mac[offset + 2] << 8) | mac[offset + 3]
    return f'{binary % 10 ** 6:06d}'


def wrong_totp(secret=TOTP_SECRET):
    """A code that matches none of the three accepted windows."""
    accepted = {totp(secret, step) for step in (-1, 0, 1)}
    candidate = 0
    while f'{candidate:06d}' in accepted:
        candidate += 1
    return f'{candidate:06d}'


def outbox_entries(root):
    path = Path(root) / 'delivery' / 'outbox.json'
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding='utf-8'))


def state_records(root):
    path = Path(root) / 'signin-state.json'
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding='utf-8'))['records']


def assert_block_headers(test, body, headers, mime):
    """The unchanged block header contract on every ceremony response."""
    test.assertEqual(headers['content-type'], f'{mime}; charset=utf-8')
    test.assertEqual(headers['content-length'], str(len(body.encode('utf-8'))))
    test.assertEqual(headers['cache-control'], 'no-store')
    test.assertEqual(headers['x-content-type-options'], 'nosniff')
    test.assertEqual(headers['content-security-policy'], CSP)


def session_of(test, headers):
    cookie = headers.get('set-cookie')
    test.assertIsNotNone(cookie, f'no session cookie in {headers!r}')
    match = COOKIE.fullmatch(cookie)
    test.assertIsNotNone(match, f'unexpected cookie shape: {cookie!r}')
    return match.group(1)


class Requester:
    """One loopback HTTP request against a running ceremony server."""

    def __init__(self, port):
        self.port = port
        self.origin = f'http://127.0.0.1:{port}'

    def __call__(self, path, method='GET', body=None, raw=None, headers=None, cookie=None):
        sent_headers = {name: value for name, value in (headers or {}).items()
                        if value is not None}
        if cookie is not None:
            sent_headers['Cookie'] = f'mn_session={cookie}'
        payload = None
        if raw is not None:
            payload = raw if isinstance(raw, bytes) else raw.encode('utf-8')
        elif body is not None:
            payload = json.dumps(body).encode('utf-8')
            sent_headers.setdefault('Content-Type', 'application/json')
        conn = HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            conn.request(method, path, body=payload, headers=sent_headers)
            response = conn.getresponse()
            data = response.read().decode('utf-8')
            return response.status, data, {name.lower(): value
                                           for name, value in response.getheaders()}
        finally:
            conn.close()


def _stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    for stream in (proc.stdout, proc.stderr):
        if stream:
            stream.close()


@contextmanager
def server(config, lang='en'):
    """Spawn the parity CLI ceremony server and serve requests over HTTP."""
    proc = subprocess.Popen([binary(), str(config), '--port', '0'],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=spawn_env(lang), start_new_session=True)
    try:
        line = proc.stdout.readline()
        match = re.fullmatch(r'(.*?)http://127\.0\.0\.1:(\d+)/\n', line)
        if not match:
            raise RuntimeError(f'unexpected ready line: {line!r} / {proc.stderr.read()!r}')
        if match.group(1) != CATALOGS[lang]['cli_ready'].split('{url}')[0]:
            raise RuntimeError(f'unexpected ready prefix: {line!r}')
        yield Requester(int(match.group(2)))
    finally:
        _stop(proc)


@contextmanager
def hosted(config, token=HOST_TOKEN, lang='en'):
    """Spawn the addon in hosted mode (`serve`), as the mn-cluster core does.

    Proves the out-of-process least-privilege boundary: loopback bind, the
    fixed ready line, health routes with no identity, the operator-only
    state route behind the per-spawn host token plus the gateway-injected
    identity, and the very same ceremony routes without any of that.
    """
    proc = subprocess.Popen([binary(), 'serve', '--config', str(config), '--port', '0'],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=spawn_env(lang, MN_HOST_TOKEN=token),
                            start_new_session=True)
    try:
        line = proc.stdout.readline()
        match = re.fullmatch(r'Ready: http://127\.0\.0\.1:(\d+)/\n', line)
        if not match:
            raise RuntimeError(f'unexpected ready line: {line!r} / {proc.stderr.read()!r}')
        yield Requester(int(match.group(1)))
    finally:
        _stop(proc)


def cli(config, *args, lang='en', validate_only=False, timeout=20):
    env = spawn_env(lang)
    if validate_only:
        env['MN_VALIDATE_ONLY'] = '1'
    return subprocess.run([binary(), str(config), *args], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=timeout, env=env)


def tty_cli(config, prompts, *args, lang='en'):
    """Drive a maintenance subcommand through the PTY ceremony.

    Mirrors the `change_cli` idiom: wait for each prompt in the merged
    transcript, answer it, then drain to EOF and report the exit code.
    """
    command = [binary(), str(config), *args]
    env = spawn_env(lang)
    pid, master = pty.fork()
    if pid == 0:
        try:
            os.execve(command[0], command, env)
        finally:
            os._exit(127)
    output = bytearray()
    deadline = time.monotonic() + 30
    waited = False

    def read():
        if not select.select([master], [], [], max(0.0, deadline - time.monotonic()))[0]:
            return False
        try:
            chunk = os.read(master, 8192)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            return False
        output.extend(chunk)
        return bool(chunk)

    try:
        for prompt, answer in prompts:
            marker = prompt.encode()
            while marker not in output:
                if not read():
                    raise RuntimeError(f'timeout waiting for {prompt!r}: '
                                       f'{output.decode(errors="replace")!r}')
            os.write(master, (answer + '\n').encode())
        while read():
            pass
        _, status = os.waitpid(pid, 0)
        waited = True
        return os.waitstatus_to_exitcode(status), output.decode(errors='replace')
    finally:
        os.close(master)
        if not waited:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
            try:
                os.waitpid(pid, 0)
            except ChildProcessError:
                pass


def maintenance_prompts(lang, word=None, passphrase=PASSPHRASE):
    messages = CATALOGS[lang]
    word = messages['confirm_word'] if word is None else word
    return [(messages['confirm_prompt'] + ' ', word),
            (messages['operator_passphrase'], passphrase)]


def code_signin(test, request, root, identity):
    """The full code ceremony; returns (body dict, headers) of the redeem."""
    test.assertEqual(request('/code/request', 'POST', body={'identity': identity})[:2],
                     (200, SENT))
    code = outbox_entries(root)[-1]['code']
    status, body, headers = request('/code/redeem', 'POST',
                                    body={'identity': identity, 'code': code})
    test.assertEqual(status, 200, body)
    return json.loads(body), headers


def totp_signin(test, request, identity, secret=TOTP_SECRET):
    status, body, headers = request('/authenticator/signin', 'POST',
                                    body={'identity': identity, 'code': totp(secret)})
    test.assertEqual(status, 200, body)
    return json.loads(body), headers


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.counter = 0

    def fresh(self, **overrides):
        """A brand-new solution directory; returns (root, config path)."""
        self.counter += 1
        root = self.base / f'solution-{self.counter}'
        return root, write_solution(root, **overrides)


class Launcher(unittest.TestCase):
    """The ready line, the clean SIGTERM shutdown and the bind refusal."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.config = write_solution(self.root)

    def test_ready_line_and_clean_shutdown_in_both_languages(self):
        for lang, messages in CATALOGS.items():
            with self.subTest(lang=lang):
                proc = subprocess.Popen([binary(), str(self.config), '--port', '0'],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        text=True, env=spawn_env(lang),
                                        start_new_session=True)
                try:
                    line = proc.stdout.readline()
                    match = re.fullmatch(r'.*?http://127\.0\.0\.1:(\d+)/\n', line)
                    self.assertIsNotNone(match, f'unexpected ready line: {line!r}')
                    url = f'http://127.0.0.1:{match.group(1)}/'
                    # Exactly one line, the catalog ready message, no password prompt.
                    self.assertEqual(line, messages['cli_ready'].format(url=url) + '\n')
                    # Touch the loopback surface once: a served request proves
                    # the runtime sits in the serve loop with its SIGTERM
                    # handler armed before the shutdown signal arrives.
                    self.assertEqual(Requester(int(match.group(1)))('/')[0], 200)
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    self.assertEqual(proc.returncode, 0)
                    self.assertEqual(proc.stdout.read(), '')
                finally:
                    _stop(proc)

    def test_busy_port_is_refused(self):
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            sock.listen(1)
            port = sock.getsockname()[1]
            result = subprocess.run([binary(), str(self.config), '--port', str(port)],
                                    stdin=subprocess.DEVNULL, capture_output=True,
                                    text=True, timeout=20, env=spawn_env())
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, CATALOGS['en']['cli_bind'] + '\n')


class ActivationGate(TempCase):
    """Named identity ownership plus approved policy and activation
    decision references gate activation, before any prompt or bind."""

    def setUp(self):
        super().setUp()
        self.root = self.base / 'solution'
        self.root.mkdir()
        (self.root / 'delivery').mkdir()
        self.sibling = self.base / 'other.json'
        self.sibling.write_text('[]', encoding='utf-8')
        (self.root / 'outside.json').symlink_to(self.sibling)
        (self.root / 'loop.json').symlink_to('loop.json')
        self.config = self.root / 'signin.json'

    def run_cli(self, contents, lang='en', extra_env=None):
        self.config.write_text(contents, encoding='utf-8')
        env = spawn_env(lang)
        env.update(extra_env or {})
        result = subprocess.run([binary(), str(self.config), '--port', '0'],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=20, env=env)
        return result

    def test_invalid_configurations_never_activate_in_either_language(self):
        def drop(key):
            data = solution()
            del data[key]
            return json.dumps(data)

        def identity(name, **changes):
            data = solution()
            data['identities'][name].update(changes)
            return json.dumps(data)

        def scope(name, **changes):
            data = solution()
            data['scopes'][name].update(changes)
            return json.dumps(data)

        renamed = solution()
        renamed['identities']['Ada'] = renamed['identities'].pop('ada')
        cases = {
            'missing identity owner': drop('identity_owner'),
            'blank identity owner': json.dumps(solution(identity_owner=' ')),
            'missing policy reference': drop('policy_reference'),
            'blank policy reference': json.dumps(solution(policy_reference='')),
            'padded policy reference': json.dumps(solution(policy_reference=' signin-policy-v1 ')),
            'missing activation decision': drop('activation_decision'),
            'blank activation decision': json.dumps(solution(activation_decision=' ')),
            'bad version': json.dumps(solution(version=2)),
            'boolean version': json.dumps(solution(version=True)),
            'blank name': json.dumps(solution(name=' ')),
            'unknown top-level key': json.dumps(solution(surprise=1)),
            'no methods': json.dumps(solution(methods=[])),
            'duplicate methods': json.dumps(solution(methods=['code', 'code'])),
            'unknown method': json.dumps(solution(methods=['password'])),
            'zero rate window': json.dumps(
                solution(rate_limit={'window_seconds': 0, 'max_attempts': 5})),
            'boolean rate attempts': json.dumps(
                solution(rate_limit={'window_seconds': 60, 'max_attempts': True})),
            'unknown rate limit key': json.dumps(
                solution(rate_limit={'window_seconds': 60, 'max_attempts': 5, 'surprise': 1})),
            'negative code ttl': json.dumps(solution(code_ttl_seconds=-1)),
            'fractional session ttl': json.dumps(solution(session_ttl_seconds=1.5)),
            'missing handoff ttl': drop('handoff_ttl_seconds'),
            'no operators': json.dumps(solution(operators={})),
            'short operator salt': json.dumps(
                solution(operators={'sanjay': {'salt': '00', 'verifier': '0' * 128}})),
            'non-hex operator salt': json.dumps(
                solution(operators={'sanjay': {'salt': 'g' * 32, 'verifier': '0' * 128}})),
            'unknown operator field': json.dumps(
                solution(operators={'sanjay': {'salt': SALT.hex(), 'verifier': '0' * 128,
                                               'surprise': 1}})),
            'blank reader': json.dumps(solution(readers=['reader', ' '])),
            'uppercase identity': json.dumps(renamed),
            'no identities': json.dumps(solution(identities={})),
            'identity without workspace': json.dumps(
                solution(identities={'ada': {'role': 'owner'}})),
            'bad authenticator secret': identity('ada', authenticator='not base32!'),
            'bad passkey verifying key': identity('ada', passkey='0' * 63),
            'unknown identity field': identity('ada', surprise=1),
            'second factor without credential': identity('ada', second_factor='recovery'),
            'unknown second factor kind': identity('ada', second_factor='sms'),
            'bad recovery digest': identity('rex', recovery_codes=['xyz']),
            'duplicate recovery digest': identity(
                'rex', recovery_codes=[digest(RECOVERY_CODES[0])] * 2),
            'unknown scope member': scope('team', members=['nobody']),
            'duplicate scope member': scope('team', members=['ada', 'ada']),
            'no scope members': scope('team', members=[]),
            'scope holder not a member': scope(
                'team', authenticator={'holder': 'rex', 'secret': SCOPE_TOTP_SECRET}),
            'bad retired link id': json.dumps(solution(retired_links=['Old-Link'])),
            'duplicate retired link': json.dumps(solution(retired_links=['old-link', 'old-link'])),
            'absolute state path': json.dumps(solution(state=str(self.sibling))),
            'parent state path': json.dumps(solution(state='../other.json')),
            'state is the configuration': json.dumps(solution(state='signin.json')),
            'state symlink escape': json.dumps(solution(state='outside.json')),
            'state symlink loop': json.dumps(solution(state='loop.json')),
            'outbox symlink escape': json.dumps(solution(delivery={'outbox': 'outside.json'})),
            'outbox symlink loop': json.dumps(solution(delivery={'outbox': 'loop.json'})),
            'duplicate keys': json.dumps(solution())[:-1] + ', "readers": ["other"]}',
            'malformed JSON': '{',
        }
        self.assertGreaterEqual(len(cases), 15)
        for lang, messages in CATALOGS.items():
            expected = messages['cli_config'].format(version=1) + '\n'
            for case, contents in cases.items():
                with self.subTest(lang=lang, case=case):
                    result = self.run_cli(contents, lang=lang)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, '')
                    # The configuration error precedes any prompt or bind.
                    self.assertEqual(result.stderr, expected)
                    self.assertEqual(self.config.read_text(encoding='utf-8'), contents)
                    self.assertEqual(self.sibling.read_text(encoding='utf-8'), '[]')
                    # Nothing was written anywhere in the solution directory.
                    self.assertEqual(sorted(entry.name for entry in self.root.iterdir()),
                                     ['delivery', 'loop.json', 'outside.json', 'signin.json'])

    def test_valid_configuration_validates_without_a_terminal(self):
        for lang in CATALOGS:
            with self.subTest(lang=lang):
                result = self.run_cli(json.dumps(solution()), lang=lang,
                                      extra_env={'MN_VALIDATE_ONLY': '1'})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, '')

    def test_cli_help_and_unknown_language(self):
        for lang, messages in CATALOGS.items():
            with self.subTest(lang=lang):
                for flag in ('--help', '-h'):
                    result = subprocess.run([binary(), flag], capture_output=True,
                                            text=True, timeout=20, env=spawn_env(lang))
                    self.assertEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, messages['cli_help'])
                    self.assertEqual(result.stderr, '')
        result = subprocess.run([binary(), '--help'], capture_output=True, text=True,
                                timeout=20, env=spawn_env('de'))
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr,
                         CATALOGS['en']['cli_language'] + '\n' + CATALOGS['nl']['cli_language'] + '\n')

    def test_bad_arguments_are_usage_refusals(self):
        bad = [
            [],
            ['--port'],
            ['--port', '0'],
            [str(self.config), 'bogus'],
            [str(self.config), '--port'],
            [str(self.config), '--port', 'x'],
            [str(self.config), '--port', '99999'],
            [str(self.config), 'state', 'extra'],
            [str(self.config), 'consume'],
            [str(self.config), 'consume', '--record', 'x', '--identity', 'ada'],
            [str(self.config), 'assert', '--identity', 'ada'],
            [str(self.config), 'keygen'],
            [str(self.config), '--surprise'],
        ]
        for args in bad:
            with self.subTest(args=args):
                result = subprocess.run([binary(), *args], stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=20,
                                        env=spawn_env('en'))
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, CATALOGS['en']['cli_arguments'] + '\n')


class CodeCeremony(TempCase):
    """The sign-in code ceremony: delivery, single use, expiry, uniformity."""

    def test_solution_hints_and_code_ceremony_end_to_end(self):
        root, config = self.fresh()
        with server(config) as request:
            status, body, headers = request('/')
            self.assertEqual(status, 200)
            # Solution-level hints only, in the block's canonical order —
            # never per-identity hints.
            self.assertEqual(json.loads(body),
                             {'name': 'Sample',
                              'methods': ['code', 'authenticator', 'recovery', 'passkey']})
            assert_block_headers(self, body, headers, 'application/json')

            status, body, headers = request('/code/request', 'POST', body={'identity': 'ada'})
            self.assertEqual((status, body), (200, SENT))
            assert_block_headers(self, body, headers, 'application/json')
            entries = outbox_entries(root)
            self.assertEqual(len(entries), 1)
            entry = entries[0]
            self.assertEqual(set(entry), {'identity', 'code', 'issued_at'})
            self.assertEqual(entry['identity'], 'ada')
            code = entry['code']
            self.assertRegex(code, r'\d{8}')
            self.assertRegex(entry['issued_at'], CANONICAL_TIME)
            # The plaintext code lives only in the outbox; the state store
            # keeps the digest alone.
            state_text = (root / 'signin-state.json').read_text(encoding='utf-8')
            self.assertIn(digest(code), state_text)
            self.assertNotIn(code, state_text)
            self.assertIn('code', [record['kind'] for record in state_records(root)])

            # A wrong code is denied and does not consume the live code.
            wrong = '00000000' if code != '00000000' else '00000001'
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': wrong})[:2],
                             (401, DENIED))
            status, body, headers = request('/code/redeem', 'POST',
                                            body={'identity': 'ada', 'code': code})
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(set(data), {'outcome', 'account', 'scope', 'workspace', 'role_hint'})
            self.assertEqual(data['outcome'], 'signed_in')
            self.assertEqual(data['account'], 'ada')
            self.assertIsNone(data['scope'])
            self.assertEqual(data['workspace'], 'Ada workspace')
            session = session_of(self, headers)
            assert_block_headers(self, body, headers, 'application/json')

            # The session opens exactly its own workspace.
            status, body, _ = request('/workspace', cookie=session)
            self.assertEqual((status, json.loads(body)),
                             (200, {'account': 'ada', 'scope': None,
                                    'workspace': 'Ada workspace'}))
            # The code is single use.
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': code})[:2], (401, DENIED))
            # A new issuance retires the previous live code.
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 200)
            first = outbox_entries(root)[-1]['code']
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 200)
            second = outbox_entries(root)[-1]['code']
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': first})[:2], (401, DENIED))
            status, _, headers = request('/code/redeem', 'POST',
                                         body={'identity': 'ada', 'code': second})
            self.assertEqual(status, 200)
            session_of(self, headers)

    def test_expired_code_is_denied(self):
        root, config = self.fresh(code_ttl_seconds=1)
        with server(config) as request:
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 200)
            code = outbox_entries(root)[-1]['code']
            time.sleep(1.3)
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': code})[:2], (401, DENIED))

    def test_unknown_identity_and_unpermitted_method_are_indistinguishable(self):
        root, config = self.fresh()
        with server(config) as request:
            known = request('/code/request', 'POST', body={'identity': 'ada'})
            unknown = request('/code/request', 'POST', body={'identity': 'nobody'})
            self.assertEqual(known[0], 200)
            self.assertEqual(known[1], SENT)
            # Byte-identical answers (the Date header is a clock, not a tell).
            strip = lambda triple: (triple[0], triple[1],  # noqa: E731
                                    {k: v for k, v in triple[2].items() if k != 'date'})
            self.assertEqual(strip(known), strip(unknown))
            # Only the known identity got a delivery.
            self.assertEqual([entry['identity'] for entry in outbox_entries(root)], ['ada'])
            self.assertEqual([record['identity'] for record in state_records(root)
                              if record['kind'] == 'code'], ['ada'])

        # An unpermitted method behaves exactly like an unknown identity.
        root, config = self.fresh(methods=['authenticator'])
        with server(config) as request:
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[:2],
                             (200, SENT))
            self.assertIsNone(outbox_entries(root))
            self.assertNotIn('code', [record['kind'] for record in state_records(root)])
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': '12345678'})[:2],
                             (401, DENIED))
            # The hints list only what the solution permits.
            self.assertEqual(json.loads(request('/')[1]),
                             {'name': 'Sample', 'methods': ['authenticator']})


class StrongFactors(TempCase):
    """Authenticator TOTP, synthetic passkeys and single-use recovery codes."""

    def test_authenticator_totp_signin_and_uniform_denials(self):
        root, config = self.fresh()
        with server(config) as request:
            self.assertEqual(request('/authenticator/signin', 'POST',
                                     body={'identity': 'ada',
                                           'code': wrong_totp()})[:2], (401, DENIED))
            self.assertEqual(request('/authenticator/signin', 'POST',
                                     body={'identity': 'nobody',
                                           'code': totp()})[:2], (401, DENIED))
            # An identity without an enrolled authenticator is denied too.
            self.assertEqual(request('/authenticator/signin', 'POST',
                                     body={'identity': 'bob', 'code': totp()})[:2],
                             (401, DENIED))
            data, headers = totp_signin(self, request, 'ada')
            self.assertEqual(data['outcome'], 'signed_in')
            self.assertEqual(data['account'], 'ada')
            session_of(self, headers)

    def test_passkey_keygen_assert_ceremony(self):
        root, config = self.fresh()
        keystore = root / 'keystore.json'
        result = cli(config, 'keygen', '--identity', 'grace',
                     '--keystore', str(keystore), '--seed-hex', SEED_HEX)
        self.assertEqual(result.returncode, 0, result.stderr)
        prefix = CATALOGS['en']['keygen_result'].split('{verifying_key}')[0]
        self.assertTrue(result.stdout.startswith(prefix), result.stdout)
        verifying_key = result.stdout.strip()[len(prefix):]
        self.assertRegex(verifying_key, HEX64)
        self.assertEqual(json.loads(keystore.read_text(encoding='utf-8')),
                         {'grace': {'seed': SEED_HEX}})
        # The identity already has client key material.
        duplicate = cli(config, 'keygen', '--identity', 'grace', '--keystore', str(keystore))
        self.assertEqual(duplicate.returncode, 1)
        self.assertEqual(duplicate.stdout, CATALOGS['en']['keygen_exists'] + '\n')
        # The default keystore lives next to the configuration.
        self.assertEqual(cli(config, 'keygen', '--identity', 'hal').returncode, 0)
        self.assertTrue((root / 'passkeys-client.json').is_file())
        # Assertion refusals: unknown keystore identity and bad shapes.
        missing = cli(config, 'assert', '--identity', 'nobody', '--challenge', 'ab' * 16,
                      '--keystore', str(keystore))
        self.assertEqual(missing.returncode, 1)
        self.assertEqual(missing.stdout, CATALOGS['en']['assert_identity_missing'] + '\n')
        for bad_args in (('--identity', 'grace', '--challenge', 'AB' * 16),
                         ('--identity', 'grace', '--challenge', 'ab'),
                         ('--identity', 'Grace', '--challenge', 'ab' * 16)):
            refused = cli(config, 'assert', *bad_args, '--keystore', str(keystore))
            self.assertEqual(refused.returncode, 2, bad_args)
            self.assertEqual(refused.stdout, CATALOGS['en']['invalid_challenge'] + '\n')

        # Enroll the generated verifying key and run the HTTP ceremony.
        data = solution()
        data['identities']['grace'] = {'workspace': 'Grace workspace', 'role': 'member',
                                       'passkey': verifying_key}
        config.write_text(json.dumps(data), encoding='utf-8')
        with server(config) as request:
            # Challenges are uniform — unknown identities receive one too.
            status, body, _ = request('/passkey/challenge', 'POST', body={'identity': 'nobody'})
            self.assertEqual(status, 200)
            self.assertRegex(json.loads(body)['challenge'], HEX32)
            status, body, _ = request('/passkey/challenge', 'POST', body={'identity': 'grace'})
            self.assertEqual(status, 200)
            challenge = json.loads(body)['challenge']
            signed = cli(config, 'assert', '--identity', 'grace', '--challenge', challenge,
                         '--keystore', str(keystore))
            self.assertEqual(signed.returncode, 0, signed.stderr)
            assertion = signed.stdout.strip()
            self.assertRegex(assertion, HEX128)
            status, body, headers = request(
                '/passkey/assert', 'POST',
                body={'identity': 'grace', 'challenge': challenge, 'assertion': assertion})
            self.assertEqual(status, 200)
            granted = json.loads(body)
            self.assertEqual(granted['outcome'], 'signed_in')
            self.assertEqual(granted['account'], 'grace')
            self.assertEqual(granted['workspace'], 'Grace workspace')
            session_of(self, headers)
            # The challenge is single use: the same assertion replayed is denied.
            self.assertEqual(request(
                '/passkey/assert', 'POST',
                body={'identity': 'grace', 'challenge': challenge,
                      'assertion': assertion})[:2], (401, DENIED))
            # A fresh challenge refuses a tampered assertion…
            challenge = json.loads(
                request('/passkey/challenge', 'POST', body={'identity': 'grace'})[1])['challenge']
            tampered = ('0' if assertion[0] != '0' else '1') + assertion[1:]
            self.assertEqual(request(
                '/passkey/assert', 'POST',
                body={'identity': 'grace', 'challenge': challenge,
                      'assertion': tampered})[:2], (401, DENIED))
            # …and it refuses the old assertion for the new challenge.
            challenge = json.loads(
                request('/passkey/challenge', 'POST', body={'identity': 'grace'})[1])['challenge']
            self.assertEqual(request(
                '/passkey/assert', 'POST',
                body={'identity': 'grace', 'challenge': challenge,
                      'assertion': assertion})[:2], (401, DENIED))

    def test_recovery_codes_are_single_use_break_glass(self):
        root, config = self.fresh()
        with server(config) as request:
            # Break-glass: recovery skips the enrolled second factor and
            # opens the session directly.
            status, body, headers = request('/recovery/signin', 'POST',
                                            body={'identity': 'rex',
                                                  'code': RECOVERY_CODES[0]})
            self.assertEqual(status, 200)
            granted = json.loads(body)
            self.assertEqual(granted['outcome'], 'signed_in')
            self.assertEqual(granted['account'], 'rex')
            session_of(self, headers)
            # Single use: the very same code is denied forever after.
            self.assertEqual(request('/recovery/signin', 'POST',
                                     body={'identity': 'rex',
                                           'code': RECOVERY_CODES[0]})[:2], (401, DENIED))
            status, _, headers = request('/recovery/signin', 'POST',
                                         body={'identity': 'rex', 'code': RECOVERY_CODES[1]})
            self.assertEqual(status, 200)
            session_of(self, headers)
            self.assertEqual(request('/recovery/signin', 'POST',
                                     body={'identity': 'rex',
                                           'code': RECOVERY_CODES[1]})[:2], (401, DENIED))
            # A wrong plaintext code is denied like anything else.
            self.assertEqual(request('/recovery/signin', 'POST',
                                     body={'identity': 'rex',
                                           'code': 'not-a-recovery-code'})[:2], (401, DENIED))
            # The consumption is recorded permanently — as a digest only.
            consumed = [record for record in state_records(root)
                        if record['kind'] == 'consumed_recovery']
            self.assertEqual(sorted(record['digest'] for record in consumed),
                             sorted(digest(code) for code in RECOVERY_CODES))
            listing = cli(config, 'state')
            self.assertEqual(listing.returncode, 0, listing.stderr)
            self.assertIn('consumed_recovery', listing.stdout)
            for code in RECOVERY_CODES:
                self.assertNotIn(digest(code), listing.stdout)


class SecondFactor(TempCase):
    """A successful primary step pauses on a single-use challenge."""

    def test_authenticator_second_factor_completes_the_ceremony(self):
        root, config = self.fresh()
        with server(config) as request:
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'vera'})[0], 200)
            code = outbox_entries(root)[-1]['code']
            status, body, headers = request('/code/redeem', 'POST',
                                            body={'identity': 'vera', 'code': code})
            self.assertEqual(status, 200)
            self.assertEqual(set(json.loads(body)), {'outcome', 'challenge'})
            self.assertEqual(json.loads(body)['outcome'], 'second_factor_required')
            challenge = json.loads(body)['challenge']
            self.assertRegex(challenge, HEX32)
            # No session before the second factor.
            self.assertNotIn('set-cookie', headers)
            self.assertEqual(request('/second-factor', 'POST',
                                     body={'identity': 'vera', 'challenge': challenge,
                                           'code': wrong_totp()})[:2], (401, DENIED))
            # The challenge survives a failed completion.
            status, body, headers = request('/second-factor', 'POST',
                                            body={'identity': 'vera', 'challenge': challenge,
                                                  'code': totp()})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['outcome'], 'signed_in')
            session_of(self, headers)
            # The challenge is consumed by the successful completion.
            self.assertEqual(request('/second-factor', 'POST',
                                     body={'identity': 'vera', 'challenge': challenge,
                                           'code': totp()})[:2], (401, DENIED))
            # The TOTP primary step pauses on the same gate.
            status, body, _ = request('/authenticator/signin', 'POST',
                                      body={'identity': 'vera', 'code': totp()})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['outcome'], 'second_factor_required')

    def test_recovery_second_factor_consumes_a_code(self):
        root, config = self.fresh(
            identities={'rita': {'workspace': 'Rita workspace', 'role': 'planner',
                                 'recovery_codes': [digest(code) for code in RECOVERY_CODES],
                                 'second_factor': 'recovery'}},
            scopes={})
        with server(config) as request:
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'rita'})[0], 200)
            code = outbox_entries(root)[-1]['code']
            status, body, headers = request('/code/redeem', 'POST',
                                            body={'identity': 'rita', 'code': code})
            self.assertEqual(status, 200)
            challenge = json.loads(body)['challenge']
            self.assertNotIn('set-cookie', headers)
            self.assertEqual(request('/second-factor', 'POST',
                                     body={'identity': 'rita', 'challenge': challenge,
                                           'code': 'not-a-recovery-code'})[:2], (401, DENIED))
            status, body, headers = request('/second-factor', 'POST',
                                            body={'identity': 'rita', 'challenge': challenge,
                                                  'code': RECOVERY_CODES[0]})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)['outcome'], 'signed_in')
            session_of(self, headers)
            # The completion consumed the recovery code permanently.
            self.assertEqual(request('/recovery/signin', 'POST',
                                     body={'identity': 'rita',
                                           'code': RECOVERY_CODES[0]})[:2], (401, DENIED))
            # The second enrolled code still works as a break-glass primary.
            status, _, _ = request('/recovery/signin', 'POST',
                                   body={'identity': 'rita', 'code': RECOVERY_CODES[1]})
            self.assertEqual(status, 200)


class RateLimit(TempCase):
    """One shared fixed-window limit guards every credential-bearing step."""

    def test_limit_is_shared_across_endpoints_and_resets_with_the_window(self):
        _, config = self.fresh(rate_limit={'window_seconds': 60, 'max_attempts': 2})
        with server(config) as request:
            # Two failures exhaust both the per-identity and global buckets.
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': '00000000'})[:2],
                             (401, DENIED))
            self.assertEqual(request('/authenticator/signin', 'POST',
                                     body={'identity': 'ada',
                                           'code': wrong_totp()})[:2], (401, DENIED))
            # The code path limited the authenticator path and vice versa.
            status, body, headers = request('/code/request', 'POST', body={'identity': 'ada'})
            self.assertEqual(status, 429)
            data = json.loads(body)
            self.assertEqual(set(data), {'outcome', 'retry_after'})
            self.assertEqual(data['outcome'], 'rate_limited')
            self.assertGreaterEqual(data['retry_after'], 1)
            self.assertLessEqual(data['retry_after'], 60)
            self.assertEqual(headers['retry-after'], str(data['retry_after']))
            assert_block_headers(self, body, headers, 'application/json')
            # A *correct* TOTP is refused too while the window is exhausted.
            status, body, _ = request('/authenticator/signin', 'POST',
                                      body={'identity': 'ada', 'code': totp()})
            self.assertEqual(status, 429)
            self.assertEqual(json.loads(body)['outcome'], 'rate_limited')

        _, config = self.fresh(rate_limit={'window_seconds': 1, 'max_attempts': 1})
        with server(config) as request:
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': '00000000'})[0], 401)
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': '00000000'})[0], 429)
            # The global bucket limits a different identity as well.
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'vera'})[0], 429)
            time.sleep(1.3)
            # Window expiry re-allows.
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': '00000000'})[0], 401)


class DeliveryOutage(TempCase):
    """An unavailable delivery adapter is an honest, uniform 503."""

    def test_missing_or_corrupt_outbox_refuses_everyone_and_recovers(self):
        root, config = self.fresh()
        with server(config) as request:
            delivery = root / 'delivery'
            shutil.rmtree(delivery)
            # Availability is checked before identity resolution: known and
            # unknown identities receive the identical outage, in both languages.
            for lang, messages in CATALOGS.items():
                known = request(f'/code/request?lang={lang}', 'POST', body={'identity': 'ada'})
                unknown = request(f'/code/request?lang={lang}', 'POST',
                                  body={'identity': 'nobody'})
                self.assertEqual(known[:2], (503, messages['http_unavailable']))
                self.assertEqual(unknown[:2], known[:2])
            # Nothing was stored during the outage.
            self.assertIsNone(state_records(root))
            # A corrupt or non-array outbox is the same outage…
            delivery.mkdir()
            outbox = delivery / 'outbox.json'
            for contents in ('{', '{}', 'null'):
                outbox.write_text(contents, encoding='utf-8')
                self.assertEqual(request('/code/request', 'POST',
                                         body={'identity': 'ada'})[0], 503, contents)
            # …and so is a symlinked outbox.
            outbox.unlink()
            outbox.symlink_to(root / 'signin.json')
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 503)
            # Restoring the adapter delivers again.
            outbox.unlink()
            status, body, _ = request('/code/request', 'POST', body={'identity': 'ada'})
            self.assertEqual((status, body), (200, SENT))
            entries = outbox_entries(root)
            self.assertEqual(len(entries), 1)
            code = entries[0]['code']
            self.assertRegex(code, r'\d{8}')
            self.assertEqual(request('/code/redeem', 'POST',
                                     body={'identity': 'ada', 'code': code})[0], 200)


class ScopedHandoff(TempCase):
    """Scoped sign-ins, membership-checked handoffs and solution isolation."""

    def test_scoped_authenticator_and_recovery_open_the_scope_workspace(self):
        _, config = self.fresh()
        with server(config) as request:
            status, body, headers = request(
                '/scoped/authenticator', 'POST',
                body={'scope': 'team', 'identity': 'ada', 'code': totp(SCOPE_TOTP_SECRET)})
            self.assertEqual(status, 200)
            granted = json.loads(body)
            self.assertEqual(granted['outcome'], 'signed_in')
            self.assertEqual(granted['account'], 'ada')
            self.assertEqual(granted['scope'], 'team')
            self.assertEqual(granted['workspace'], 'Team workspace')
            session = session_of(self, headers)
            status, body, _ = request('/workspace', cookie=session)
            self.assertEqual(json.loads(body), {'account': 'ada', 'scope': 'team',
                                                'workspace': 'Team workspace'})
            # Uniform denials: non-member, member-but-not-holder, unknown
            # scope, wrong code.
            for payload in ({'scope': 'vault', 'identity': 'ada',
                             'code': totp(SCOPE_TOTP_SECRET)},
                            {'scope': 'team', 'identity': 'vera',
                             'code': totp(SCOPE_TOTP_SECRET)},
                            {'scope': 'nope', 'identity': 'ada',
                             'code': totp(SCOPE_TOTP_SECRET)},
                            {'scope': 'team', 'identity': 'ada', 'code': wrong_totp(SCOPE_TOTP_SECRET)}):
                self.assertEqual(request('/scoped/authenticator', 'POST', body=payload)[:2],
                                 (401, DENIED), payload)
            # Scoped recovery: single use inside the scope.
            status, body, headers = request('/scoped/recovery', 'POST',
                                            body={'scope': 'vault', 'identity': 'rex',
                                                  'code': VAULT_CODE})
            self.assertEqual(status, 200)
            granted = json.loads(body)
            self.assertEqual(granted['scope'], 'vault')
            self.assertEqual(granted['workspace'], 'Vault workspace')
            session_of(self, headers)
            self.assertEqual(request('/scoped/recovery', 'POST',
                                     body={'scope': 'vault', 'identity': 'rex',
                                           'code': VAULT_CODE})[:2], (401, DENIED))
            # A non-member is denied the scoped recovery too.
            self.assertEqual(request('/scoped/recovery', 'POST',
                                     body={'scope': 'vault', 'identity': 'ada',
                                           'code': VAULT_CODE})[:2], (401, DENIED))

    def test_handoff_is_member_checked_and_single_use(self):
        root, config = self.fresh()
        with server(config) as request:
            _, headers = code_signin(self, request, root, 'ada')
            account_session = session_of(self, headers)
            # No session, no handoff.
            self.assertEqual(request('/handoff/issue', 'POST', body={'scope': 'team'})[:2],
                             (401, DENIED))
            # Membership is checked; an unknown scope answers identically.
            for scope in ('vault', 'nope'):
                status, body, _ = request('/handoff/issue', 'POST', body={'scope': scope},
                                          cookie=account_session)
                self.assertEqual((status, body), (403, '{"outcome":"not_a_member"}'))
            status, body, _ = request('/handoff/issue', 'POST', body={'scope': 'team'},
                                      cookie=account_session)
            self.assertEqual(status, 200)
            data = json.loads(body)
            self.assertEqual(set(data), {'outcome', 'handoff'})
            self.assertEqual(data['outcome'], 'issued')
            handoff = data['handoff']
            # Redemption opens the scoped session once.
            status, body, headers = request('/handoff/redeem', 'POST', body={'handoff': handoff})
            self.assertEqual(status, 200)
            granted = json.loads(body)
            self.assertEqual(granted['outcome'], 'signed_in')
            self.assertEqual(granted['scope'], 'team')
            self.assertEqual(granted['workspace'], 'Team workspace')
            scoped_session = session_of(self, headers)
            self.assertEqual(request('/handoff/redeem', 'POST',
                                     body={'handoff': handoff})[:2], (401, DENIED))
            # A tampered token is denied.
            payload, _, signature = handoff.partition('.')
            flipped = ('A' if signature[0] != 'A' else 'B') + signature[1:]
            self.assertEqual(request('/handoff/redeem', 'POST',
                                     body={'handoff': f'{payload}.{flipped}'})[:2], (401, DENIED))
            # A scoped session cannot issue further handoffs.
            self.assertEqual(request('/handoff/issue', 'POST', body={'scope': 'team'},
                                     cookie=scoped_session)[:2], (401, DENIED))

    def test_expired_handoff_is_denied(self):
        root, config = self.fresh(handoff_ttl_seconds=1)
        with server(config) as request:
            _, headers = code_signin(self, request, root, 'ada')
            account_session = session_of(self, headers)
            handoff = json.loads(request('/handoff/issue', 'POST', body={'scope': 'team'},
                                         cookie=account_session)[1])['handoff']
            time.sleep(1.3)
            self.assertEqual(request('/handoff/redeem', 'POST',
                                     body={'handoff': handoff})[:2], (401, DENIED))

    def test_expired_and_forged_sessions_never_open_a_workspace(self):
        root, config = self.fresh(session_ttl_seconds=1)
        with server(config) as request:
            _, headers = code_signin(self, request, root, 'ada')
            session = session_of(self, headers)
            self.assertEqual(request('/workspace', cookie=session)[0], 200)
            self.assertEqual(request('/workspace', cookie='0' * 32)[:2], (401, DENIED))
            self.assertEqual(request('/workspace')[:2], (401, DENIED))
            time.sleep(1.3)
            self.assertEqual(request('/workspace', cookie=session)[:2], (401, DENIED))

    def test_a_foreign_solution_rejects_tokens_cookies_and_hints(self):
        root_a, config_a = self.fresh()
        root_b, config_b = self.fresh(name='Library')
        with server(config_a) as a, server(config_b) as b:
            data, headers = code_signin(self, a, root_a, 'ada')
            session = session_of(self, headers)
            handoff = json.loads(a('/handoff/issue', 'POST', body={'scope': 'team'},
                                   cookie=session)[1])['handoff']
            hint = data['role_hint']
            self.assertEqual(b('/workspace', cookie=session)[:2], (401, DENIED))
            self.assertEqual(b('/handoff/redeem', 'POST', body={'handoff': handoff})[:2],
                             (401, DENIED))
            self.assertEqual(b('/role-hint/redeem', 'POST', body={'hint': hint})[:2],
                             (401, DENIED))


class RoleHints(TempCase):
    """Signed, time-limited role hints drive navigation."""

    def test_hint_redeems_to_role_and_navigation(self):
        root, config = self.fresh()
        with server(config) as request:
            data, _ = code_signin(self, request, root, 'ada')
            status, body, headers = request('/role-hint/redeem', 'POST',
                                            body={'hint': data['role_hint']})
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body),
                             {'identity': 'ada', 'role': 'owner',
                              'navigation': ['Ada workspace', 'team: Team workspace']})
            assert_block_headers(self, body, headers, 'application/json')
            # A tampered hint is denied.
            payload, _, signature = data['role_hint'].partition('.')
            flipped = ('A' if signature[0] != 'A' else 'B') + signature[1:]
            self.assertEqual(request('/role-hint/redeem', 'POST',
                                     body={'hint': f'{payload}.{flipped}'})[:2], (401, DENIED))
            self.assertEqual(request('/role-hint/redeem', 'POST',
                                     body={'hint': 'not-a-hint'})[:2], (401, DENIED))
            self.assertEqual(request('/role-hint/redeem', 'POST', body={})[0], 400)

    def test_expired_hint_is_denied(self):
        _, config = self.fresh(role_hint_ttl_seconds=1)
        with server(config) as request:
            data, _ = totp_signin(self, request, 'ada')
            time.sleep(1.3)
            self.assertEqual(request('/role-hint/redeem', 'POST',
                                     body={'hint': data['role_hint']})[:2], (401, DENIED))


class SurfaceDiscipline(TempCase):
    """Cross-site defense, retired links, request discipline and fail-closed state."""

    def test_cross_site_posts_are_refused_before_any_ceremony_logic(self):
        _, config = self.fresh()
        with server(config) as request:
            evil = {'Origin': 'http://evil.example'}
            for lang, messages in CATALOGS.items():
                status, body, headers = request(f'/code/request?lang={lang}', 'POST',
                                                body={'identity': 'ada'}, headers=evil)
                self.assertEqual((status, body), (403, messages['http_cross_site']))
                assert_block_headers(self, body, headers, 'text/plain')
            # The defense precedes body parsing: a malformed body still 403s.
            self.assertEqual(request('/code/request', 'POST', raw='{', headers=evil)[0], 403)
            # A matching Origin passes…
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'},
                                     headers={'Origin': request.origin})[:2], (200, SENT))
            # …and GET routes are not affected by a foreign Origin.
            self.assertEqual(request('/', headers=evil)[0], 200)

    def test_retired_links_answer_one_uniform_410_without_a_session(self):
        _, config = self.fresh()
        with server(config) as request:
            bodies = set()
            for path in ('/link/old-link', '/link/never-issued', '/link'):
                for lang, messages in CATALOGS.items():
                    status, body, headers = request(f'{path}?lang={lang}')
                    self.assertEqual((status, body), (410, messages['http_retired']))
                    self.assertNotIn('set-cookie', headers)
                    assert_block_headers(self, body, headers, 'text/plain')
                    bodies.add((lang, body))
            # Retired-listed and unknown ids are indistinguishable per language.
            self.assertEqual(len(bodies), 2)
            status, body, headers = request('/link/old-link', 'POST', body={})
            self.assertEqual((status, body), (405, CATALOGS['en']['http_method']))
            self.assertEqual(headers['allow'], 'GET')

    def test_malformed_requests_routes_and_methods(self):
        _, config = self.fresh()
        with server(config) as request:
            malformed = [
                ('/code/request', 'POST', {'raw': '{'}),
                ('/code/request', 'POST', {'raw': '{"identity":"ada","identity":"ada"}'}),
                ('/code/request', 'POST', {'raw': '[]'}),
                ('/code/request', 'POST', {'raw': b'\xff\xfe'}),
                ('/code/request', 'POST', {'raw': 'x' * (64 * 1024 + 1)}),
                ('/code/request', 'POST', {'body': {}}),
                ('/code/request', 'POST', {'body': {'identity': ''}}),
                ('/code/request', 'POST', {'body': {'identity': 'Ada'}}),
                ('/code/request', 'POST', {'body': {'identity': 'a_b'}}),
                ('/code/request', 'POST', {'body': {'identity': '-ada'}}),
                ('/code/request', 'POST', {'body': {'identity': 'a' * 65}}),
                ('/code/redeem', 'POST', {'body': {'identity': 'ada'}}),
                ('/code/redeem', 'POST', {'body': {'identity': 'ada', 'code': ''}}),
                ('/handoff/redeem', 'POST', {'body': {}}),
                ('/role-hint/redeem', 'POST', {'body': {'hint': 'h' * 513}}),
                ('/?lang=de', 'GET', {}),
                ('/code/request?lang=de', 'POST', {'body': {'identity': 'ada'}}),
            ]
            for path, method, kwargs in malformed:
                with self.subTest(path=path, **kwargs):
                    status, body, headers = request(path, method, **kwargs)
                    self.assertEqual((status, body), (400, CATALOGS['en']['http_bad_request']))
                    assert_block_headers(self, body, headers, 'text/plain')
            status, body, headers = request('/nope')
            self.assertEqual((status, body), (404, CATALOGS['en']['http_not_found']))
            self.assertEqual(request('/nope', 'POST', body={})[:2],
                             (404, CATALOGS['en']['http_not_found']))
            method_cases = [
                ('/code/request', 'GET', 'POST'),
                ('/handoff/issue', 'GET', 'POST'),
                ('/', 'POST', 'GET'),
                ('/workspace', 'POST', 'GET'),
                ('/', 'PUT', 'GET'),
                ('/code/request', 'PUT', 'POST'),
            ]
            for path, method, allow in method_cases:
                with self.subTest(path=path, method=method):
                    status, body, headers = request(path, method,
                                                    raw='{}' if method != 'GET' else None)
                    self.assertEqual((status, body), (405, CATALOGS['en']['http_method']))
                    self.assertEqual(headers['allow'], allow)

    def test_corrupt_state_store_fails_closed(self):
        root, config = self.fresh()
        with server(config) as request:
            state_path = root / 'signin-state.json'
            state_path.write_text('{', encoding='utf-8')
            for lang, messages in CATALOGS.items():
                status, body, headers = request(f'/code/redeem?lang={lang}', 'POST',
                                                body={'identity': 'ada', 'code': '12345678'})
                self.assertEqual((status, body), (503, messages['http_state']))
                assert_block_headers(self, body, headers, 'text/plain')
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 503)
            self.assertEqual(request('/workspace', cookie='0' * 32)[0], 503)
            # Never a silent reset: the corrupt file stays exactly as written.
            self.assertEqual(state_path.read_text(encoding='utf-8'), '{')
            # The CLI state reader reports the same failure honestly.
            result = cli(config, 'state')
            self.assertEqual(result.returncode, 1)
            self.assertEqual(result.stdout, CATALOGS['en']['http_state'] + '\n')


class Maintenance(TempCase):
    """Purge, state and consume behind the terminal fresh-auth ceremony."""

    def seed(self, config, root):
        """One redeemed code (a live session) plus one live code; both rate
        buckets recorded. Returns the account session id."""
        with server(config) as request:
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 200)
            code = outbox_entries(root)[0]['code']
            status, _, headers = request('/code/redeem', 'POST',
                                         body={'identity': 'ada', 'code': code})
            self.assertEqual(status, 200)
            session = session_of(self, headers)
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[0], 200)
            return session

    def test_purge_needs_the_word_and_the_passphrase_and_counts_honestly(self):
        root, config = self.fresh(code_ttl_seconds=1,
                                  rate_limit={'window_seconds': 1, 'max_attempts': 50})
        session = self.seed(config, root)
        time.sleep(1.3)  # the code and both rate windows expire; the session lives
        messages = CATALOGS['en']
        before = state_records(root)
        self.assertEqual(sorted(record['kind'] for record in before),
                         ['code', 'rate', 'rate', 'session'])

        # A wrong word ends the ceremony before any passphrase prompt.
        exit_code, transcript = tty_cli(config, maintenance_prompts('en', word='WRONG')[:1],
                                        'purge')
        self.assertEqual(exit_code, 1)
        self.assertIn(messages['not_confirmed'], transcript)
        self.assertEqual(state_records(root), before)

        exit_code, transcript = tty_cli(
            config, maintenance_prompts('en', passphrase=WRONG_PASSPHRASE), 'purge')
        self.assertEqual(exit_code, 1)
        self.assertIn(messages['auth_failed'], transcript)
        self.assertEqual(state_records(root), before)

        exit_code, transcript = tty_cli(config, maintenance_prompts('en'), 'purge')
        self.assertEqual(exit_code, 0, transcript)
        self.assertIn(messages['purge_result'].format(codes=1, rates=2), transcript)
        # Expired codes and rate records are gone; the live session survives.
        after = state_records(root)
        self.assertEqual([record['kind'] for record in after], ['session'])
        self.assertEqual(after[0]['id'], session)

    def test_purge_speaks_dutch(self):
        root, config = self.fresh(code_ttl_seconds=1,
                                  rate_limit={'window_seconds': 1, 'max_attempts': 50})
        self.seed(config, root)
        time.sleep(1.3)
        messages = CATALOGS['nl']
        exit_code, transcript = tty_cli(config, maintenance_prompts('nl', word='PURGE')[:1],
                                        'purge', lang='nl')
        self.assertEqual(exit_code, 1)
        self.assertIn(messages['not_confirmed'], transcript)
        exit_code, transcript = tty_cli(config, maintenance_prompts('nl'), 'purge', lang='nl')
        self.assertEqual(exit_code, 0, transcript)
        self.assertIn(messages['confirm_prompt'], transcript)
        self.assertIn(messages['purge_result'].format(codes=1, rates=2), transcript)

    def test_purge_without_a_terminal_is_refused(self):
        _, config = self.fresh()
        env = spawn_env('en')
        result = subprocess.run([binary(), str(config), 'purge'], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20, env=env,
                                start_new_session=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, CATALOGS['en']['terminal_required'] + '\n')
        self.assertEqual(result.stderr, '')

    def test_state_lists_metadata_only_and_consume_removes_one_record(self):
        root, config = self.fresh()
        # An untouched solution stores nothing.
        for lang, messages in CATALOGS.items():
            empty = cli(config, 'state', lang=lang)
            self.assertEqual(empty.returncode, 0, empty.stderr)
            self.assertEqual(empty.stdout, messages['state_empty'] + '\n')

        session = self.seed(config, root)
        result = cli(config, 'state')
        self.assertEqual(result.returncode, 0, result.stderr)
        records = json.loads(result.stdout)
        kinds = sorted(record['kind'] for record in records)
        self.assertEqual(kinds, ['code', 'rate', 'rate', 'session'])
        for record in records:
            self.assertLessEqual(set(record), STATE_KEYS)
            self.assertNotIn('digest', record)
            self.assertRegex(record['expires'], CANONICAL_TIME)
            if 'window_start' in record:
                self.assertRegex(record['window_start'], CANONICAL_TIME)
        session_record = [record for record in records if record['kind'] == 'session']
        self.assertEqual(session_record[0]['id'], session)
        self.assertEqual(session_record[0]['identity'], 'ada')
        # The plaintext code (visible only in the outbox) and its digest
        # never reach the operator listing, although the store keeps both.
        code = outbox_entries(root)[-1]['code']
        self.assertNotIn(code, result.stdout)
        self.assertNotIn(digest(code), result.stdout)
        self.assertIn(digest(code), (root / 'signin-state.json').read_text(encoding='utf-8'))

        exit_code, transcript = tty_cli(config, maintenance_prompts('en'),
                                        'consume', '--record', session)
        self.assertEqual(exit_code, 0, transcript)
        self.assertIn(CATALOGS['en']['consume_result'].format(id=session), transcript)
        self.assertNotIn('session',
                         [record['kind'] for record in json.loads(cli(config, 'state').stdout)])
        # A consumed or unknown id is an honest miss.
        exit_code, transcript = tty_cli(config, maintenance_prompts('en'),
                                        'consume', '--record', session)
        self.assertEqual(exit_code, 1)
        self.assertIn(CATALOGS['en']['consume_missing'], transcript)
        exit_code, transcript = tty_cli(config, maintenance_prompts('en'),
                                        'consume', '--record', 'deadbeef')
        self.assertEqual(exit_code, 1)
        self.assertIn(CATALOGS['en']['consume_missing'], transcript)


class HostedContract(TempCase):
    """The cluster-facing hosted mode keeps the ceremony contract intact."""

    def setUp(self):
        super().setUp()
        self.root, self.config = self.fresh()

    def test_health_needs_no_identity_and_state_trusts_only_injected_identity(self):
        with hosted(self.config) as request:
            token = {'x-mn-host-token': HOST_TOKEN}
            self.assertEqual(request('/healthz')[:2], (200, 'ok\n'))
            self.assertEqual(request('/readyz')[:2], (200, 'ready\n'))
            # Missing or wrong host token is refused, whatever the identity
            # header claims; a forged identity without the token too.
            for headers in ({}, {'x-remote-user': 'reader'},
                            {**token, 'x-mn-host-token': 'wrong-token'},
                            dict(token)):
                status, body, _ = request('/state', headers=headers)
                self.assertEqual((status, body), (401, CATALOGS['en']['sign_in']), headers)
            status, body, _ = request('/state?lang=nl', headers=dict(token))
            self.assertEqual((status, body), (401, CATALOGS['nl']['sign_in']))
            # A token-valid request for an unlisted identity is 403 — and a
            # ceremony identity is not a state reader.
            for user in ('outsider', 'ada'):
                status, body, _ = request('/state', headers={**token, 'x-remote-user': user})
                self.assertEqual((status, body), (403, CATALOGS['en']['http_forbidden']), user)

    def test_state_metadata_and_ceremonies_without_token(self):
        with hosted(self.config) as request:
            token = {'x-mn-host-token': HOST_TOKEN}
            # Ceremony routes authenticate through their own ceremonies —
            # no token, no injected identity.
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'})[:2],
                             (200, SENT))
            self.assertEqual(json.loads(request('/')[1]),
                             {'name': 'Sample',
                              'methods': ['code', 'authenticator', 'recovery', 'passkey']})
            # Injected identity headers are never trusted by ceremonies:
            # they change nothing about the answer.
            self.assertEqual(request('/code/request', 'POST', body={'identity': 'ada'},
                                     headers={**token, 'x-remote-user': 'reader'})[:2],
                             (200, SENT))
            status, body, headers = request('/state', headers={**token,
                                                               'x-remote-user': 'reader'})
            self.assertEqual(status, 200)
            records = json.loads(body)
            self.assertIn('code', [record['kind'] for record in records])
            for record in records:
                self.assertLessEqual(set(record), STATE_KEYS)
            assert_block_headers(self, body, headers, 'application/json')
            # The delivered plaintext code and the stored digest stay out.
            code = outbox_entries(self.root)[-1]['code']
            self.assertNotIn(code, body)
            self.assertNotIn(digest(code), body)
            # The operator name authorizes the same listing.
            status, _, _ = request('/state', headers={**token, 'x-remote-user': 'sanjay'})
            self.assertEqual(status, 200)

    def test_parity_cli_server_has_no_state_route(self):
        with server(self.config) as request:
            status, body, _ = request('/state')
            self.assertEqual((status, body), (404, CATALOGS['en']['http_not_found']))
            status, body, headers = request('/state', headers={'x-mn-host-token': HOST_TOKEN,
                                                               'x-remote-user': 'reader'})
            self.assertEqual((status, body), (404, CATALOGS['en']['http_not_found']))

    def test_missing_host_token_refuses_to_start(self):
        env = spawn_env('en')
        env.pop('MN_HOST_TOKEN', None)
        result = subprocess.run([binary(), 'serve', '--config', str(self.config),
                                 '--port', '0'], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20, env=env,
                                start_new_session=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, 'Hosted mode requires MN_HOST_TOKEN from the core.\n')

    def test_hosted_activation_gate_and_arguments(self):
        broken = self.base / 'broken'
        broken_config = write_solution(broken, name=' ')
        result = subprocess.run([binary(), 'serve', '--config', str(broken_config),
                                 '--port', '0'], stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, timeout=20,
                                env=spawn_env('en', MN_HOST_TOKEN=HOST_TOKEN),
                                start_new_session=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
        self.assertEqual(result.stderr, CATALOGS['en']['cli_config'] + '\n')
        for args in (['serve', '--config', str(self.config)],
                     ['serve', '--port', '0'],
                     ['serve', '--config', str(self.config), '--port', 'x']):
            with self.subTest(args=args):
                result = subprocess.run([binary(), *args], stdin=subprocess.DEVNULL,
                                        capture_output=True, text=True, timeout=20,
                                        env=spawn_env('en', MN_HOST_TOKEN=HOST_TOKEN),
                                        start_new_session=True)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stderr, CATALOGS['en']['cli_arguments'] + '\n')


class CatalogParity(unittest.TestCase):
    def test_block_catalogs_have_translations_and_matching_placeholders(self):
        english, dutch = CATALOGS['en'], CATALOGS['nl']
        self.assertEqual(english.keys(), dutch.keys())

        def fields(value):
            return [name for _, name, _, _ in Formatter().parse(value) if name is not None]

        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                self.assertEqual(fields(english[key]), fields(dutch[key]))


if __name__ == '__main__':
    unittest.main()
