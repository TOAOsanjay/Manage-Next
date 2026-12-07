import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, contextmanager
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from re import findall
from string import Formatter
from wsgiref.simple_server import make_server, WSGIRequestHandler

from auditlog import create_app, local_login


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
ROOT = EXAMPLES.parent
CATALOGS = {lang: json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8')) for lang in ('en', 'nl')}


class Links(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.targets = {}
        self.link = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.link = (dict(attrs)['href'], [])

    def handle_data(self, data):
        if self.link:
            self.link[1].append(data)

    def handle_endtag(self, tag):
        if tag == 'a' and self.link:
            href, text = self.link
            self.targets[''.join(text)] = href
            self.link = None


class QuietHandler(WSGIRequestHandler):
    def log_message(self, *args):
        pass


@contextmanager
def running(config, user):
    app = local_login(create_app(config), user, 'synthetic-only')
    with make_server('127.0.0.1', 0, app, handler_class=QuietHandler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
        thread.start()
        try:
            def request(path, method='GET', authenticated=True, extra=None):
                headers = dict(extra or {})
                if authenticated:
                    token = base64.b64encode(f'{user}:synthetic-only'.encode()).decode()
                    headers['Authorization'] = 'Basic ' + token
                conn = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                try:
                    conn.request(method, path, headers=headers)
                    response = conn.getresponse()
                    return response.status, response.read().decode()
                finally:
                    conn.close()
            yield request
        finally:
            server.shutdown()
            thread.join()


class AuditOperation(unittest.TestCase):
    def test_select_failed_and_clear_in_independent_solutions(self):
        cases = [
            ('workshop', 'workshop-reader', 'Close work order', 'Open work order', 'Update title'),
            ('library', 'catalog-reader', 'Update title', 'Add edition', 'Close work order'),
        ]
        with ExitStack() as stack:
            servers = [stack.enter_context(running(EXAMPLES / folder / 'solution.json', reader))
                       for folder, reader, *_ in cases]
            for (folder, _, failed, success, foreign), get in zip(cases, servers):
                with self.subTest(folder=folder):
                    self.check_filter(get, failed, success, foreign)

    def check_filter(self, get, failed, success, foreign):
        status, before = get('/')
        self.assertEqual(status, 200)
        self.assertIn(success, before)
        self.assertNotIn(foreign, before)
        self.assertIn('<html lang="en">', before)
        self.assertIn('Show failed attempts', before)
        status, selected = get(Links(before).targets['Show failed attempts'])
        self.assertEqual(status, 200)
        self.assertIn(failed, selected)
        self.assertNotIn(success, selected)
        self.assertNotIn(foreign, selected)
        status, api = get('/api/events?outcome=failed')
        self.assertEqual(status, 200)
        self.assertEqual([(r['action'], r['outcome']) for r in json.loads(api)], [(failed, 'failed')])
        links = Links(selected).targets
        self.assertEqual(get(links['Show all events']), (200, before))
        status, dutch = get(links['Nederlands'])
        self.assertEqual(status, 200)
        self.assertIn('<html lang="nl">', dutch)
        self.assertIn(CATALOGS['nl']['failed_attempts'], dutch)
        self.assertIn(failed, dutch)
        self.assertNotIn(success, dutch)
        links = Links(dutch).targets
        self.assertEqual(get(links['English']), (200, selected))
        status, cleared = get(links['Toon alle gebeurtenissen'])
        self.assertEqual(status, 200)
        self.assertIn(CATALOGS['nl']['all_events'], cleared)
        self.assertIn(success, cleared)

    def test_missing_login_and_cross_solution_reader_are_denied(self):
        for folder, outsider, allowed in [('library', 'workshop-reader', 'catalog-reader'),
                                          ('workshop', 'catalog-reader', 'workshop-reader')]:
            with self.subTest(folder=folder), running(EXAMPLES / folder / 'solution.json', outsider) as get:
                forged = {'X-Remote-User': allowed, 'Remote-User': allowed}
                for path in ('/', '/api/events?outcome=failed'):
                    self.assertEqual(get(path, authenticated=False, extra=forged)[0], 401)
                    self.assertEqual(get(path, extra=forged), (403, CATALOGS['en']['forbidden']))

    def test_empty_selection_safe_projection_order_and_unavailable_source(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp, 'solution.json')
            data = Path(temp, 'snapshots', 'events.json')
            data.parent.mkdir()
            config.write_text(json.dumps({
                'version': 1, 'name': 'Sample', 'events': 'snapshots/events.json', 'readers': ['reader'],
            }))
            event = {'actor': '<i>Tester</i>', 'action': 'Inspect', 'outcome': 'success', 'internal': 'not-for-display'}
            data.write_text(json.dumps([dict(event, time=f'2026-03-0{d}T12:00:00Z') for d in (1, 3)]))
            with running(config, 'reader') as get:
                status, body = get('/?outcome=failed')
                self.assertEqual(status, 200)
                self.assertIn('No failed attempts found', body)
                self.assertEqual(get('/api/events?outcome=failed'), (200, '[]'))
                status, html = get('/')
                self.assertEqual(status, 200)
                self.assertIn('&lt;i&gt;Tester&lt;/i&gt;', html)
                self.assertNotIn('not-for-display', html)
                status, body = get('/api/events')
                self.assertEqual(status, 200)
                self.assertNotIn('not-for-display', body)
                self.assertEqual([r['time'] for r in json.loads(body)], ['2026-03-03T12:00:00Z', '2026-03-01T12:00:00Z'])
                self.assertEqual(get('/api/events?outcome=typo')[0], 400)
                self.assertEqual(get('/api/events', method='POST')[0], 405)
                data.write_text('{')
                self.assertEqual(get('/')[0], 503)
                data.unlink()
                self.assertEqual(get('/api/events')[0], 503)


class AuditInspection(unittest.TestCase):
    def test_paged_group_and_summary_in_two_solutions(self):
        with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
            solutions = []
            for name, interval in [('Workshop', None), ('Library', 4)]:
                root = Path(temp, name)
                root.mkdir()
                config, snapshot = root / 'solution.json', root / 'events.json'
                reader, action = f'{name}-reader', f'Review <{name}>'
                config.write_text(json.dumps({
                    'version': 1, 'name': name, 'events': snapshot.name, 'readers': [reader],
                }))
                event = {'action': action, 'outcome': 'failed', 'time': '2026-03-01T12:00:00Z'}
                events = [dict(event, actor=f'{name}-{i:02}') for i in range(22)]
                events += [
                    dict(event, actor=f'{name}-newest', time='2026-03-01T13:00:00Z'),
                    dict(event, actor=f'{name}-other', action='Separate action'),
                    dict(event, actor=f'{name}-ok', outcome='success'),
                    dict(event, actor=f'{name}-other-ok', action='Separate action', outcome='success'),
                    dict(event, actor=f'{name}-only-ok', action='Success only', outcome='success'),
                ]
                data = events if interval is None else {'sample_every': interval, 'events': events}
                snapshot.write_text(json.dumps(data))
                get = stack.enter_context(running(config, reader))
                solutions.append((name, interval, config, snapshot, reader, action, events, get))

            for index, (name, interval, config, snapshot, reader, action, events, get) in enumerate(solutions):
                with self.subTest(solution=name):
                    foreign, _, _, _, outsider, _, _, other_get = solutions[1 - index]
                    status, home = get('/')
                    self.assertEqual(status, 200)
                    failed_path = Links(home).targets['Show failed attempts']
                    status, first = get(failed_path)
                    self.assertEqual(status, 200)
                    self.assertNotIn(foreign, first)
                    self.assertIn('Exact snapshot count: 24 (failed: 24; succeeded: 0).', first)
                    if interval:
                        self.assertIn('Estimated source count: 96.', first)
                    else:
                        self.assertNotIn('Estimated source count', first)
                    actors = [f'{name}-newest', *(f'{name}-{i:02}' for i in range(22)), f'{name}-other']
                    next_path = Links(first).targets['Next page']
                    status, second = get(next_path)
                    self.assertEqual(status, 200)
                    self.assertEqual(findall(rf'<td>({name}-[^<]+)</td>', first), actors[:20])
                    self.assertEqual(findall(rf'<td>({name}-[^<]+)</td>', second), actors[20:])
                    self.assertIn('Exact snapshot count: 24', second)
                    previous = Links(second).targets['Previous page']
                    self.assertEqual(get(previous), (200, first))
                    status, dutch = get(Links(second).targets['Nederlands'])
                    self.assertEqual(status, 200)
                    self.assertIn('Pagina 2 van 2', dutch)
                    self.assertEqual(findall(rf'<td>({name}-[^<]+)</td>', dutch), actors[20:])
                    if interval:
                        self.assertIn('Geschat aantal in de bron: 96.', dutch)

                    group_path = Links(second).targets[action]
                    status, group = get(group_path)
                    self.assertEqual(status, 200)
                    self.assertIn(f'Review &lt;{name}&gt; · Failed attempts', group)
                    self.assertIn('Exact snapshot count: 23 (failed: 23; succeeded: 0).', group)
                    self.assertNotIn('Separate action', group)
                    group_links = Links(group).targets
                    status, group_second = get(group_links['Next page'])
                    self.assertEqual(status, 200)
                    self.assertEqual(findall(rf'<td>({name}-[^<]+)</td>', group_second), actors[20:-1])
                    status, success = get(group_links['Show successful attempts'])
                    self.assertEqual(status, 200)
                    self.assertIn(f'<td>{name}-ok</td>', success)
                    self.assertNotIn(f'{name}-other-ok', success)
                    self.assertIn('Exact snapshot count: 1 (failed: 0; succeeded: 1).', success)
                    if interval:
                        self.assertIn('Estimated source count: 4.', success)
                    status, cleared = get(group_links['Show all events'])
                    self.assertEqual(status, 200)
                    self.assertIn('Exact snapshot count: 24 (failed: 23; succeeded: 1).', cleared)
                    self.assertEqual(get(group_links['Back to event list']), (200, first))
                    _, successes = get(Links(home).targets['Show successful attempts'])
                    _, success_only = get(Links(successes).targets['Success only'])
                    status, empty = get(Links(success_only).targets['Show failed attempts'])
                    self.assertEqual(status, 200)
                    self.assertIn('No events match this selection.', empty)
                    self.assertIn('Exact snapshot count: 0', empty)
                    if interval:
                        self.assertIn('Estimated source count: 0.', empty)
                        self.assertIn('not that none occurred', empty)

                    # The old API still returns a flat, unpaged array of recorded matches.
                    status, api = get('/api/events?outcome=failed')
                    self.assertEqual(status, 200)
                    self.assertEqual([row['actor'] for row in json.loads(api)], actors)
                    with running(config, outsider) as denied:
                        for path in (failed_path, next_path, group_path):
                            self.assertEqual(denied(path)[0], 403)
                            self.assertEqual(denied(path, authenticated=False)[0], 401)
                            self.assertEqual(get(path, method='POST')[0], 405)
                    with self.subTest(foreign_link=foreign):
                        self.assertEqual(other_get(group_path)[0], 409)

                    for query in ('page=0', 'page=1&page=2', 'page=1000000000', 'group=bad', 'snapshot='):
                        self.assertEqual(get('/?' + query)[0], 400)
                    self.assertEqual(get('/?page=99&lang=nl'), (404, CATALOGS['nl']['page_not_found']))
                    self.assertEqual(get('/?group=' + '0' * 64), (404, CATALOGS['en']['group_not_found']))
                    original = snapshot.read_bytes()
                    try:
                        snapshot.write_text(json.dumps({'events': events, 'sample_every': True}))
                        self.assertEqual(get(group_path)[0], 503)
                        self.assertEqual(get('/api/events')[0], 503)
                        snapshot.write_text(json.dumps(events[1:]))
                        self.assertEqual(get(next_path), (409, CATALOGS['en']['snapshot_changed']))
                        self.assertEqual(get(group_path), (409, CATALOGS['en']['snapshot_changed']))
                    finally:
                        snapshot.write_bytes(original)


class SolutionContract(unittest.TestCase):
    def test_invalid_manifests_do_not_activate_or_change_the_running_solution(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp, 'solution')
            root.mkdir()
            config = root / 'solution.json'
            events = root / 'events.json'
            snapshot = '[{"time":"2026-03-01T12:00:00Z","actor":"Owner","action":"Inspect","outcome":"failed"}]'
            events.write_text(snapshot)
            active = {'version': 1, 'name': 'Sample', 'events': events.name, 'readers': ['reader']}
            config.write_text(json.dumps(active))
            sibling = root.parent / 'other.json'
            sibling.write_text('[]')
            (root / 'outside.json').symlink_to(sibling)
            (root / 'loop.json').symlink_to('loop.json')
            candidate = {'version': 1, 'name': 'Candidate', 'events': events.name, 'readers': ['other']}
            invalid = {
                'missing version': json.dumps({k: v for k, v in candidate.items() if k != 'version'}),
                'old version': json.dumps(dict(candidate, version=0)),
                'future version': json.dumps(dict(candidate, version=2)),
                'boolean version': json.dumps(dict(candidate, version=True)),
                'fractional type': json.dumps(dict(candidate, version=1.0)),
                'string version': json.dumps(dict(candidate, version='1')),
                'unknown field': json.dumps(dict(candidate, reader=['other'])),
                'invalid reader': json.dumps(dict(candidate, readers=['other', ' '])),
                'blank name': json.dumps(dict(candidate, name=' ')),
                'invalid Unicode name': json.dumps(dict(candidate, name='\ud800')),
                'empty events path': json.dumps(dict(candidate, events='')),
                'absolute path': json.dumps(dict(candidate, events=str(sibling))),
                'parent path': json.dumps(dict(candidate, events='../other.json')),
                'symlink outside': json.dumps(dict(candidate, events='outside.json')),
                'symlink loop': json.dumps(dict(candidate, events='loop.json')),
                'configuration as snapshot': json.dumps(dict(candidate, events=config.name)),
                'duplicate readers': json.dumps(candidate)[:-1] + ', "readers": ["reader"]}',
                'malformed JSON': '{',
            }
            with running(config, 'reader') as get:
                before = get('/api/events')
                self.assertEqual(before[0], 200)
                self.assertEqual(json.loads(before[1]), json.loads(snapshot))
                for case, contents in invalid.items():
                    with self.subTest(case=case):
                        config.write_text(contents)
                        with self.assertRaises(ValueError):
                            create_app(config)
                        self.assertEqual(get('/api/events'), before)
                        self.assertEqual(config.read_text(), contents)
                        self.assertEqual(events.read_text(), snapshot)
                        self.assertEqual(sibling.read_text(), '[]')

    def test_cli_rejects_bad_configuration_before_sign_in(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp, 'solution.json')
            incompatible = {'version': 2, 'name': 'Sample', 'events': 'events.json', 'readers': ['reader']}
            for label, contents in [('malformed', '{'), ('incompatible', json.dumps(incompatible))]:
                config.write_text(contents)
                for lang, messages in CATALOGS.items():
                    with self.subTest(label=label, lang=lang):
                        env = dict(os.environ, AUDITLOG_LANG=lang)
                        result = subprocess.run(
                            [sys.executable, str(ROOT / 'auditlog.py'), str(config), '--user', 'reader', '--port', '0'],
                            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=4, env=env)
                        self.assertEqual(result.returncode, 2)
                        self.assertEqual(result.stdout, '')
                        self.assertEqual(result.stderr, messages['cli_config'].format(version=1) + '\n')
                        self.assertEqual(list(config.parent.iterdir()), [config])


class LanguageParity(unittest.TestCase):
    def test_catalogs_have_translations_and_matching_placeholders(self):
        english, dutch = CATALOGS['en'], CATALOGS['nl']
        self.assertEqual(english.keys(), dutch.keys())
        def fields(value):
            return [name for _, name, _, _ in Formatter().parse(value) if name is not None]
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                self.assertEqual(fields(english[key]), fields(dutch[key]))

    def test_cli_help_argument_and_configuration_errors(self):
        for lang, messages in CATALOGS.items():
            env = dict(os.environ)
            env.pop('AUDITLOG_LANG', None)
            if lang != 'en':
                env['AUDITLOG_LANG'] = lang
            for args, code, key in [
                (['--help'], 0, 'cli_help'), (['--unknown'], 2, 'cli_arguments'),
                (['missing.json', '--user', 'reader'], 2, 'cli_config'),
            ]:
                with self.subTest(lang=lang, args=args):
                    result = subprocess.run([sys.executable, str(ROOT / 'auditlog.py'), *args],
                                            env=env, capture_output=True, text=True, timeout=4)
                    self.assertEqual(result.returncode, code)
                    self.assertEqual((result.stdout + result.stderr).strip(), messages[key].format(version=1).strip())

    def test_http_errors_and_empty_states_in_both_languages(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp, 'solution.json')
            events = Path(temp, 'events.json')
            config.write_text(json.dumps({'version': 1, 'name': 'Sample', 'events': events.name, 'readers': ['reader']}))
            for lang, messages in CATALOGS.items():
                with self.subTest(lang=lang), running(config, 'reader') as get:
                    suffix = '?lang=' + lang
                    events.write_text('[]')
                    self.assertIn(messages['no_events'], get('/' + suffix)[1])
                    self.assertIn(messages['no_failures'], get('/' + suffix + '&outcome=failed')[1])
                    self.assertEqual(get('/' + suffix, authenticated=False), (401, messages['sign_in']))
                    self.assertEqual(get('/missing' + suffix), (404, messages['not_found']))
                    self.assertEqual(get('/' + suffix, method='POST'), (405, messages['read_only']))
                    self.assertEqual(get('/' + suffix + '&outcome=typo'), (400, messages['invalid_selection']))
                    events.unlink()
                    self.assertEqual(get('/' + suffix), (503, messages['unavailable']))
                with running(config, 'unlisted') as get:
                    self.assertEqual(get('/api/events' + suffix), (403, messages['forbidden']))
