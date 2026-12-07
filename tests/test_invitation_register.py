import base64
import json
import os
import pwd
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from socketserver import UnixStreamServer
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

from auditlog import local_login
from invitation_register import create_app
from invitations import MESSAGES
from reminder_receiver import Receiver


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
PASSWORD = 'synthetic-only'


class LostAcknowledgment(Receiver):
    def handle(self):
        # The real receiver commits normally, but the client never receives OK.
        original = self.wfile
        self.wfile = BytesIO()
        try:
            super().handle()
        finally:
            self.wfile = original


class InvitationRegisterTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.copies = {}
        for name in ('workshop', 'library'):
            folder = Path(temporary.name) / name
            folder.mkdir()
            for filename in ('invitations.json', 'invitation-register.json', 'reminder-journal.json'):
                shutil.copyfile(ROOT / 'examples' / name / filename, folder / filename)
            self.copies[name] = folder / 'invitation-register.json'
            self.configure(name, scheduler_user=ACCOUNT)

    def configure(self, name, **options):
        config = self.copies[name]
        config.write_text(json.dumps({**json.loads(config.read_text()), **options}), encoding='utf-8')

    def call(self, app, name, *, role='operator', method='GET', form=None, lang='en'):
        env = {}
        setup_testing_defaults(env)
        raw = urlencode(form or {}).encode('ascii')
        env.update(PATH_INFO='/', REQUEST_METHOD=method, QUERY_STRING=f'lang={lang}',
                   CONTENT_TYPE='application/x-www-form-urlencoded', CONTENT_LENGTH=str(len(raw)))
        env['wsgi.input'] = BytesIO(raw)
        status = []
        user = f'{name}-{role}'
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        response = local_login(app, user, PASSWORD, catalog=MESSAGES)
        body = b''.join(response(env, lambda code, headers: status.extend((code, dict(headers))))).decode()
        return int(status[0].split()[0]), status[1], body

    def form(self, app, name, lang='en'):
        class HiddenFields(HTMLParser):
            def __init__(self):
                super().__init__()
                self.fields = {}

            def handle_starttag(self, tag, attrs):
                inputs = dict(attrs)
                if tag == 'input' and inputs.get('type') == 'hidden':
                    self.fields[inputs['name']] = inputs['value']

        status, _, text = self.call(app, name, lang=lang)
        self.assertEqual(status, 200)
        parser = HiddenFields()
        parser.feed(text)
        return {**parser.fields, 'confirm': 'yes', 'password': PASSWORD}

    def decide(self, app, name, lang, form=None, **options):
        if form is None:
            form = self.form(app, name, lang)
        return self.call(app, name, lang=lang, method='POST', form=form, **options)

    def run_job(self, name, as_of='2026-07-05', *, lang='en', code=0):
        outcome = subprocess.run([sys.executable, ROOT / 'invitations.py', self.copies[name], '--as-of', as_of],
                                 env={**os.environ, 'INVITATIONS_LANG': lang}, capture_output=True, text=True, timeout=5)
        self.assertEqual(outcome.returncode, code, outcome.stderr)
        return outcome.stdout.strip() if code == 0 else outcome.stderr.strip()

    def events(self, name):
        return json.loads(self.copies[name].with_name('reminder-journal.json').read_text())

    @contextmanager
    def receiver(self, name, handler=Receiver):
        endpoint = self.copies[name].with_name('reminders.sock')
        with UnixStreamServer(os.fspath(endpoint), handler) as server:
            server.database = endpoint.with_suffix('.sqlite3')
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
            thread.start()
            try:
                yield
            finally:
                server.shutdown()
                thread.join()
                endpoint.unlink()

    def messages(self, name):
        database = self.copies[name].with_name('reminders.sqlite3')
        if not database.exists():
            return []
        with closing(sqlite3.connect(database)) as connection:
            return [json.loads(row[0]) for row in connection.execute('SELECT message FROM reminders ORDER BY key')]

    def test_operator_access_confirmation_and_audit(self):
        name = 'workshop'
        app = create_app(self.copies[name])
        self.assertEqual(self.call(app, name, role='visitor')[0], 403)
        self.assertNotIn('Pause reminders', self.call(app, name, role='reader')[2])
        self.assertIn('Reminders active', self.call(app, name, role='reader')[2])
        form = self.form(app, name)
        self.assertEqual(self.decide(app, name, 'en', form, role='reader')[0], 403)
        for change, code in (({'token': 'a' * 64}, 403), ({'action': 'resume'}, 403),
                             ({'password': 'wrong'}, 403), ({'confirm': ''}, 400)):
            self.assertEqual(self.decide(app, name, 'en', {**form, **change})[0], code)
        self.assertEqual(self.events(name), [])
        self.assertEqual(self.decide(app, name, 'en', form)[0], 303)
        self.assertEqual(self.decide(app, name, 'en', form)[0], 409)
        self.assertIn('Herinneringen gepauzeerd', self.call(app, name, lang='nl')[2])
        code, headers, _ = self.decide(app, name, 'nl')
        self.assertEqual((code, headers['Location']), (303, '/?lang=nl'))
        self.assertEqual(self.decide(app, name, 'en', form)[0], 409)
        events = self.events(name)
        self.assertEqual([(e['actor'], e['action'], e['outcome']) for e in events],
                         [('workshop-operator', 'reminders.pause', 'success'),
                          ('workshop-operator', 'reminders.resume', 'success')])
        for event in events:
            self.assertRegex(event['time'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$')
            self.assertNotIn(PASSWORD, json.dumps(event))

    def test_two_independent_schedules_pause_resume_and_no_duplicate(self):
        for name, lang, label, first_date, key in (
                ('workshop', 'en', 'Workbench demonstration', '2026-07-03', 'workbench-demo/first-check'),
                ('library', 'nl', 'Demo: kaarten ophalen', '2026-07-05', 'map-demo/collection-check')):
            with self.subTest(solution=name), self.receiver(name):
                app = create_app(self.copies[name])
                rendered = self.call(app, name, lang=lang)[2]
                self.assertIn(label, rendered)
                self.assertIn(f'datetime="{first_date}"', rendered)
                self.assertIn(MESSAGES[lang]['not_eligible'], rendered)
                self.assertEqual(self.run_job(name, '2026-07-02', lang=lang), MESSAGES[lang]['nothing_due'])
                self.assertEqual(self.decide(app, name, lang)[0], 303)
                self.assertEqual(self.run_job(name, lang=lang), MESSAGES[lang]['paused'])
                self.assertEqual(self.messages(name), [])
                self.assertEqual(self.decide(app, name, lang)[0], 303)
                self.assertEqual(self.messages(name), [])
                self.assertEqual(self.run_job(name, lang=lang), MESSAGES[lang]['delivery_accepted'])
                self.assertEqual(self.run_job(name, lang=lang), MESSAGES[lang]['nothing_due'])
                self.assertEqual([(row['idempotency_key'], row['due_on']) for row in self.messages(name)], [(key, first_date)])
                rendered = self.call(app, name, lang=lang)[2]
                if name == 'workshop':
                    self.assertIn('datetime="2026-07-08"', rendered)
                else:
                    self.assertIn(MESSAGES[lang]['all_accepted'], rendered)

    def test_resumption_rechecks_eligibility_and_overlapping_passes_only_accept_once(self):
        name = 'workshop'
        config = self.copies[name]
        app = create_app(config)
        with self.receiver(name):
            self.assertEqual(self.decide(app, name, 'en')[0], 303)
            source = config.with_name('invitations.json')
            invitations = json.loads(source.read_text())
            invitations['workbench-demo']['status'] = 'confirmed'
            invitations['tools-demo']['status'] = 'awaiting'
            source.write_text(json.dumps(invitations))
            self.assertEqual(self.decide(app, name, 'en')[0], 303)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(self.run_job, (name, name)))
            self.assertCountEqual(results, [MESSAGES['en']['delivery_accepted'], MESSAGES['en']['nothing_due']])
            self.assertEqual([row['idempotency_key'] for row in self.messages(name)], ['tools-demo/first-check'])
            self.assertEqual([row['action'] for row in self.events(name)],
                             ['reminders.pause', 'reminders.resume', 'reminders.dispatch:tools-demo/first-check'])

    def test_upstream_loss_and_recovery_with_same_message_key(self):
        name = 'workshop'
        app = create_app(self.copies[name])
        self.assertEqual(self.run_job(name, code=1), MESSAGES['en']['delivery_unavailable'])
        with self.receiver(name, LostAcknowledgment):
            self.assertEqual(self.run_job(name, code=1), MESSAGES['en']['delivery_unavailable'])
        self.assertIn(MESSAGES['en']['delivery_unavailable'], self.call(app, name)[2])
        first = self.messages(name)
        self.assertEqual([row['idempotency_key'] for row in first], ['workbench-demo/first-check'])
        with self.receiver(name):
            self.assertEqual(self.run_job(name), MESSAGES['en']['delivery_accepted'])
            self.assertEqual(self.messages(name), first)
            self.assertEqual(self.run_job(name, '2026-07-08'), MESSAGES['en']['delivery_accepted'])
        self.assertEqual({row['idempotency_key'] for row in self.messages(name)},
                         {'workbench-demo/first-check', 'workbench-demo/final-check'})
        self.assertEqual([event['outcome'] for event in self.events(name)], ['failed', 'failed', 'success', 'success'])

    def test_missing_corrupt_unmeasured_and_known_empty_are_distinct(self):
        name = 'library'
        config = self.copies[name]
        source = config.with_name('invitations.json')
        app = create_app(config)
        m = MESSAGES['nl']
        with self.receiver(name):
            for payload, expected, status, code in ((None, 'source_unavailable', 503, 1),
                    ('{"broken":', 'source_unavailable', 503, 1), ('null', 'source_unmeasured', 200, 1),
                    ('{}', 'empty', 200, 0)):
                if payload is None:
                    source.unlink()
                else:
                    source.write_text(payload)
                observed, _, text = self.call(app, name, lang='nl')
                self.assertEqual(observed, status)
                self.assertIn(m[expected], text)
                self.assertIn(m['delivery_unmeasured'], text)
                self.assertNotIn('<table>', text)
                self.run_job(name, lang='nl', code=code)
            form = self.form(app, name, 'nl')
            config.with_name('reminder-journal.json').unlink()
            self.assertEqual(self.decide(app, name, 'nl', form)[0], 503)
            status, _, text = self.call(app, name, lang='nl')
            self.assertEqual(status, 503)
            self.assertIn(m['journal_unavailable'], text)
            self.assertNotIn('<form', text)
            self.assertEqual(self.run_job(name, lang='nl', code=1), m['sources_unavailable'])
            self.assertEqual(self.messages(name), [])

    def test_scheduler_uses_os_identity_and_never_uses_an_external_socket(self):
        name = 'library'
        self.configure(name, scheduler_user=ACCOUNT + '-unauthorized')
        with self.receiver(name):
            self.assertEqual(self.run_job(name, code=1), MESSAGES['en']['scheduler_denied'])
            self.assertEqual(self.messages(name), [])
        self.configure(name, scheduler_user=ACCOUNT)
        external = self.copies['workshop'].with_name('reminders.sock')
        self.copies[name].with_name('reminders.sock').symlink_to(external)
        with socket.socket(socket.AF_UNIX) as server:
            server.bind(os.fspath(external))
            server.listen()
            server.settimeout(.05)
            self.assertEqual(self.run_job(name, code=2), MESSAGES['en']['scheduler_config'])
            with self.assertRaises(TimeoutError):
                server.accept()


if __name__ == '__main__':
    unittest.main()
