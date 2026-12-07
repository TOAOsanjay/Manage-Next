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
import service_status


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
PASSWORD = 'local-test-only'


class Forms(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.forms = {}
        self.current = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.current = {}
        elif tag == 'input' and attrs.get('type') == 'hidden':
            self.current[attrs['name']] = attrs['value']

    def handle_endtag(self, tag):
        if tag == 'form':
            self.forms[self.current['action']] = {**self.current, 'confirm': 'yes', 'password': PASSWORD}


def request(app, user, path='/', fields=None, **extra):
    route, _, query = path.partition('?')
    raw = urlencode(fields or {}).encode()
    env = {'REQUEST_METHOD': 'GET' if fields is None else 'POST', 'PATH_INFO': route, 'QUERY_STRING': query,
           'CONTENT_TYPE': 'application/x-www-form-urlencoded', 'CONTENT_LENGTH': str(len(raw)),
           'wsgi.input': io.BytesIO(raw), 'HTTP_AUTHORIZATION': 'Basic ' +
           base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode(), **extra}
    response = []
    gateway = auditlog.local_login(app, user, PASSWORD)
    body = b''.join(gateway(env, lambda status, headers: response.append(status))).decode()
    return int(response[0][:3]), body


class StatusDecisions(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.apps = {}
        for site in ('library', 'workshop'):
            config = self.root / site / 'service-status.json'
            shutil.copytree(EXAMPLES / site, config.parent)
            self.apps[site] = service_status.create_app(config)
        self.app = self.apps['library']
        self.publisher = 'catalog-publisher'
        self.journal = self.root / 'library/status-journal.json'
        self.source = self.root / 'library/status-proposals.json'

    def preview(self):
        return Forms(request(self.app, self.publisher, '/review')[1]).forms

    def submit(self, form):
        return request(self.app, self.publisher, '/review', form)[0]

    def test_scoped_gates_require_explicit_reauthentication_and_confirmation(self):
        form = self.preview()['publish']
        for user in ('catalog-reader', 'workshop-publisher'):
            for fields in (None, form):
                self.assertEqual(request(self.app, user, '/review', fields,
                                         HTTP_REMOTE_USER=self.publisher)[0], 403)
        for overrides, code in [({'password': ''}, 403), ({'password': 'wrong'}, 403),
                                ({'confirm': 'no'}, 400), ({'action': 'suppress'}, 403),
                                ({'token': '0' * 64}, 403), ({'key': 'different'}, 403),
                                ({'extra': 'untrusted'}, 400)]:
            with self.subTest(overrides=overrides):
                self.assertEqual(self.submit(form | overrides), code)
        self.assertEqual(self.submit({k: v for k, v in form.items() if k != 'confirm'}), 400)
        self.assertEqual(request(self.apps['workshop'], 'workshop-publisher', '/review', form)[0], 403)
        self.assertEqual(request(self.app, self.publisher, '/', form)[0], 405)
        self.assertEqual(json.loads(self.journal.read_text()), [])

    def test_preview_publication_privacy_and_audit_in_each_solution(self):
        for site, app in self.apps.items():
            with self.subTest(site=site):
                root = self.root / site
                prefix = 'catalog' if site == 'library' else 'workshop'
                reader, publisher = prefix + '-reader', prefix + '-publisher'
                source = root / 'status-proposals.json'
                before = source.read_bytes()
                key, row = next(iter(json.loads(before).items()))
                preview = request(app, publisher, '/review?lang=nl')[1]
                for lang in ('en', 'nl'):
                    self.assertIn(row['public'][lang]['body'], preview)
                    self.assertNotIn(row['public'][lang]['body'], request(app, reader, '/?lang=' + lang)[1])
                self.assertNotIn(row['reason'], preview)
                self.assertNotIn(row['incident'], preview)
                form = Forms(preview).forms['publish']
                self.assertEqual(request(app, publisher, '/review', form)[0], 303)
                self.assertEqual(source.read_bytes(), before)
                for lang in ('en', 'nl'):
                    code, published = request(app, reader, '/?lang=' + lang)
                    self.assertEqual(code, 200)
                    self.assertIn(row['public'][lang]['body'], published)
                    self.assertNotIn(row['reason'], published)
                    self.assertNotIn(row['incident'], published)
                    self.assertNotIn('/review', published)
                    self.assertNotIn(publisher, published)
                journal = (root / 'status-journal.json').read_text()
                for private in (row['reason'], row['incident'], PASSWORD):
                    self.assertNotIn(private, journal)
                audit = auditlog.create_app(root / 'status-audit.json')
                code, data = request(audit, prefix + '-auditor', '/api/events')
                self.assertEqual(code, 200)
                event, = json.loads(data)
                self.assertEqual((event['actor'], event['action'], event['outcome']),
                                 (publisher, 'status.publish:' + key, 'success'))
                self.assertEqual(request(audit, reader, '/api/events')[0], 403)

    def test_changed_proposal_suppression_withdrawal_and_unavailable_sources(self):
        stale = self.preview()['publish']
        rows = json.loads(self.source.read_text())
        copy = rows['catalog-search']['public']
        copy['en']['body'] = 'First approved text.'
        self.source.write_text(json.dumps(rows))
        self.assertEqual(self.submit(stale), 409)
        self.assertEqual(self.submit(self.preview()['publish']), 303)
        copy['en']['body'] = 'Replacement <unsafe>.'
        self.source.write_text(json.dumps(rows))
        proposals = self.preview()
        self.assertEqual(self.submit(proposals['suppress']), 303)
        self.assertEqual(self.submit(proposals['publish']), 409)
        def published():
            return request(self.app, 'catalog-reader')[1]
        self.assertIn('First approved text.', published())
        self.assertNotIn('Replacement', published())
        self.assertEqual(self.preview().keys(), {'withdraw'})
        copy['nl']['title'] += '!'
        self.source.write_text(json.dumps(rows))
        replacement = self.preview()['publish']
        self.source.unlink()
        self.assertEqual(self.submit(replacement), 503)
        self.source.write_text(json.dumps(rows))
        self.assertEqual(self.submit(replacement), 303)
        self.assertIn('Replacement &lt;unsafe&gt;.', published())
        self.assertNotIn('First approved text.', published())
        self.source.write_text('{')
        code, review = request(self.app, self.publisher, '/review')
        self.assertEqual(code, 503)
        self.assertIn('Replacement &lt;unsafe&gt;.', published())
        withdrawal = Forms(review).forms['withdraw']
        self.assertEqual(self.submit(withdrawal | {'password': 'bad'}), 403)
        self.assertEqual(self.submit(withdrawal), 303)
        self.assertNotIn('Replacement', published())
        self.assertEqual(self.submit(withdrawal), 409)
        events = json.loads(self.journal.read_text())
        self.assertEqual([e['action'].split(':')[0] for e in events],
                         ['status.publish', 'status.suppress', 'status.publish', 'status.withdraw'])
        self.assertNotIn('public', events[1])
        self.journal.unlink()
        self.assertEqual(request(self.app, 'catalog-reader')[0], 503)
        self.assertEqual(self.submit(withdrawal), 503)
        self.assertFalse(self.journal.exists())

    def test_conflicting_decisions_from_independent_workers_have_one_winner(self):
        second = service_status.create_app(self.root / 'library/service-status.json')
        suppress = Forms(request(second, self.publisher, '/review')[1]).forms['suppress']
        approve = self.preview()['publish']
        with ThreadPoolExecutor(2) as pool:
            decisions = [pool.submit(request, app, self.publisher, '/review', form)
                         for app, form in [(self.app, approve), (second, suppress)]]
        self.assertEqual(sorted(job.result()[0] for job in decisions), [303, 409])
        winner, = json.loads(self.journal.read_text())
        self.assertEqual('Catalogue search is delayed' in request(self.app, 'catalog-reader')[1],
                         winner['action'].startswith('status.publish:'))

    def test_invalid_or_unwritable_journal_never_publishes(self):
        form = self.preview()['publish']
        with patch('snapshot.Path.replace', side_effect=OSError('synthetic write failure')):
            self.assertEqual(self.submit(form), 503)
        self.assertEqual(json.loads(self.journal.read_text()), [])
        self.assertNotIn('Catalogue search is delayed', request(self.app, 'catalog-reader')[1])
        for bad in [b'{', b'{}', b'[{}]']:
            self.journal.write_bytes(bad)
            self.assertEqual(self.submit(form), 503)
            self.assertEqual(request(self.app, 'catalog-reader')[0], 503)
            self.assertEqual(self.journal.read_bytes(), bad)
