import base64
import json
import shutil
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

from auditlog import create_app as audit_app, local_login
from signal_register import create_app
from snapshot import write_snapshot


ROOT = Path(__file__).resolve().parents[1]
TARGET = '/signals/sample-export/acknowledge'
PASSWORD = 'exercise-only'


class Forms(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.forms = {}
        self.current = None
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'form':
            self.current = self.forms.setdefault(fields['action'], {})
        elif tag == 'input' and self.current is not None and fields.get('type') == 'hidden':
            self.current[fields['name']] = fields['value']

    def handle_endtag(self, tag):
        if tag == 'form':
            self.current = None


class SignalRegisterTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = datetime(2026, 7, 1, 11, tzinfo=timezone.utc)
        self.apps = {}
        for scope in ('workshop', 'library'):
            folder = self.root / scope
            folder.mkdir()
            for path in (ROOT / 'examples' / scope).glob('signal-*.json'):
                shutil.copyfile(path, folder / path.name)
            self.apps[scope] = create_app(folder / 'signal-register.json', clock=lambda: self.now)

    def call(self, scope='workshop', path='/', *, user=None, method='GET', form=None, app=None):
        user = user or f'{scope}-operator'
        url = urlsplit(path)
        data = urlencode(form or {}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=url.path, QUERY_STRING=url.query, REQUEST_METHOD=method,
                   CONTENT_TYPE='application/x-www-form-urlencoded', CONTENT_LENGTH=str(len(data)))
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        env['wsgi.input'] = BytesIO(data)
        response = []
        gateway = local_login(app or self.apps[scope], user, PASSWORD)
        body = b''.join(gateway(env, lambda status, headers: response.extend((status, dict(headers))))).decode()
        return int(response[0].split()[0]), response[1], body

    def form(self, scope='workshop', *, query='', user=None):
        code, _, page = self.call(scope, '/' + query, user=user)
        self.assertEqual(code, 200, page)
        return Forms(page).forms[TARGET + query]

    def submit(self, form, scope='workshop', *, query='', user=None, target=TARGET):
        return self.call(scope, target + query, user=user, method='POST', form=form)

    def source(self, scope='workshop'):
        return self.root / scope / 'signal-source.json'

    def journal(self, scope='workshop'):
        return self.root / scope / 'signal-events.json'

    def events(self, scope='workshop'):
        return json.loads(self.journal(scope).read_text(encoding='utf-8'))

    def test_operator_paths_in_english_and_dutch_use_independent_scopes(self):
        for scope, query, language, label, action, receipt in (
                ('workshop', '', 'en', 'Sample export is delayed', 'Acknowledge signal', 'Acknowledged by'),
                ('library', '?lang=nl', 'nl', 'Voorbeeldexport van de catalogus vraagt om controle',
                 'Erken signaal', 'Erkend door')):
            with self.subTest(scope=scope):
                incident = self.root / scope / 'incident-events.json'
                shutil.copyfile(ROOT / 'examples' / scope / incident.name, incident)
                original_source, original_incidents = self.source(scope).read_bytes(), incident.read_bytes()
                code, _, page = self.call(scope, '/' + query)
                self.assertEqual(code, 200)
                self.assertIn(f'<html lang="{language}">', page)
                self.assertIn(label, page)
                self.assertIn(action, page)
                self.assertEqual(self.events(scope), [])
                code, headers, _ = self.submit(Forms(page).forms[TARGET + query], scope, query=query)
                self.assertEqual(code, 303)
                self.assertEqual(headers['Location'], f'/{query}#signal-sample-export')
                code, _, page = self.call(scope, headers['Location'])
                self.assertEqual(code, 200)
                self.assertIn(f'{receipt} {scope}-operator', page)
                self.assertNotIn(TARGET + query, Forms(page).forms)
                self.assertEqual(self.events(scope), [dict(scope=scope, actor=f'{scope}-operator',
                    action='signals.acknowledge:sample-export', outcome='success', time='2026-07-01T11:00:00Z')])
                self.assertEqual(self.source(scope).read_bytes(), original_source)
                self.assertEqual(incident.read_bytes(), original_incidents)

    def test_audit_viewer_reads_persisted_acknowledgment_after_restart(self):
        self.assertEqual(self.submit(self.form())[0], 303)
        config = self.root / 'workshop' / 'signal-register.json'
        self.apps['workshop'] = create_app(config, clock=lambda: self.now)
        self.assertIn('Acknowledged by workshop-operator', self.call()[2])
        audit_config = config.with_name('audit.json')
        write_snapshot(audit_config, dict(version=1, name='Workshop', events=self.journal().name,
                                          readers=['workshop-reader']))
        code, _, page = self.call(path='/api/events', user='workshop-reader', app=audit_app(audit_config))
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(page), [dict(actor='workshop-operator', action='signals.acknowledge:sample-export',
                                                 outcome='success', time='2026-07-01T11:00:00Z')])

    def test_reader_cross_scope_and_wrong_actor_or_occurrence_cannot_acknowledge(self):
        form = self.form()
        self.assertFalse(Forms(self.call(user='workshop-reader')[2]).forms)
        self.assertEqual(self.call(path=TARGET)[0], 405)
        self.assertEqual(self.submit(form, user='workshop-reader')[0], 403)
        self.assertEqual(self.submit(form, user='workshop-supervisor')[0], 403)
        self.assertEqual(self.submit(form, target=TARGET.replace('sample-export', 'queue-exercise'))[0], 403)
        code, _, denied = self.call('library', user='workshop-operator')
        self.assertEqual(code, 403)
        self.assertNotIn('Practice catalog export', denied)
        self.assertEqual(self.submit(form, 'library', user='workshop-operator')[0], 403)
        self.assertEqual(self.submit(form, 'library')[0], 403)
        self.assertEqual(self.events(), [])
        self.assertEqual(self.events('library'), [])

    def test_duplicate_acknowledgment_even_across_operators(self):
        users = ('workshop-operator', 'workshop-supervisor')
        # Separate app instances share the same journal, as independent WSGI workers would.
        apps = (self.apps['workshop'], create_app(self.root / 'workshop' / 'signal-register.json',
                                                 clock=lambda: self.now))
        forms = [Forms(self.call(user=user, app=app)[2]).forms[TARGET] for user, app in zip(users, apps)]
        ready = threading.Barrier(2, timeout=3)

        def acknowledge(index):
            ready.wait()
            return self.call(path=TARGET, user=users[index], method='POST', form=forms[index], app=apps[index])

        with ThreadPoolExecutor(2) as workers:
            results = list(workers.map(acknowledge, range(2)))
        self.assertCountEqual([status for status, _, _ in results], [303, 409])
        winner = next(i for i, (status, _, _) in enumerate(results) if status == 303)
        self.assertIn('already been acknowledged', results[1 - winner][2])
        self.assertEqual([event['actor'] for event in self.events()], [users[winner]])
        self.assertEqual(self.submit(forms[0])[0], 409)
        self.assertEqual(len(self.events()), 1)

    def test_expiry_at_exact_instant_rejects_open_form_and_preserves_receipt(self):
        form = self.form()
        self.now += timedelta(hours=1)
        code, _, page = self.submit(form)
        self.assertEqual(code, 409)
        self.assertIn('signal has expired', page)
        self.assertFalse(Forms(self.call()[2]).forms)
        self.assertEqual(self.events(), [])
        self.now -= timedelta(seconds=1)
        self.assertEqual(self.submit(form)[0], 303)
        self.now += timedelta(seconds=1)
        _, _, page = self.call()
        self.assertIn('Acknowledged by workshop-operator', page)
        self.assertFalse(Forms(page).forms)

    def test_unknown_stale_unavailable_and_empty_have_distinct_outcomes(self):
        source = self.source()
        original = json.loads(source.read_text(encoding='utf-8'))
        form = self.form()
        cases = (
            ({'mode': original['mode'], 'scope': 'workshop', 'status': 'unknown'},
             200, 409, 'Signal source status is unknown', None),
            ({**original, 'observed_at': '2026-07-01T06:59:59Z'}, 200, 409, 'Signal source is stale', None),
            (None, 503, 503, 'Signal source is unavailable', None),
            ({**original, 'scope': 'library'}, 503, 503, 'Signal source is unavailable', None),
            ({**original, 'signals': []}, 200, 409, 'current snapshot contains no signals', 'changed or was removed'),
        )
        for snapshot, get_code, post_code, text, post_text in cases:
            with self.subTest(snapshot=snapshot):
                if snapshot is None:
                    source.unlink()
                else:
                    write_snapshot(source, snapshot)
                code, _, page = self.call()
                self.assertEqual(code, get_code)
                self.assertIn(text, page)
                self.assertFalse(Forms(page).forms)
                code, _, result = self.submit(form)
                self.assertEqual(code, post_code)
                self.assertIn(post_text or text, result)
                self.assertEqual(self.events(), [])

    def test_changed_signal_and_unavailable_audit_fail_closed(self):
        form = self.form()
        source = json.loads(self.source().read_text(encoding='utf-8'))
        source['signals'][0]['nl'] += ' (bijgewerkt)'
        write_snapshot(self.source(), source)
        self.assertIn('changed or was removed', self.submit(form)[2])
        self.assertEqual(self.events(), [])
        form = self.form(query='?lang=nl')
        self.journal().unlink()
        code, _, page = self.submit(form, query='?lang=nl')
        self.assertEqual(code, 503)
        self.assertIn('erkenningslogboek is niet beschikbaar', page)
        self.assertFalse(self.journal().exists())
        code, _, page = self.call(path='/?lang=nl')
        self.assertEqual(code, 503)
        self.assertFalse(Forms(page).forms)

    def test_malformed_source_is_unavailable_without_partial_results(self):
        form = self.form()
        source = self.source()
        original = json.loads(source.read_text(encoding='utf-8'))
        for bad in ('{', json.dumps({**original, 'signals': original['signals'] * 2})):
            with self.subTest(bad=bad):
                source.write_text(bad, encoding='utf-8')
                code, _, page = self.call()
                self.assertEqual(code, 503)
                self.assertNotIn('Sample export is delayed', page)
                self.assertEqual(self.submit(form)[0], 503)
                self.assertEqual(self.events(), [])


if __name__ == '__main__':
    unittest.main()
