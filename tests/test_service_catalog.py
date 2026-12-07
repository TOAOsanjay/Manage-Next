import base64
import io
import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import auditlog
import service_catalog


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
PASSWORD = 'only-for-this-test'


def request(app, user, path='/', fields=None, **extra):
    route, _, query = path.partition('?')
    raw = urlencode(fields or {}).encode()
    env = {'REQUEST_METHOD': 'GET' if fields is None else 'POST', 'PATH_INFO': route, 'QUERY_STRING': query,
           'CONTENT_TYPE': 'application/x-www-form-urlencoded', 'CONTENT_LENGTH': str(len(raw)),
           'wsgi.input': io.BytesIO(raw), 'HTTP_REMOTE_USER': 'catalog-operator', **extra}
    if user:
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
    response = []
    body = b''.join(auditlog.local_login(app, user or 'unused', PASSWORD)(env, lambda s, h: response.extend([s, h]))).decode()
    return int(response[0][:3]), response[1], body


class Token(HTMLParser):
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('name') == 'token':
            self.value = attrs['value']


def decision(app, user, path):
    token = Token()
    token.feed(request(app, user, path)[2])
    return {'token': token.value, 'confirm': 'yes', 'password': PASSWORD}


class Catalog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for site in ('library', 'workshop'):
            shutil.copytree(EXAMPLES / site, self.root / site)
        self.config = self.root / 'library/service-catalog.json'
        self.journal = self.config.with_name('catalog-openings.json')
        self.app = service_catalog.create_app(self.config)
        self.user = 'catalog-operator'
        self.route = '/open/library-index'

    def test_scoped_inspection_and_audited_open_in_both_languages_and_solutions(self):
        for site, prefix, key, en, nl, healthy, gezond in [
                ('library', 'catalog', 'library-index', 'Library index', 'Bibliotheekindex', 'Healthy', 'Gezond'),
                ('workshop', 'workshop', 'workshop-queue', 'Workshop queue', 'Werkplaatswachtrij', 'Degraded', 'Verminderd beschikbaar')]:
            config = self.root / site / 'service-catalog.json'
            url = json.loads(config.read_text())['services'][key]['destination']
            app = service_catalog.create_app(config)
            operator, reader = prefix + '-operator', prefix + '-reader'
            for lang, label, health in [('en', en, healthy), ('nl', nl, gezond)]:
                suffix = '?lang=' + lang
                route = '/open/' + key + suffix
                code, headers, body = request(app, reader, '/' + suffix)
                self.assertEqual(code, 200)
                for text in [label, health, f'lang="{lang}"']:
                    self.assertIn(text, body)
                self.assertNotIn(url, body)
                self.assertNotIn('/open/', body)
                self.assertIn('default-src \'none\'', str(headers))
                self.assertIn('frame-ancestors \'none\'', str(headers))
                self.assertIn(url, request(app, operator, route)[2])
                code, headers, _ = request(app, operator, route, decision(app, operator, route))
                self.assertEqual((code, dict(headers)['Location']), (303, url))
                self.assertEqual(dict(headers)['Referrer-Policy'], 'no-referrer')
            audit = auditlog.create_app(config.with_name('catalog-audit.json'))
            code, _, body = request(audit, prefix + '-auditor', '/api/events')
            self.assertEqual(code, 200)
            self.assertEqual([(e['actor'], e['action'], e['outcome']) for e in json.loads(body)],
                             [(operator, 'catalog.open:' + key, 'success')] * 2)
            self.assertEqual(request(audit, operator)[0], 403)
            self.assertNotIn(PASSWORD, body)
            self.assertNotIn(url, body)

    def test_unknown_health_does_not_remove_services_or_trust_source_destinations(self):
        source = self.config.with_name('resource-observations.json')
        source.unlink()
        for value in (None, '{', '[]', '{}', '{"library-index": {"kind":"service", "health":[], "destination":"untrusted"}, "untrusted":{}}'):
            if value is not None:
                source.write_text(value)
            for lang, unknown in [('nl', 'Onbekend'), ('en', 'Unknown')]:
                code, _, body = request(self.app, self.user, '/?lang=' + lang)
                self.assertEqual(code, 200)
                self.assertIn(unknown, body)
                self.assertIn(self.route, body)
                self.assertNotIn('untrusted', body)
        source.unlink()
        source.symlink_to(self.root / 'workshop/resource-observations.json')
        self.assertIn('Unknown', request(self.app, self.user)[2])

    def test_open_requires_grant_token_explicit_confirmation_and_request_local_password(self):
        form = decision(self.app, self.user, self.route)
        for user, code in [(None, 401), ('workshop-operator', 403)]:
            for path, fields in [('/', None), (self.route, None), (self.route, form)]:
                self.assertEqual(request(self.app, user, path, fields)[0], code)
        self.assertEqual(request(self.app, 'catalog-reader', self.route)[0], 403)
        def denied(user, fields, code, app=self.app):
            status, headers, _ = request(app, user, self.route, fields)
            self.assertEqual(status, code)
            self.assertNotIn('Location', dict(headers))
        denied('catalog-reader', form, 403)
        for overrides, code in [({'token':'bad'}, 403), ({'password':'incorrect'}, 403), ({'password':''}, 403),
                                ({'confirm':'no'}, 400), ({'destination':'http://127.0.0.1:19000/'}, 400)]:
            denied(self.user, form | overrides, code)
        denied(self.user, {k:v for k,v in form.items() if k != 'confirm'}, 400)
        def no_verifier(env, start):
            del env['manage_next.reauthenticate']
            return self.app(env, start)
        denied(self.user, form, 403, no_verifier)
        events = json.loads(self.journal.read_text())
        self.assertEqual([e['outcome'] for e in events], ['failed'] * 8)
        self.assertNotIn(PASSWORD, self.journal.read_text())
        self.assertEqual(request(self.app, self.user, self.route + '?url=other', form)[0], 400)
        self.assertEqual(request(self.app, self.user, '/open/workshop-queue', form)[0], 404)

    def test_grants_and_tokens_are_service_and_identity_specific(self):
        config = json.loads(self.config.read_text())
        services = config['services']
        services['second'] = services['library-index'] | {'destination':'http://127.0.0.1:18786/console', 'openers':[self.user]}
        services['library-index']['openers'].append('catalog-reader')
        self.config.write_text(json.dumps(config))
        app = service_catalog.create_app(self.config)
        form = decision(app, self.user, self.route)
        self.assertEqual(request(app, self.user, '/open/second', form)[0], 403)
        self.assertEqual(request(app, 'catalog-reader', self.route, form)[0], 403)
        self.assertEqual(request(app, 'catalog-reader', '/open/second')[0], 403)
        self.assertEqual(request(app, 'catalog-reader', '/open/second', decision(app, 'catalog-reader', self.route))[0], 403)

    def test_refuses_unsafe_destinations_and_unscoped_grants_at_startup(self):
        config = json.loads(self.config.read_text())
        entry = config['services']['library-index']
        for url in ['https://example.invalid/', '//127.0.0.1:8080/', 'http://localhost:8080/', 'javascript:noop',
                    'http://127.0.0.1@other:8080/', 'http://127.0.0.1:65536/', 'http://127.0.0.1:80/',
                    'http://127.0.0.1:8080//other', 'http://127.0.0.1:8080/../admin', 'http://127.0.0.1:8080/%2f',
                    'http://127.0.0.1:8080/?next=other', 'http://127.0.0.1:8080/#other', 'http://127.0.0.1:8080/\r\n']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                entry['destination'] = url
                self.config.write_text(json.dumps(config))
                service_catalog.create_app(self.config)
        entry.update(destination='http://127.0.0.1:8080/', openers=['workshop-operator'])
        self.config.write_text(json.dumps(config))
        with self.assertRaises(ValueError):
            service_catalog.create_app(self.config)

    def test_audit_failure_never_redirects_or_replaces_corrupt_history(self):
        form = decision(self.app, self.user, self.route)
        with patch('snapshot.Path.replace', side_effect=OSError('synthetic write failure')):
            self.assertEqual(request(self.app, self.user, self.route, form)[0], 503)
        self.assertEqual(json.loads(self.journal.read_text()), [])
        for raw in ['{', '{}', '[{}]']:
            self.journal.write_text(raw)
            code, headers, _ = request(self.app, self.user, self.route, form)
            self.assertEqual(code, 503)
            self.assertNotIn('Location', dict(headers))
            self.assertEqual(self.journal.read_text(), raw)
        self.journal.unlink()
        self.assertEqual(request(self.app, self.user, self.route, form)[0], 503)
        self.assertFalse(self.journal.exists())
        other = self.root / 'workshop/catalog-openings.json'
        self.journal.symlink_to(other)
        self.assertEqual(request(self.app, self.user, self.route, form)[0], 503)
        self.assertEqual(json.loads(other.read_text()), [])

    def test_concurrent_handoffs_keep_both_records(self):
        apps = (self.app, service_catalog.create_app(self.config))
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(request, app, self.user, self.route, decision(app, self.user, self.route)) for app in apps]
            self.assertEqual([job.result()[0] for job in jobs], [303, 303])
        self.assertEqual([e['outcome'] for e in json.loads(self.journal.read_text())], ['success', 'success'])
