"""Audit producers acceptance (#127): approved producers connect into one
read-only inspection view with scoped redaction and provenance.

The block is Rust-native (Phase 2): the acceptance surface is the addon
binary over PTY + loopback HTTP, the same black-box shape the harness
adapter uses for the audit block. The Python audit suite stays unmodified;
this module adds the producer-coverage witness the issue demands:
independent synthetic producers, scoped read access and redaction, source
and estimate provenance, pagination, grouped details, unavailable sources,
retention boundaries and the activation gate (named audit ownership plus an
approved producer contract reference), in English and Dutch.

Run: python3 -m unittest discover -s tests -p test_audit_producers.py
Requires: ( cd rust && cargo build -p addon-audit-producers )
"""

import errno
import json
import os
import pty
import re
import select
import signal
import subprocess
import tempfile
import time
import unittest
from base64 import b64encode
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from string import Formatter
from urllib.parse import urlsplit

from test_auditlog import Links

ROOT = Path(__file__).resolve().parents[1]
CATALOGS = {lang: json.loads((ROOT / 'locales' / f'audit-producers.{lang}.json').read_text(encoding='utf-8'))
            for lang in ('en', 'nl')}
PASSWORD = 'synth…only'
SECRET = 'synthetic-passphrase-do-not-display'


def binary():
    override = os.environ.get('MN_AUDIT_PRODUCERS_BIN')
    path = Path(override) if override else ROOT / 'rust' / 'target' / 'debug' / 'mn-audit-producers'
    if not path.is_file():
        raise RuntimeError(f'Rust binary not found at {path}; build it with '
                           f"'cargo build -p addon-audit-producers' in rust/")
    return str(path)


def _terminate(pid, master):
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done:
                break
        except ChildProcessError:
            break
        time.sleep(0.02)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
    try:
        os.close(master)
    except OSError:
        pass


@contextmanager
def running(config, user, lang='en'):
    """Spawn the addon launcher under a PTY and serve requests over HTTP."""
    messages = CATALOGS[lang]
    command = [binary(), str(config), '--user', user, '--port', '0']
    env = dict(os.environ, MN_ROOT=str(ROOT), AUDIT_PRODUCERS_LANG=lang)
    env.pop('MN_VALIDATE_ONLY', None)
    pid, master = pty.fork()
    if pid == 0:
        try:
            os.execve(command[0], command, env)
        finally:
            os._exit(127)
    transcript = bytearray()
    deadline = time.monotonic() + 15

    def read_until(pattern):
        while not re.search(pattern, bytes(transcript)):
            if time.monotonic() > deadline:
                raise RuntimeError(f'timeout waiting for {pattern!r}: {bytes(transcript)!r}')
            if not select.select([master], [], [], 0.5)[0]:
                continue
            try:
                chunk = os.read(master, 8192)
            except OSError as error:
                if error.errno == errno.EIO:
                    raise RuntimeError(f'addon exited early: {bytes(transcript)!r}') from None
                raise
            if not chunk:
                raise RuntimeError(f'addon closed output: {bytes(transcript)!r}')
            transcript.extend(chunk)

    try:
        read_until(re.escape(messages['cli_password'].encode()))
        os.write(master, (PASSWORD + '\n').encode())
        prefix = messages['cli_ready'].split('{url}')[0].encode()
        read_until(re.escape(prefix) + rb'http://127\.0\.0\.1:\d+')
        match = re.search(re.escape(prefix) + rb'(http://127\.0\.0\.1:\d+\S*)', bytes(transcript))
        port = urlsplit(match.group(1).decode()).port

        def request(path, method='GET', authenticated=True, extra=None):
            headers = dict(extra or {})
            if authenticated:
                token = b64encode(f'{user}:{PASSWORD}'.encode()).decode()
                headers['Authorization'] = 'Basic ' + token
            conn = HTTPConnection('127.0.0.1', port, timeout=5)
            try:
                conn.request(method, path, headers=headers)
                response = conn.getresponse()
                return response.status, response.read().decode(), dict(response.getheaders())
            finally:
                conn.close()

        yield request
    finally:
        _terminate(pid, master)


def producer(pid, source, **extra):
    return {'id': pid, 'source': source,
            'contract': f'producer-contract-{pid}-v1',
            'decision': f'synthetic-decision-{pid}', **extra}


def write_solution(root, producers, readers, name='Sample', audit_owner='Sanjay', **extra):
    config = root / 'producers.json'
    config.write_text(json.dumps({'version': 1, 'name': name, 'audit_owner': audit_owner,
                                  'producers': producers, 'readers': readers, **extra}),
                      encoding='utf-8')
    return config


def event(action='Inspect', outcome='failed', actor='Owner', when='2026-03-01T12:00:00Z', **extra):
    return {'time': when, 'actor': actor, 'action': action, 'outcome': outcome, **extra}


class ActivationGate(unittest.TestCase):
    """Named audit ownership and an approved producer contract gate activation."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'solution'
        self.root.mkdir()
        (self.root / 'orders.json').write_text(json.dumps([event()]), encoding='utf-8')
        self.sibling = self.root.parent / 'other.json'
        self.sibling.write_text('[]', encoding='utf-8')
        (self.root / 'outside.json').symlink_to(self.sibling)
        (self.root / 'loop.json').symlink_to('loop.json')

    def base(self, **overrides):
        data = {'version': 1, 'name': 'Sample', 'audit_owner': 'Sanjay',
                'producers': [producer('orders', 'orders.json')], 'readers': ['reader']}
        data.update(overrides)
        return data

    def run_cli(self, contents, lang='en', extra_env=None):
        config = self.root / 'producers.json'
        config.write_text(contents, encoding='utf-8')
        env = dict(os.environ, MN_ROOT=str(ROOT), AUDIT_PRODUCERS_LANG=lang)
        env.pop('MN_VALIDATE_ONLY', None)
        env.update(extra_env or {})
        result = subprocess.run([binary(), str(config), '--user', 'reader', '--port', '0'],
                                stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                timeout=15, env=env)
        return result, config

    def test_invalid_configurations_never_activate_in_either_language(self):
        valid = self.base()
        no_owner = self.base(audit_owner=None)
        del no_owner['audit_owner']
        broken_producer = producer('orders', 'orders.json')
        del broken_producer['contract']
        no_decision = producer('orders', 'orders.json')
        del no_decision['decision']
        cases = {
            'missing named audit owner': json.dumps(no_owner),
            'blank named audit owner': json.dumps(self.base(audit_owner=' ')),
            'missing producer contract': json.dumps(self.base(producers=[broken_producer])),
            'blank producer contract': json.dumps(
                self.base(producers=[producer('orders', 'orders.json', contract=' ')])),
            'missing activation decision': json.dumps(self.base(producers=[no_decision])),
            'blank activation decision': json.dumps(
                self.base(producers=[producer('orders', 'orders.json', decision=' ')])),
            'no producers': json.dumps(self.base(producers=[])),
            'unknown top-level field': json.dumps(self.base(extra=1)),
            'unknown producer field': json.dumps(
                self.base(producers=[producer('orders', 'orders.json', surprise=1)])),
            'duplicate producer id': json.dumps(
                self.base(producers=[producer('orders', 'orders.json'),
                                     producer('orders', 'orders.json')])),
            'invalid producer id': json.dumps(self.base(producers=[producer('Orders', 'orders.json')])),
            'bad version': json.dumps(self.base(version=2)),
            'boolean version': json.dumps(self.base(version=True)),
            'blank name': json.dumps(self.base(name=' ')),
            'blank reader': json.dumps(self.base(readers=['reader', ' '])),
            'absolute source path': json.dumps(
                self.base(producers=[producer('orders', str(self.sibling))])),
            'parent source path': json.dumps(
                self.base(producers=[producer('orders', '../other.json')])),
            'symlink escape': json.dumps(
                self.base(producers=[producer('orders', 'outside.json')])),
            'symlink loop': json.dumps(
                self.base(producers=[producer('orders', 'loop.json')])),
            'configuration as source': json.dumps(
                self.base(producers=[producer('orders', 'producers.json')])),
            'bad retention boundary': json.dumps(
                self.base(producers=[producer('orders', 'orders.json', retained_from='2026-01-01')])),
            'duplicate keys': json.dumps(valid)[:-1] + ', "readers": ["other"]}',
            'malformed JSON': '{',
        }
        for lang, messages in CATALOGS.items():
            expected = messages['cli_config'].format(version=1) + '\n'
            for case, contents in cases.items():
                with self.subTest(lang=lang, case=case):
                    result, config = self.run_cli(contents, lang=lang)
                    self.assertEqual(result.returncode, 2)
                    self.assertEqual(result.stdout, '')
                    # The configuration error precedes any credential prompt.
                    self.assertEqual(result.stderr, expected)
                    self.assertEqual(config.read_text(encoding='utf-8'), contents)
                    self.assertEqual(self.sibling.read_text(encoding='utf-8'), '[]')
                    self.assertEqual(sorted(entry.name for entry in self.root.iterdir()),
                                     ['loop.json', 'orders.json', 'outside.json', 'producers.json'])

    def test_valid_configuration_validates_without_a_terminal(self):
        for lang in CATALOGS:
            with self.subTest(lang=lang):
                result, _ = self.run_cli(json.dumps(self.base()), lang=lang,
                                         extra_env={'MN_VALIDATE_ONLY': '1'})
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, '')

    def test_cli_help_and_unknown_language(self):
        for lang, messages in CATALOGS.items():
            with self.subTest(lang=lang):
                env = dict(os.environ, MN_ROOT=str(ROOT), AUDIT_PRODUCERS_LANG=lang)
                result = subprocess.run([binary(), '--help'], capture_output=True, text=True,
                                        timeout=15, env=env)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout, messages['cli_help'])
        env = dict(os.environ, MN_ROOT=str(ROOT), AUDIT_PRODUCERS_LANG='de')
        result = subprocess.run([binary(), '--help'], capture_output=True, text=True,
                                timeout=15, env=env)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr,
                         CATALOGS['en']['cli_language'] + '\n' + CATALOGS['nl']['cli_language'] + '\n')


class ProducerConnection(unittest.TestCase):
    """Independent producers, scoped access, redaction and provenance."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.workshop = self.root / 'workshop'
        self.library = self.root / 'library'
        for folder in (self.workshop, self.library):
            folder.mkdir()
        # Workshop: an exact work-order producer carrying unrelated internal
        # fields, plus a sampled risk producer with a retention boundary.
        (self.workshop / 'orders.json').write_text(json.dumps([
            event(action='Close work order', outcome='failed', actor='<i>Planner</i>',
                  when='2026-03-02T12:00:00Z', internal=SECRET),
            event(action='Open work order', outcome='success', when='2026-03-01T09:00:00Z'),
        ]), encoding='utf-8')
        (self.workshop / 'risks.json').write_text(json.dumps({
            'sample_every': 4,
            'events': [
                event(action='risks.registered', outcome='success', actor='Recorder',
                      when='2025-12-01T00:00:00Z', scope='secret-scope',
                      data={'decision': SECRET}),
                event(action='risks.registered', outcome='success', actor='Recorder',
                      when='2026-03-01T12:00:00Z', scope='secret-scope'),
            ],
        }), encoding='utf-8')
        self.workshop_config = write_solution(
            self.workshop,
            [producer('work-orders', 'orders.json'),
             producer('risks', 'risks.json', retained_from='2026-01-01T00:00:00Z')],
            ['workshop-reader'], name='Workshop')
        # Library: two exact producers, no boundary.
        (self.library / 'register.json').write_text(json.dumps([
            event(action='Update title', outcome='failed', actor='Editor',
                  when='2026-02-02T11:20:00Z'),
            event(action='Add edition', outcome='success', actor='Editor',
                  when='2026-02-02T11:25:00Z'),
        ]), encoding='utf-8')
        (self.library / 'notes.json').write_text(json.dumps([]), encoding='utf-8')
        self.library_config = write_solution(
            self.library,
            [producer('catalog', 'register.json'), producer('notes', 'notes.json')],
            ['catalog-reader'], name='Library')

    def test_merged_view_projects_five_fields_and_redacts(self):
        with running(self.workshop_config, 'workshop-reader') as get:
            status, body, _ = get('/')
            self.assertEqual(status, 200)
            self.assertIn('<html lang="en">', body)
            self.assertIn('Audit producers · Workshop', body)
            self.assertIn('<th scope="col">Source</th>', body)
            self.assertIn('Close work order', body)
            self.assertIn('risks.registered', body)
            self.assertIn('work-orders', body)
            self.assertIn('&lt;i&gt;Planner&lt;/i&gt;', body)
            # Redaction: unrelated producer data never appears.
            self.assertNotIn(SECRET, body)
            self.assertNotIn('secret-scope', body)
            self.assertNotIn('"internal"', body)
            status, api, _ = get('/api/events')
            self.assertEqual(status, 200)
            rows = json.loads(api)
            # The pre-boundary risk event stays outside the connection.
            self.assertEqual([row['time'] for row in rows],
                             ['2026-03-02T12:00:00Z', '2026-03-01T12:00:00Z',
                              '2026-03-01T09:00:00Z'])
            self.assertEqual([row['source'] for row in rows],
                             ['work-orders', 'risks', 'work-orders'])
            for row in rows:
                self.assertEqual(set(row), {'time', 'actor', 'action', 'outcome', 'source'})
            self.assertNotIn(SECRET, api)
            self.assertNotIn('secret-scope', api)

    def test_scoped_read_access_and_its_denial_twins(self):
        with running(self.workshop_config, 'workshop-reader') as get:
            forged = {'X-Remote-User': 'workshop-reader', 'Remote-User': 'workshop-reader'}
            for path in ('/', '/api/events'):
                self.assertEqual(get(path, authenticated=False, extra=forged)[0], 401)
                status, body, _ = get(path, authenticated=False)
                self.assertEqual(status, 401)
                self.assertEqual(body, CATALOGS['en']['sign_in'])
                self.assertIn('Basic realm="Local audit producers"',
                              get(path, authenticated=False)[2]['www-authenticate'])
                self.assertEqual(get(path, method='POST')[0], 405)
                self.assertEqual(get(path, method='POST')[2]['allow'], 'GET')
        # A reader of one solution is refused on the other, and unlisted
        # identities are refused with 403 in both languages.
        with running(self.workshop_config, 'catalog-reader') as denied:
            self.assertEqual(denied('/')[0:2], (403, CATALOGS['en']['forbidden']))
            self.assertEqual(denied('/?lang=nl')[0:2], (403, CATALOGS['nl']['forbidden']))
            self.assertEqual(denied('/api/events')[0], 403)
        with running(self.library_config, 'workshop-reader') as denied:
            self.assertEqual(denied('/')[0], 403)
        empty = self.root / 'empty'
        empty.mkdir()
        (empty / 'orders.json').write_text('[]', encoding='utf-8')
        config = write_solution(empty, [producer('orders', 'orders.json')], [])
        with running(config, 'workshop-reader') as nobody:
            self.assertEqual(nobody('/')[0], 403)

    def test_source_and_estimate_provenance(self):
        with running(self.workshop_config, 'workshop-reader') as get:
            status, body, _ = get('/')
            self.assertEqual(status, 200)
            self.assertIn('Exact connected count: 3 (failed: 1; succeeded: 2).', body)
            # Estimate provenance stays per sampled source.
            self.assertIn('Estimated source count for risks: 4.', body)
            self.assertNotIn('Estimated source count for work-orders', body)
            # Retention boundary disclosure with count and boundary.
            self.assertIn('Retention boundary for risks: 1 recorded events before '
                          '2026-01-01T00:00:00Z', body)
            # Source chips scope the selection.
            targets = Links(body).targets
            status, scoped, _ = get(targets['work-orders'])
            self.assertEqual(status, 200)
            self.assertIn('Exact connected count: 2 (failed: 1; succeeded: 1).', scoped)
            self.assertNotIn('risks.registered', scoped)
            self.assertIn('All sources', scoped)
            scoped_links = Links(scoped).targets
            self.assertEqual(get(scoped_links['All sources'])[1], body)
            status, failed, _ = get(scoped_links['Show failed attempts'])
            self.assertEqual(status, 200)
            self.assertIn('Exact connected count: 1 (failed: 1; succeeded: 0).', failed)
            self.assertIn('source=work-orders', Links(failed).targets['Show all events'])
            # The API honors the same filters.
            status, api, _ = get('/api/events?source=risks')
            self.assertEqual([row['action'] for row in json.loads(api)], ['risks.registered'])
            self.assertEqual(get('/api/events?source=risks&outcome=failed')[1], '[]')
            self.assertEqual(get('/?source=nope')[0], 400)
            # Dutch keeps the source selection and translates the disclosure.
            status, dutch, _ = get('/?source=work-orders&lang=nl')
            self.assertEqual(status, 200)
            self.assertIn('<html lang="nl">', dutch)
            self.assertIn('Exact verbonden aantal: 2', dutch)
            self.assertIn('Alle bronnen', dutch)
            status, home_nl, _ = get('/?lang=nl')
            self.assertIn('Geschat aantal in de bron risks: 4.', home_nl)
            self.assertIn('Bewaargrens voor risks: 1 vastgelegde gebeurtenissen '
                          'vóór 2026-01-01T00:00:00Z', home_nl)

    def test_unavailable_sources_are_never_partial(self):
        risks = self.workshop / 'risks.json'
        original = risks.read_bytes()
        try:
            risks.unlink()
            with running(self.workshop_config, 'workshop-reader') as get:
                for lang, messages in CATALOGS.items():
                    with self.subTest(lang=lang):
                        self.assertEqual(get(f'/?lang={lang}')[0:2], (503, messages['unavailable']))
                        self.assertEqual(get('/api/events')[0], 503)
                risks.write_text('{', encoding='utf-8')
                self.assertEqual(get('/')[0], 503)
                risks.write_text(json.dumps({'events': [], 'sample_every': 1}), encoding='utf-8')
                self.assertEqual(get('/api/events')[0], 503)
        finally:
            risks.write_bytes(original)
        with running(self.workshop_config, 'workshop-reader') as get:
            self.assertEqual(get('/')[0], 200)


class ProducerInspection(unittest.TestCase):
    """Pagination, grouped details and stale-revision protection."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'orders.json').write_text(json.dumps(
            [event(action=f'Review <{i:02}>', actor=f'actor-{i:02}',
                   when=f'2026-03-01T{i:02}:00:00Z') for i in range(22)]
            + [event(action='Separate action', outcome='success', actor='actor-ok',
                     when='2026-03-01T23:00:00Z')]), encoding='utf-8')
        (self.root / 'audit.json').write_text(json.dumps(
            [event(action='Close work order', outcome='failed', actor='audit-actor',
                   when='2026-03-02T00:00:00Z')]), encoding='utf-8')
        self.config = write_solution(
            self.root,
            [producer('orders', 'orders.json'), producer('audit', 'audit.json')],
            ['reader'])
        # A second solution whose group keys must not cross over.
        self.other = self.root / 'other'
        self.other.mkdir()
        (self.other / 'orders.json').write_text(json.dumps([event()]), encoding='utf-8')
        self.other_config = write_solution(
            self.other, [producer('orders', 'orders.json')], ['reader'])

    def test_pagination_and_grouped_details(self):
        with running(self.config, 'reader') as get:
            status, first = get('/?outcome=failed')[0:2]
            self.assertEqual(status, 200)
            self.assertIn('Exact connected count: 23 (failed: 23; succeeded: 0).', first)
            actors = ['audit-actor'] + [f'actor-{i:02}' for i in range(22)][::-1]
            self.assertEqual(re.findall(r'<td>(actor-\d\d|audit-actor)</td>', first), actors[:20])
            targets = Links(first).targets
            status, second, _ = get(targets['Next page'])
            self.assertEqual(status, 200)
            self.assertEqual(re.findall(r'<td>(actor-\d\d|audit-actor)</td>', second), actors[20:])
            self.assertIn('Page 2 of 2', second)
            self.assertEqual(get(Links(second).targets['Previous page'])[0:2], (200, first))
            self.assertEqual(get('/?page=3&outcome=failed')[0:2],
                             (404, CATALOGS['en']['page_not_found']))
            for query in ('page=0', 'page=1&page=2', 'page=1000000000', 'group=bad',
                          'snapshot=', 'outcome=typo', 'source=nope'):
                self.assertEqual(get('/?' + query)[0], 400)
            # Grouped details: action groups inside the current filter.
            status, group, _ = get(Links(first).targets['Review <21>'])
            self.assertEqual(status, 200)
            self.assertIn('Review &lt;21&gt; · Failed attempts', group)
            self.assertIn('Exact connected count: 1 (failed: 1; succeeded: 0).', group)
            self.assertIn('Back to event list', group)
            self.assertEqual(get(Links(group).targets['Back to event list'])[0:2], (200, first))
            self.assertEqual(get('/?group=' + '0' * 64)[0:2],
                             (404, CATALOGS['en']['group_not_found']))
            # A group key from another solution is stale here (409), never
            # silently a different group.
            with running(self.other_config, 'reader') as other_get:
                other_home = other_get('/')[1]
                foreign = Links(other_home).targets['Inspect']
                # The pinned foreign revision conflicts (409); the bare
                # foreign group key does not exist here (404).
                self.assertEqual(get(foreign)[0:2], (409, CATALOGS['en']['snapshot_changed']))
                group_param = foreign.split('group=')[1].split('&')[0]
                self.assertEqual(get(f'/?group={group_param}')[0:2],
                                 (404, CATALOGS['en']['group_not_found']))
            # Changing a source invalidates pinned links (409).
            original = (self.root / 'orders.json').read_bytes()
            page_link = targets['Next page']
            try:
                (self.root / 'orders.json').write_text('[]', encoding='utf-8')
                self.assertEqual(get(page_link)[0:2], (409, CATALOGS['en']['snapshot_changed']))
            finally:
                (self.root / 'orders.json').write_bytes(original)
            self.assertEqual(get(page_link)[0], 200)

    def test_empty_and_language_states(self):
        empty = self.root / 'empty'
        empty.mkdir()
        (empty / 'a.json').write_text('[]', encoding='utf-8')
        (empty / 'b.json').write_text('[]', encoding='utf-8')
        config = write_solution(empty, [producer('alpha', 'a.json'), producer('beta', 'b.json')],
                                ['reader'])
        for lang, messages in CATALOGS.items():
            with self.subTest(lang=lang), running(config, 'reader', lang=lang) as get:
                suffix = '?lang=' + lang
                status, body, _ = get('/' + suffix)
                self.assertEqual(status, 200)
                self.assertIn(messages['no_events'], body)
                self.assertIn(messages['no_matches'], get('/' + suffix + '&source=alpha')[1])
                self.assertEqual(get('/missing' + suffix)[0:2], (404, messages['not_found']))
                self.assertEqual(get('/' + suffix, method='POST')[0:2],
                                 (405, messages['read_only']))
                self.assertEqual(get('/' + suffix + '&outcome=typo')[0:2],
                                 (400, messages['invalid_selection']))
                self.assertEqual(get('/api/events' + suffix)[1], '[]')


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


@contextmanager
def hosted(config, token='synthetic-host-token'):
    """Spawn the addon in hosted mode (`serve`), as the mn-cluster core does.

    Proves the out-of-process least-privilege boundary: loopback bind, the
    ready line, health routes with no identity, and data routes that trust
    only the gateway-injected identity behind the per-spawn host token.
    """
    env = dict(os.environ, MN_ROOT=str(ROOT), MN_HOST_TOKEN=token)
    env.pop('MN_VALIDATE_ONLY', None)
    proc = subprocess.Popen(
        [binary(), 'serve', '--config', str(config), '--port', '0'],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    try:
        line = proc.stdout.readline()
        match = re.match(r'Ready: http://127\.0\.0\.1:(\d+)/', line)
        if not match:
            raise RuntimeError(f'unexpected ready line: {line!r} / {proc.stderr.read()!r}')
        port = int(match.group(1))

        def request(path, token_header=token, user='workshop-reader', method='GET'):
            headers = {}
            if token_header is not None:
                headers['x-mn-host-token'] = token_header
            if user is not None:
                headers['x-remote-user'] = user
            conn = HTTPConnection('127.0.0.1', port, timeout=5)
            try:
                conn.request(method, path, headers=headers)
                response = conn.getresponse()
                return response.status, response.read().decode(), dict(response.getheaders())
            finally:
                conn.close()

        yield request
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        for stream in (proc.stdout, proc.stderr):
            if stream:
                stream.close()


class HostedContract(unittest.TestCase):
    """The cluster-facing hosted mode keeps the same scoped, redacted contract."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root / 'orders.json').write_text(json.dumps([
            event(action='Close work order', outcome='failed', actor='Planner',
                  when='2026-03-02T12:00:00Z', internal=SECRET),
        ]), encoding='utf-8')
        self.config = write_solution(
            self.root, [producer('work-orders', 'orders.json')], ['workshop-reader'])

    def test_health_needs_no_identity_and_data_trusts_only_injected_identity(self):
        with hosted(self.config) as request:
            # Health routes are operational: no token, no identity.
            self.assertEqual(request('/healthz', token_header=None, user=None)[0:2], (200, 'ok\n'))
            self.assertEqual(request('/readyz', token_header=None, user=None)[0:2], (200, 'ready\n'))
            # Data route with a valid token and an authorized injected identity.
            status, body, _ = request('/api/events')
            self.assertEqual(status, 200)
            rows = json.loads(body)
            self.assertEqual([row['source'] for row in rows], ['work-orders'])
            self.assertEqual(set(rows[0]), {'time', 'actor', 'action', 'outcome', 'source'})
            self.assertNotIn(SECRET, body)
            # Missing or wrong host token is refused, whatever the identity header says.
            self.assertEqual(request('/api/events', token_header=None)[0], 401)
            self.assertEqual(request('/api/events', token_header='wrong-token')[0], 401)
            # A valid token without an injected identity is refused.
            self.assertEqual(request('/api/events', user=None)[0], 401)
            # A token-valid request for an unlisted identity is 403 (scoped grant).
            self.assertEqual(request('/api/events', user='outsider')[0:2],
                             (403, CATALOGS['en']['forbidden']))
            # Read-only: a listed identity still cannot write.
            self.assertEqual(request('/api/events', method='POST')[0], 405)


if __name__ == '__main__':
    unittest.main()
