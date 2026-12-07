import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from string import Formatter
from wsgiref.simple_server import make_server, WSGIRequestHandler

from auditlog import create_app, local_login


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
ROOT = EXAMPLES.parent
CATALOGS = {lang: json.loads((ROOT / 'locales' / f'{lang}.json').read_text(encoding='utf-8')) for lang in ('en', 'nl')}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.targets = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.targets.append(dict(attrs)['href'])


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
        for folder, reader, failed, success, foreign in [
            ('workshop', 'workshop-reader', 'Close work order', 'Open work order', 'Update title'),
            ('library', 'catalog-reader', 'Update title', 'Add edition', 'Close work order'),
        ]:
            with self.subTest(folder=folder), running(EXAMPLES / folder / 'solution.json', reader) as get:
                status, before = get('/')
                self.assertEqual(status, 200)
                self.assertIn(success, before)
                self.assertNotIn(foreign, before)
                self.assertIn('<html lang="en">', before)
                self.assertIn('Show failed attempts', before)
                links = Links()
                links.feed(before)
                status, selected = get(links.targets[0])
                self.assertEqual(status, 200)
                self.assertIn(failed, selected)
                self.assertNotIn(success, selected)
                self.assertNotIn(foreign, selected)
                status, api = get('/api/events?outcome=failed')
                self.assertEqual(status, 200)
                self.assertEqual([(r['action'], r['outcome']) for r in json.loads(api)], [(failed, 'failed')])
                links = Links()
                links.feed(selected)
                self.assertEqual(get(links.targets[0]), (200, before))
                status, dutch = get(links.targets[1])
                self.assertEqual(status, 200)
                self.assertIn('<html lang="nl">', dutch)
                self.assertIn(CATALOGS['nl']['failed_attempts'], dutch)
                self.assertIn(failed, dutch)
                self.assertNotIn(success, dutch)
                links = Links()
                links.feed(dutch)
                self.assertEqual(get(links.targets[1]), (200, selected))
                status, cleared = get(links.targets[0])
                self.assertEqual(status, 200)
                self.assertIn(CATALOGS['nl']['all_events'], cleared)
                self.assertIn(success, cleared)

    def test_missing_login_and_cross_solution_reader_are_denied(self):
        with running(EXAMPLES / 'library/solution.json', 'workshop-reader') as get:
            for path in ('/', '/api/events?outcome=failed'):
                forged = {'X-Remote-User': 'catalog-reader', 'Remote-User': 'catalog-reader'}
                self.assertEqual(get(path, authenticated=False, extra=forged)[0], 401)
                status, body = get(path, extra=forged)
                self.assertEqual(status, 403)
                self.assertNotIn('Update title', body)

    def test_empty_selection_safe_projection_order_and_unavailable_source(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp, 'solution.json')
            data = Path(temp, 'events.json')
            config.write_text(json.dumps({'name': 'Sample', 'events': data.name, 'readers': ['reader']}))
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
                    self.assertEqual((result.stdout + result.stderr).strip(), messages[key].strip())

    def test_http_errors_and_empty_states_in_both_languages(self):
        with tempfile.TemporaryDirectory() as temp:
            config = Path(temp, 'solution.json')
            events = Path(temp, 'events.json')
            config.write_text(json.dumps({'name': 'Sample', 'events': events.name, 'readers': ['reader']}))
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
