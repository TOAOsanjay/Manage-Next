import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from alerts import MESSAGES, create_app
from auditlog import local_login
from test_auditlog import Links


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 3, 5, 13, tzinfo=timezone.utc)
TIME = '2026-03-05T11:00:00Z'
API = '/api/alerts'
FIRING = {'name': '<Queue delay>', 'state': 'firing', 'incident_id': 'WS-14'}
LINK = 'https://incidents.example.invalid/workshop/WS-14?view=notes&sort=date'


def client(config, user):
    app = validator(local_login(create_app(config, clock=lambda: NOW), user, 'synthetic-only', catalog=MESSAGES))

    def request(url=API, method='GET', authenticated=True, **headers):
        path = urlsplit(url)
        env = {'SCRIPT_NAME': '', 'PATH_INFO': path.path, 'QUERY_STRING': path.query,
               'REQUEST_METHOD': method, 'wsgi.input': io.BytesIO(), **headers}
        setup_testing_defaults(env)
        if authenticated:
            token = base64.b64encode(f'{user}:synthetic-only'.encode()).decode()
            env['HTTP_AUTHORIZATION'] = f'Basic {token}'
        result = []
        response = app(env, lambda status, headers: result.extend((int(status[:3]), dict(headers))))
        try:
            body = b''.join(response).decode()
        finally:
            response.close()
        return result[0], body, result[1]

    return request


class AlertRegister(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name, 'solution')
        self.folder.mkdir()
        self.config = self.folder / 'monitoring.json'
        self.source = self.folder / 'alerts.json'
        self.manifest = {'version': 1, 'name': 'Sample', 'readers': ['operator'], 'adapter': 'json-snapshot',
                         'alerts': self.source.name, 'max_age_hours': 2, 'incidents': {'WS-14': LINK}}
        self.configure()

    def configure(self, **overrides):
        self.config.write_text(json.dumps(self.manifest | overrides), encoding='utf-8')

    def snapshot(self, alerts, timestamp=TIME):
        self.source.write_text(json.dumps({'observed_at': timestamp, 'alerts': alerts}), encoding='utf-8')

    def check_state(self, request, state, status=200):
        code, body, headers = request()
        self.assertEqual(code, status)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        payload = json.loads(body)
        self.assertEqual(payload['state'], state)
        for query, lang in (('', 'en'), ('?lang=nl', 'nl')):
            code, page, _ = request('/' + query)
            self.assertEqual(code, status)
            self.assertIn(f'<html lang="{lang}">', page)
            self.assertIn(f'<strong>{MESSAGES[lang][state]}</strong>', page)
        return payload

    def test_independent_solutions_and_denial_on_both_routes(self):
        workshop = ROOT / 'examples/workshop/monitoring.json'
        library = ROOT / 'examples/library/monitoring.json'
        workshop_url = 'https://incidents.example.invalid/workshop/WS-14'
        library_url = 'https://incidents.example.invalid/library/LIB-7'
        a = client(workshop, 'workshop-reader')
        b = client(library, 'catalog-reader')
        self.assertEqual(self.check_state(a, 'firing'), {
            'state': 'firing', 'observed_at': TIME, 'alerts': [
                {'name': 'Workshop queue delay', 'state': 'firing',
                 'incident_id': 'WS-14', 'incident_url': workshop_url},
                {'name': 'Workshop backup window', 'state': 'silenced'},
            ],
        })
        self.assertEqual(self.check_state(b, 'silenced'), {
            'state': 'silenced', 'observed_at': '2026-03-05T11:15:00Z', 'alerts': [
                {'name': 'Library catalog refresh', 'state': 'silenced',
                 'incident_id': 'LIB-7', 'incident_url': library_url},
            ],
        })
        for request, name, incident_id, own_url in (
                (a, 'Workshop queue delay', 'WS-14', workshop_url),
                (b, 'Library catalog refresh', 'LIB-7', library_url)):
            for path, language_link in (('/', {'Nederlands': '/?lang=nl'}), ('/?lang=nl', {'English': '/'})):
                _, page, _ = request(path)
                self.assertIn(name, page)
                self.assertEqual(Links(page).targets, {f'Open incident {incident_id}': own_url, **language_link})
                self.assertNotIn('PRIVATE-', page)
                self.assertNotIn('private.example.invalid', page)
                self.assertNotIn('LIB-7' if incident_id == 'WS-14' else 'WS-14', page)
        for config, user, outsider in ((workshop, 'workshop-reader', 'catalog-reader'),
                                       (library, 'catalog-reader', 'workshop-reader')):
            request = client(config, outsider)
            for path in ('/', API):
                forged = {'HTTP_X_REMOTE_USER': user, 'HTTP_REMOTE_USER': user}
                self.assertEqual(request(path, authenticated=False, **forged)[0], 401)
                status, body, _ = request(path, **forged)
                self.assertEqual(status, 403)
                self.assertNotIn('incidents.example.invalid', body)
                self.assertNotIn('Workshop queue delay', body)
                self.assertNotIn('Library catalog refresh', body)
                self.assertEqual(request(path, method='POST', **forged)[0], 403)

    def test_monitoring_freshness_failure_and_recovery(self):
        self.configure(adapter='json-monitoring',
                       monitoring={'source_id': 'local-monitor', 'checks': {'primary': 'Queue delay'}})
        observation = {'source_id': 'local-monitor', 'status': 'available', 'observed_at': TIME,
                       'checks': [{'id': 'primary', 'status': 'alerting', 'incident_id': 'WS-14'}]}
        request = client(self.config, 'operator')

        def publish(**changes):
            self.source.write_text(json.dumps(observation | changes), encoding='utf-8')

        self.assertEqual(self.check_state(request, 'unavailable', 503), {'state': 'unavailable', 'alerts': []})
        publish()
        self.check_state(request, 'firing')
        stale = '2026-03-05T10:59:59Z'
        publish(observed_at=stale)
        result = self.check_state(request, 'stale')
        self.assertEqual((result['last_result'], result['observed_at']), ('firing', stale))
        self.assertEqual(result['alerts'][0]['incident_url'], LINK)
        for path, summary in (('/', 'Last reported: Firing'), ('/?lang=nl', 'Laatst gemeld: Actief')):
            _, page, _ = request(path)
            self.assertIn(summary, page)
            self.assertIn(f'<time datetime="{stale}">', page)

        for failure in (
                {'status': 'unavailable'},
                {'source_id': 'another-monitor'},
                {'observed_at': '2026-03-05T13:00:01Z'},
                {'checks': []},
                {'checks': [{'id': 'other', 'status': 'ok'}]},
                {'checks': [{'id': 'primary', 'status': 'unavailable'}]},
                {'checks': observation['checks'] * 2}):
            with self.subTest(failure=failure):
                publish(**failure)
                self.assertEqual(self.check_state(request, 'unavailable', 503),
                                 {'state': 'unavailable', 'alerts': []})
                self.assertNotIn('<table>', request('/')[1])
        self.source.write_text('{broken', encoding='utf-8')
        self.check_state(request, 'unavailable', 503)
        publish(checks=[{'id': 'primary', 'status': 'ok', 'incident_id': 'WS-14'}])
        self.assertEqual(self.check_state(request, 'empty')['alerts'], [])
        self.assertNotIn(LINK, request('/')[1])

    def test_other_solution_feed_is_not_an_observation_of_this_solution(self):
        for home, user, other in (('workshop', 'workshop-reader', 'library'),
                                  ('library', 'catalog-reader', 'workshop')):
            with self.subTest(solution=home):
                self.config.write_bytes((ROOT / 'examples' / home / 'monitoring.json').read_bytes())
                self.source.write_bytes((ROOT / 'examples' / other / 'alerts.json').read_bytes())
                request = client(self.config, user)
                self.assertEqual(self.check_state(request, 'unavailable', 503),
                                 {'state': 'unavailable', 'alerts': []})
                self.assertNotIn('incidents.example.invalid', request('/')[1])

    def test_incident_link_is_solution_owned_and_read_only(self):
        self.snapshot([FIRING | {'incident_url': 'https://foreign.example.invalid'},
                       FIRING | {'incident_id': 'LIB-7', 'state': 'silenced'}])
        request = client(self.config, 'operator')
        self.assertEqual(self.check_state(request, 'firing')['alerts'], [
            FIRING | {'incident_url': LINK}, {'name': FIRING['name'], 'state': 'silenced'}])
        for query in ('', '?lang=nl'):
            _, html, _ = request('/' + query)
            self.assertEqual(Links(html).targets, {
                'Open incident WS-14': LINK,
                **({'English': '/'} if query else {'Nederlands': '/?lang=nl'}),
            })
            self.assertIn('&lt;Queue delay&gt;', html)
        before = self.source.read_bytes()
        for route in ('/', API):
            for method in ('POST', 'PATCH', 'DELETE'):
                code, _, headers = request(route, method)
                self.assertEqual((code, headers['Allow']), (405, 'GET'))
            self.assertEqual(request(route + '?solution=library')[0], 400)
        self.assertEqual(self.source.read_bytes(), before)

    def test_freshness_boundary_and_empty_are_not_health(self):
        request = client(self.config, 'operator')
        self.snapshot([FIRING])
        self.check_state(request, 'firing')
        self.snapshot([FIRING], '2026-03-05T10:59:59Z')
        result = self.check_state(request, 'stale')
        self.assertEqual(result['last_result'], 'firing')
        self.assertEqual(result['alerts'][0]['incident_url'], LINK)
        self.assertIn('Last reported: Firing', request('/')[1])
        self.snapshot([], '2026-03-05T10:59:59Z')
        self.assertEqual(self.check_state(request, 'stale')['last_result'], 'empty')
        self.snapshot([])
        self.assertEqual(self.check_state(request, 'empty')['alerts'], [])
        self.assertNotIn('<table>', request('/')[1])

    def test_adapter_failures_are_unavailable_and_can_recover(self):
        request = client(self.config, 'operator')
        outsider = client(self.config, 'outsider')
        for contents in (None, '{broken', '{"observed_at": "2026-03-05T13:00:01Z", "alerts": []}',
                         json.dumps({'observed_at': TIME, 'alerts': [FIRING, {'state': 'unknown'}]})):
            with self.subTest(contents=contents):
                if contents is not None:
                    self.source.write_text(contents, encoding='utf-8')
                self.assertEqual(self.check_state(request, 'unavailable', 503)['alerts'], [])
                self.assertEqual(outsider()[0], 403)
        outside = self.folder.parent / 'other.json'
        self.snapshot([FIRING])
        self.source.rename(outside)
        self.source.symlink_to(outside)
        self.check_state(request, 'unavailable', 503)
        self.source.unlink()
        self.snapshot([FIRING])
        self.check_state(request, 'firing')

    def test_invalid_adapter_and_unsafe_incident_catalog_are_rejected(self):
        for config in ({'adapter': 'unspecified'}, {'max_age_hours': True},
                       {'adapter': 'json-monitoring'},
                       {'adapter': 'json-monitoring', 'monitoring': {'source_id': '', 'checks': {'a': 'A'}}},
                       {'adapter': 'json-monitoring', 'monitoring': {'source_id': 'source', 'checks': {}}},
                       *({'incidents': {'WS-14': url}} for url in (
                           'javascript:alert(1)', '//incident.example.invalid/WS-14',
                           'https://reader@incident.example.invalid/', 'https://incident.example.invalid/\n'))):
            with self.subTest(config=config):
                self.configure(**config)
                with self.assertRaises(ValueError):
                    create_app(self.config)

    def test_language_catalogs_and_cli(self):
        self.assertEqual(MESSAGES['en'].keys(), MESSAGES['nl'].keys())
        for lang, help_word, invalid_word in (('en', 'Usage:', 'Cannot load the solution'),
                                               ('nl', 'Gebruik:', 'Kan de oplossing niet laden')):
            env = dict(os.environ, ALERTS_LANG=lang)
            help_result = subprocess.run([sys.executable, str(ROOT / 'alerts.py'), '--help'],
                                         env=env, capture_output=True, text=True, timeout=3)
            self.assertEqual(help_result.returncode, 0)
            self.assertIn(help_word, help_result.stdout)
            self.configure(adapter='invalid')
            invalid = subprocess.run([sys.executable, str(ROOT / 'alerts.py'), str(self.config), '--user', 'operator'],
                                     env=env, capture_output=True, text=True, timeout=3)
            self.assertEqual(invalid.returncode, 2)
            self.assertIn(invalid_word, invalid.stderr)
