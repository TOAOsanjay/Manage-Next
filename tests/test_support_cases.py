import base64
import hmac
import json
import shutil
import sqlite3
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from socketserver import UnixStreamServer
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

from account_forms import account_csrf
from auditlog import create_app as audit_app, local_login
from messaging import deliver_local
from support_case_receiver import Receiver
from support_case_register import _context, create_app
from support_cases import SupportCases
from support_intake import create_app as intake_app
from support_retention import create_app as retention_app

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = 'exercise-only'
TEST_KEY = bytes(range(32))


class Forms(HTMLParser):
    def __init__(self, content):
        super().__init__()
        self.forms = {}
        self.current = None
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        if tag == 'form':
            self.current = {}
        if self.current is not None and tag == 'input' and fields.get('type') == 'hidden':
            self.current[fields['name']] = fields['value']

    def handle_endtag(self, tag):
        if tag == 'form' and self.current is not None:
            self.forms[self.current['action']] = self.current
            self.current = None


class LostAcknowledgment(Receiver):
    def handle(self):
        self.wfile = BytesIO()
        super().handle()


class SupportCaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='mn-case-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = {}
        self.apps = {}
        for solution in ('workshop', 'library'):
            root = self.root / solution
            root.mkdir()
            for name in ('support-cases.json', 'support-case-events.json'):
                shutil.copyfile(ROOT / 'examples' / solution / name, root / name)
            self.config[solution] = root / 'support-cases.json'
            self.apps[solution] = create_app(self.config[solution])

    def api(self, path, data=None, *, solution='workshop', lang='en', token='', sign=False,
            now=None, status=200, **headers):
        body = json.dumps(data).encode() if data is not None else b''
        env = {'wsgi.input': BytesIO(body), 'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(body)),
               'REQUEST_METHOD': 'POST' if data is not None else 'GET', 'PATH_INFO': path,
               'QUERY_STRING': 'lang=' + lang, 'HTTP_AUTHORIZATION': 'Bearer ' + token}
        if sign:
            env['HTTP_X_INTAKE_SIGNATURE'] = hmac.digest(TEST_KEY, f'intake:{solution}:'.encode() + body, 'sha256').hex()
        env.update(headers)
        app = intake_app(self.config[solution], TEST_KEY, clock=time.time if now is None else lambda: now)
        response = []
        result = json.loads(b''.join(app(env, lambda s, h: response.extend((int(s[:3]), dict(h))))))
        self.assertIn(response[0], status if isinstance(status, tuple) else (status,), result)
        self.assertEqual(response[1]['Content-Language'], lang)
        self.assertEqual(response[1]['Cache-Control'], 'no-store')
        return result

    def request(self, route='/', *, solution='workshop', role='operator', lang='en', user=None,
                form=None, method=None, app=None):
        url = urlsplit(route)
        user = user or f'{solution}-{role}'
        payload = urlencode(form, doseq=True).encode() if form is not None else b''
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=url.path, QUERY_STRING=url.query or ('lang=nl' if lang == 'nl' else ''),
                   REQUEST_METHOD=method or ('POST' if form is not None else 'GET'),
                   CONTENT_TYPE='application/x-www-form-urlencoded', CONTENT_LENGTH=str(len(payload)))
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        env['wsgi.input'] = BytesIO(payload)
        response = []
        body = b''.join(local_login(app or self.apps[solution], user, PASSWORD)(
            env, lambda status, headers: response.extend((status, dict(headers))))).decode()
        return int(response[0].split()[0]), response[1], body

    def forms(self, route='/', **options):
        status, _, text = self.request(route, **options)
        self.assertEqual(status, 200, text)
        return Forms(text).forms

    def submit(self, route, action, fields, *, form=None, status=303, **options):
        if form is None:
            form = self.forms(route, **options)[action]
        code, headers, body = self.request(route, form={**form, **fields}, **options)
        self.assertEqual(code, status, body)
        return headers['Location'] if status == 303 else body

    def create(self, subject='Private exercise subject', description='Private description', **options):
        return self.submit('/', 'create', dict(subject=subject, description=description), **options)

    def deadline_case(self, profile, **options):
        return self.submit('/', 'create', {'subject': 'Deadline exercise', 'description': 'Synthetic case',
                                           'deadline_profile': profile}, **options)

    def test_deadline_lifecycle_keeps_the_legal_date_fixed(self):
        for solution, lang, waiting, running, paused, passed, resumed in (
                ('workshop', 'en', 'Waiting for customer', 'Running', 'Paused',
                 'Date and time passed', 'Operational clock resumed'),
                ('library', 'nl', 'Wacht op de klant', 'Loopt', 'Gepauzeerd',
                 'Datum en tijd verstreken', 'Operationele klok hervat')):
            with self.subTest(lang=lang):
                now = 1767225600  # 2026-01-01 00:00:00 UTC
                app = create_app(self.config[solution], clock=lambda: now)
                options = dict(solution=solution, lang=lang, app=app)
                detail = self.deadline_case('pausable-v1', **options)
                reason = dict(reason=' <waiting for sample> ', password=PASSWORD)
                workflow = SupportCases(self.config[solution])
                self.submit(detail, 'status', {'state': 'in-progress'}, **options)
                stale_pause = self.forms(detail, **options)['pause-clock']
                self.submit(detail, 'status', {'state': 'waiting-for-customer'}, **options)
                before = workflow.journal.read_bytes()
                page = self.request(detail, role='reader', **options)[2]
                self.assertIn(f'<dd>{waiting}</dd>', page)
                self.assertIn(f'<dd>{running}</dd>', page)
                self.assertIn('2026-01-02 00:00:00 UTC', page)
                self.assertIn('2026-01-04 00:00:00 UTC', page)
                self.assertEqual(workflow.journal.read_bytes(), before)
                failure = self.submit(detail, 'pause-clock', reason, form=stale_pause, status=409, **options)
                self.assertIn('source changed' if lang == 'en' else 'bron is gewijzigd', failure)
                self.assertEqual(workflow.journal.read_bytes(), before)

                ack = self.forms(detail, **options)['acknowledge-deadline']
                self.submit(detail, 'acknowledge-deadline', reason, form=ack, **options)
                self.assertNotIn('acknowledge-deadline', self.forms(detail, **options))
                now += 3600
                pause = self.forms(detail, **options)['pause-clock']
                with ThreadPoolExecutor(max_workers=2) as pool:
                    codes = list(pool.map(lambda _: self.request(detail, form={**pause, **reason}, **options)[0], range(2)))
                self.assertEqual(sorted(codes), [303, 409])
                page = self.request(detail, **options)[2]
                self.assertIn(f'<dd>{paused}</dd>', page)
                self.assertIn('23:00:00', page)
                self.assertIn('2026-01-04 00:00:00 UTC', page)

                now += 72 * 3600
                self.submit(detail, 'status', {'state': 'in-progress'}, **options)
                page = self.request(detail, **options)[2]
                self.assertIn(f'<dd>{paused}</dd>', page)
                self.assertIn('23:00:00', page)
                self.assertIn(passed, page)
                self.submit(detail, 'status', {'state': 'resolved'}, status=409, **options)
                resume = self.forms(detail, **options)['resume-clock']
                self.submit(detail, 'resume-clock', reason, form=resume, **options)
                before = workflow.journal.read_bytes()
                self.submit(detail, 'resume-clock', reason, form=resume, status=409, **options)
                self.assertEqual(workflow.journal.read_bytes(), before)
                page = self.request(detail, **options)[2]
                self.assertIn(f'<dd>{running}</dd>', page)
                self.assertIn('2026-01-05 00:00:00 UTC', page)
                self.assertIn('2026-01-04 00:00:00 UTC', page)
                self.assertIn(resumed, page)
                self.assertIn('&lt;waiting for sample&gt;', page)
                self.assertNotIn('<waiting for sample>', page)
                self.submit(detail, 'status', {'state': 'resolved'}, **options)
                self.assertNotIn('pause-clock', self.forms(detail, **options))

                events = json.loads(workflow.journal.read_text())
                history = [event for event in events if 'reason' in event['data']]
                case_id = urlsplit(detail).path.rsplit('/', 1)[-1]
                self.assertEqual(history, [
                    dict(scope=solution, time=stamp, actor=f'{solution}-operator', action=f'support.{action}:{case_id}',
                         outcome='success', data={'reason': '<waiting for sample>'})
                    for action, stamp in (('acknowledge-deadline', '2026-01-01T00:00:00Z'),
                                          ('pause-clock', '2026-01-01T01:00:00Z'),
                                          ('resume-clock', '2026-01-04T01:00:00Z'))])
                audit_config = workflow.config.parent / 'deadline-audit.json'
                audit_config.write_text(json.dumps(dict(version=1, name='Audit', events=workflow.journal.name,
                                                        readers=[f'{solution}-reader'])))
                code, _, body = self.request('/api/events', solution=solution, lang=lang,
                                              role='reader', app=audit_app(audit_config))
                self.assertEqual(code, 200)
                self.assertIn(f'support.resume-clock:{case_id}', body)
                self.assertNotIn('waiting for sample', body)
                self.assertNotIn(PASSWORD, workflow.journal.read_text())

    def test_deadline_refusals_do_not_change_either_project(self):
        for solution, other, lang, denied, fixed, invalid_reason, auth, duplicate, overdue in (
                ('workshop', 'library', 'en', 'You are not allowed', 'cannot be paused',
                 'Enter a reason', 'current local password', 'already been applied', 'due time has passed'),
                ('library', 'workshop', 'nl', 'Je mag deze handeling', 'kan niet worden gepauzeerd',
                 'Voer voor deze termijnhandeling', 'huidige lokale wachtwoord', 'al uitgevoerd', 'tijdstip is verstreken')):
            with self.subTest(lang=lang):
                now = 1767225600
                signer, verify = account_csrf()
                with patch('support_case_register.account_csrf', return_value=(signer, verify)):
                    app = create_app(self.config[solution], clock=lambda: now)
                options = dict(solution=solution, lang=lang, app=app)
                reason = dict(reason='Synthetic reason', password=PASSWORD)
                case = self.submit('/', 'create', {'subject': 'Fixed', 'description': 'Synthetic',
                                                   'deadline_profile': 'fixed-v1'}, **options)
                pausable = self.submit('/', 'create', {'subject': 'Pausable', 'description': 'Synthetic',
                                                       'deadline_profile': 'pausable-v1'}, **options)
                missing = self.create(**options)
                journal = SupportCases(self.config[solution]).journal
                foreign = SupportCases(self.config[other]).journal
                foreign_before = foreign.read_bytes()

                def authenticated_form(route, action):
                    ident = urlsplit(route).path.rsplit('/', 1)[-1]
                    revision = self.forms(route, **options)['note']['revision']
                    return dict(action=action, revision=revision,
                                token=signer(f'{solution}-operator', _context(ident, action, revision)))

                before = journal.read_bytes()
                self.assertNotIn('pause-clock', self.forms(case, **options))
                self.assertIn(fixed, self.submit(case, 'pause-clock', reason,
                                                 form=authenticated_form(case, 'pause-clock'), status=409, **options))
                self.assertIn('No deadline recorded' if lang == 'en' else 'Geen termijn vastgelegd',
                              self.submit(missing, 'pause-clock', reason,
                                          form=authenticated_form(missing, 'pause-clock'), status=409, **options))
                pause = self.forms(pausable, **options)['pause-clock']
                self.assertEqual(self.request(pausable, user=f'{other}-operator', **options)[0], 403)
                self.assertEqual(self.request(pausable, solution=other, lang=lang)[0], 404)
                for role in ('reader', 'handler', 'sender'):
                    self.assertNotIn('pause-clock', self.forms(pausable, role=role, **options))
                    self.assertIn(denied, self.submit(pausable, 'pause-clock', reason, form=pause,
                                                      role=role, status=403, **options))
                self.assertIn(denied, self.submit(pausable, 'pause-clock', reason | {'token': '0' * 64},
                                                  form=pause, status=403, **options))
                self.assertIn(auth, self.submit(pausable, 'pause-clock', reason | {'password': 'wrong'},
                                                form=pause, status=403, **options))
                for invalid in (' ', 'x' * 241, 'x\x00'):
                    self.assertIn(invalid_reason, self.submit(pausable, 'pause-clock', reason | {'reason': invalid},
                                                              form=pause, status=400, **options))
                now += 86400
                self.assertIn(overdue, self.submit(pausable, 'pause-clock', reason, form=pause, status=409, **options))
                self.assertEqual(journal.read_bytes(), before)
                self.assertEqual(foreign.read_bytes(), foreign_before)
                self.submit(case, 'acknowledge-deadline', reason, **options)
                before = journal.read_bytes()
                self.assertIn(duplicate, self.submit(case, 'acknowledge-deadline', reason, status=409,
                                                     form=authenticated_form(case, 'acknowledge-deadline'), **options))
                config = self.config[solution]
                setup = json.loads(config.read_text())
                setup['operators'][f'{solution}-operator'].remove('deadline')
                config.write_text(json.dumps(setup))
                self.assertIn(denied, self.submit(pausable, 'pause-clock', reason, form=pause, status=403, **options))
                self.assertEqual(journal.read_bytes(), before)

    @contextmanager
    def receiver(self, workflow, handler=Receiver):
        with UnixStreamServer(str(workflow.endpoint), handler) as server:
            server.workflow = workflow
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
            thread.start()
            try:
                yield
            finally:
                server.shutdown()
                thread.join()
        workflow.endpoint.unlink()

    def test_operator_lifecycle_in_both_solutions_and_languages(self):
        for solution, lang, empty, resolved, heading in (
                ('workshop', 'en', 'There are no cases yet.', 'Resolved', 'Related cases'),
                ('library', 'nl', 'Er zijn nog geen zaken.', 'Opgelost', 'Verwante zaken')):
            with self.subTest(solution=solution):
                options = dict(solution=solution, lang=lang)
                self.assertIn(empty, self.request(**options)[2])
                detail = self.create('<script>private subject</script>', 'PRIVATE DESCRIPTION', **options)
                related = self.create('PRIVATE RELATED SUBJECT', **options)
                ident = urlsplit(related).path.rsplit('/', 1)[-1]
                self.assertEqual(urlsplit(detail).query, 'lang=nl' if lang == 'nl' else '')
                self.submit(detail, 'assign', {'assignee': f'{solution}-handler'}, **options)
                self.submit(detail, 'link', {'related': ident}, **options)
                self.submit(detail, 'note', {'note': '<b>PRIVATE NOTE</b>'}, **options)
                self.submit(detail, 'compose', {'text': 'PRIVATE MESSAGE'}, **options)
                for state in ('in-progress', 'resolved', 'in-progress', 'resolved'):
                    self.submit(detail, 'status', {'state': state}, **options)
                queue = self.request(**options)[2]
                self.assertIn(f'href="{detail}"', queue)
                self.assertIn(resolved, queue)
                for secret in ('private subject', 'PRIVATE DESCRIPTION', 'PRIVATE RELATED SUBJECT',
                               'PRIVATE NOTE', 'PRIVATE MESSAGE', f'{solution}-handler'):
                    self.assertNotIn(secret, queue)
                detail_page = self.request(detail, role='reader', **options)[2]
                self.assertIn(f'<html lang="{lang}">', detail_page)
                self.assertIn(heading, detail_page)
                self.assertIn(f'href="{related}"', detail_page)
                self.assertIn('&lt;script&gt;private subject&lt;/script&gt;', detail_page)
                self.assertIn('&lt;b&gt;PRIVATE NOTE&lt;/b&gt;', detail_page)
                self.assertIn('PRIVATE DESCRIPTION', detail_page)
                self.assertIn('PRIVATE MESSAGE', detail_page)
                self.assertNotIn('<script>', detail_page)
                self.assertFalse(Forms(detail_page).forms)
                other = 'library' if solution == 'workshop' else 'workshop'
                self.assertEqual(self.request(detail, solution=other)[0], 404)

    def test_denials_leave_journal_unchanged(self):
        detail = self.create()
        other = self.create('Second Workshop case')
        library = self.create(solution='library')
        workshop = SupportCases(self.config['workshop'])
        baseline = workshop.journal.read_bytes()
        forms = self.forms(detail)
        self.assertEqual(self.request(detail, user='library-operator')[0], 403)
        self.assertEqual(self.request(detail, method='DELETE')[0], 405)
        self.assertEqual(self.request(detail, method='HEAD')[2], '')
        for role in ('reader', 'sender'):
            self.submit(detail, 'note', {'note': 'Denied'}, form=forms['note'], role=role, status=403)
        self.submit(detail, 'compose', {'text': 'Denied'}, form=forms['compose'], role='handler', status=403)
        self.submit(detail, 'note', {'note': 'Denied', 'token': ''}, form=forms['note'], status=403)
        self.submit(detail, 'note', {'note': ['first', 'second']}, form=forms['note'], status=400)
        self.submit(detail, 'note', {'note': 'Denied'}, form={**forms['status'], 'action': 'note'}, status=403)
        self.submit(other, 'note', {'note': 'Denied'}, form=forms['note'], status=403)
        self.submit(detail, 'status', {'state': 'resolved'}, form=forms['status'], status=409)
        self.submit(detail, 'assign', {'assignee': 'library-handler'}, form=forms['assign'], status=409)
        for ident in (urlsplit(detail).path.rsplit('/', 1)[-1], urlsplit(library).path.rsplit('/', 1)[-1]):
            self.submit(detail, 'link', {'related': ident}, form=forms['link'], status=409)
        self.assertEqual(workshop.journal.read_bytes(), baseline)
        self.submit(detail, 'status', {'state': 'in-progress'})
        self.submit(detail, 'note', {'note': 'Stale'}, form=forms['note'], status=409)
        self.assertNotIn('Stale', self.request(detail)[2])
        old_queue = self.forms()['create']
        self.submit('/', 'create', {'subject': 'Once', 'description': 'Only once'}, form=old_queue)
        self.submit('/', 'create', {'subject': 'Once', 'description': 'Only once'}, form=old_queue, status=409)

    def test_source_absent_corrupt_and_wrong_scope_are_not_empty(self):
        self.create(solution='library')
        workshop = SupportCases(self.config['workshop'])
        library = SupportCases(self.config['library'])
        form = self.forms()['create']
        workshop.journal.unlink()
        self.assertEqual(self.request()[0], 503)
        self.submit('/', 'create', {'subject': 'Blocked', 'description': 'Unavailable'}, form=form, status=503)
        self.assertFalse(workshop.journal.exists())
        for content in ('{unexpected', library.journal.read_text(), '[{"scope": "workshop"}]'):
            workshop.journal.write_text(content)
            status, _, page = self.request()
            self.assertEqual(status, 503)
            self.assertNotIn('There are no cases yet.', page)
            self.assertFalse(Forms(page).forms)
        self.assertEqual(self.request(solution='library')[0], 200)
        workshop.journal.write_text('[]')
        self.assertIn('There are no cases yet.', self.request()[2])

    def test_delivery_attempts_and_lost_acknowledgment_are_audited(self):
        detail = self.create(solution='library', lang='nl')
        operators = dict(solution='library', lang='nl', role='sender')
        self.submit(detail, 'compose', {'text': 'Fictief privébericht'}, **operators)
        form = self.forms(detail, **operators)['send']
        self.submit(detail, 'send', {'password': 'wrong'}, form=form, status=403, **operators)
        workflow = SupportCases(self.config['library'])
        self.assertFalse(workflow.outbox.exists())
        self.assertNotIn('support.attempt:', workflow.journal.read_text())
        self.submit(detail, 'send', {'password': PASSWORD}, form=form, **operators)
        self.assertIn('Ontvangst niet bevestigd.', self.request(detail, **operators)[2])
        with self.receiver(workflow, LostAcknowledgment):
            self.submit(detail, 'send', {'password': PASSWORD}, **operators)
        self.assertIn('Ontvangst niet bevestigd.', self.request(detail, **operators)[2])
        retry = self.forms(detail, **operators)['send']
        with self.receiver(workflow):
            self.submit(detail, 'send', {'password': PASSWORD}, form=retry, **operators)
            with self.assertRaises(ValueError):
                deliver_local(workflow.config, workflow.endpoint.name,
                              dict(version=1, kind='support-message', scope='workshop', case='a' * 32,
                                   destination=workflow.destination, text='Wrong scope', idempotency_key='b' * 64))
        self.assertIn('Ontvangen door de lokale ontvanger', self.request(detail, **operators)[2])
        self.assertNotIn('send', self.forms(detail, **operators))
        self.submit(detail, 'send', {'password': PASSWORD}, form=retry, status=409, **operators)
        with closing(sqlite3.connect(workflow.outbox)) as db:
            payload, = db.execute('SELECT payload FROM messages').fetchall()
        recorded = json.loads(payload[0])
        self.assertEqual(recorded['text'], 'Fictief privébericht')
        self.assertEqual(recorded['scope'], 'library')
        events = json.loads(workflow.journal.read_text())
        self.assertEqual([(row['action'].split(':')[0], row['outcome']) for row in events], [
            ('support.create', 'success'), ('support.compose', 'success'),
            ('support.attempt', 'success'), ('support.delivery', 'failed'),
            ('support.attempt', 'success'), ('support.delivery', 'failed'),
            ('support.attempt', 'success'), ('support.delivery', 'success')])
        self.assertNotIn(PASSWORD, workflow.journal.read_text())
        audit_config = workflow.config.parent / 'audit.json'
        audit_config.write_text(json.dumps(dict(version=1, name='Audit', events=workflow.journal.name,
                                               readers=['library-reader'])))
        code, _, body = self.request('/api/events', solution='library', role='reader', app=audit_app(audit_config))
        self.assertEqual(code, 200)
        self.assertNotIn('Fictief privébericht', body)
        self.assertEqual({row['outcome'] for row in json.loads(body)}, {'success', 'failed'})

    def test_signed_intake_authenticates_scope_and_deduplicates_concurrent_retries(self):
        data = dict(request='1' * 64, subject='Synthetic intake', description='A local exercise')
        signature = hmac.digest(TEST_KEY, b'intake:workshop:' + json.dumps(data).encode(), 'sha256').hex()
        self.api('/intake', data, status=403, REMOTE_USER='workshop-operator')
        self.api('/intake', {**data, 'description': 'Changed'}, HTTP_X_INTAKE_SIGNATURE=signature, status=403)
        self.api('/intake', data, solution='library', HTTP_X_INTAKE_SIGNATURE=signature, status=403)
        workflow = SupportCases(self.config['workshop'])
        self.assertEqual(workflow.load(), ([], {}))
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: self.api('/intake', data, sign=True, status=(200, 201)), range(2)))
        self.assertEqual(replies[0], replies[1])
        self.api('/intake', {**data, 'subject': 'Other'}, sign=True, status=409)
        self.assertEqual(len(workflow.load()[0]), 1)
        for secret in (signature, data['request'], replies[0]['token']):
            self.assertNotIn(secret, workflow.journal.read_text())

    def test_contact_budget_survives_restart_and_counts_bad_input_and_replays(self):
        data = dict(request='2' * 64, subject='Contact', description='Test')
        first = self.api('/contact', data, status=201, now=100)
        self.api('/contact', {**data, 'note': 'not permitted'}, status=400, now=110)
        self.assertEqual(first, self.api('/contact', data, now=120))
        second = {**data, 'request': '3' * 64}
        denied = self.api('/contact', second, status=429, now=159, lang='nl', HTTP_X_FORWARDED_FOR='synthetic')
        self.assertIn('Te veel contactpogingen', denied['message'])
        self.api('/contact', second, solution='library', status=201, now=159)
        self.assertEqual(len(SupportCases(self.config['workshop']).load()[1]), 1)
        self.api('/contact', second, status=201, now=160)

    def test_token_is_case_scoped_expires_and_cannot_restore_revoked_access(self):
        data = dict(request='4' * 64, subject='Scoped', description='Private example')
        receipt = self.api('/intake', data, sign=True, status=201)
        other = self.api('/intake', {**data, 'request': '5' * 64}, sign=True, status=201)
        route = '/conversation/' + receipt['case']
        msg = dict(request='a' * 32, text='Example')
        for submission in (None, msg):
            denied = self.api(route, submission, token=other['token'], status=403)
            self.assertEqual(denied, self.api(route, submission, token=receipt['token'], solution='library', status=403))
            self.assertEqual(denied, self.api(route, submission, status=403))
            self.assertEqual(denied, self.api(route, submission, token=receipt['token'], now=receipt['expires'], status=403))
        self.assertEqual(self.api(route, token=receipt['token'], now=receipt['expires'] - 1)['subject'], 'Scoped')
        self.api('/intake', data, sign=True, now=receipt['expires'], status=403)
        detail = '/cases/' + receipt['case']
        self.api(detail, token=receipt['token'], status=404)
        self.assertEqual(self.request(detail, user='requester')[0], 403)
        self.submit(detail, 'revoke', {}, form=self.forms(detail)['revoke'], role='sender', status=403)
        self.submit(detail, 'revoke', {}, role='handler')
        self.api(route, token=receipt['token'], status=403)
        self.api(route, msg, token=receipt['token'], status=403)
        self.api('/intake', data, sign=True, status=403)
        self.assertEqual(self.api('/conversation/' + other['case'], token=other['token'])['messages'], [])

    def test_requester_conversation_is_allowlisted_in_both_languages(self):
        for solution, lang, received, posted, closed, unmeasured, failed, accepted in (
                ('workshop', 'en', 'Request received', 'Message added', 'Resolved', 'No delivery observed',
                 'Acceptance unconfirmed', 'Accepted by local receiver'),
                ('library', 'nl', 'Verzoek ontvangen', 'Bericht toegevoegd', 'Opgelost', 'Geen bezorging waargenomen',
                 'Ontvangst niet bevestigd', 'Ontvangen door de lokale ontvanger')):
            with self.subTest(solution=solution):
                opts = dict(solution=solution, lang=lang)
                workflow = SupportCases(self.config[solution])
                with self.receiver(workflow):
                    self.assertIn(unmeasured, self.request(**opts)[2])
                receipt = self.api('/contact', dict(request='6' * 64, subject='Test', description='Intake'),
                                   status=201, **opts)
                self.assertIn(received, receipt['message'])
                route = '/conversation/' + receipt['case']
                access = dict(token=receipt['token'], **opts)
                detail = '/cases/' + receipt['case']
                msg = dict(request='a' * 32, text='Question?')
                self.assertIn(posted, self.api(route, msg, status=201, **access)['message'])
                self.api(route, msg, **access)
                self.api(route, {**msg, 'text': 'Different'}, status=409, **access)
                self.api(route, {**msg, 'state': 'resolved'}, status=400, **access)
                self.assertIn('Question?', self.request(detail, **opts)[2])
                self.submit(detail, 'note', {'note': 'Private note'}, **opts)
                self.submit(detail, 'compose', {'text': 'Receiver only'}, **opts)
                with self.receiver(workflow):
                    self.submit(detail, 'send', {'password': PASSWORD}, **opts)
                self.submit(detail, 'reply', {'text': 'Answer'}, **opts)
                self.submit(detail, 'send', {'password': PASSWORD}, **opts)
                self.assertIn(failed, self.request(**opts)[2])
                baseline = dict(subject='Test', description='Intake', read_only=False, state='Open',
                                messages=[dict(sender='requester', text='Question?')])
                self.assertEqual(self.api(route, **access), baseline)
                with self.receiver(workflow, LostAcknowledgment):
                    self.submit(detail, 'send', {'password': PASSWORD}, **opts)
                self.assertEqual(self.api(route, **access), baseline)
                with self.receiver(workflow):
                    self.submit(detail, 'send', {'password': PASSWORD}, **opts)
                with closing(sqlite3.connect(workflow.outbox)) as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone(), (2,))
                self.assertIn(accepted, self.request(**opts)[2])
                baseline['messages'].append(dict(sender='support', text='Answer'))
                self.assertEqual(self.api(route, **access), baseline)
                self.submit(detail, 'reply', {'text': 'Unsent'}, **opts)
                for state in ('in-progress', 'resolved'):
                    self.submit(detail, 'status', {'state': state}, **opts)
                self.api(route, {**msg, 'request': 'b' * 32}, status=409, **access)
                for action in ('reply', 'send'):
                    self.assertNotIn(action, self.forms(detail, **opts))
                self.assertEqual(self.api(route, **access), {**baseline, 'read_only': True, 'state': closed})

    def retention(self, app, path, body, actor, lang, status):
        raw = json.dumps(body).encode()
        env = dict(PATH_INFO=path, REQUEST_METHOD='POST', QUERY_STRING='lang=' + lang,
                   REMOTE_USER=actor, CONTENT_TYPE='application/json', CONTENT_LENGTH=str(len(raw)))
        env['wsgi.input'] = BytesIO(raw)
        response = []
        result = json.loads(b''.join(app(env, lambda s, h: response.extend((int(s[:3]), dict(h))))))
        self.assertEqual((response[0], response[1]['Content-Language']), (status, lang), result)
        return result

    def test_retention_selects_only_confirmed_closed_cases_and_cleans_related_data(self):
        for solution, lang, days, preview_text, complete, denied in (
                ('workshop', 'en', 1, 'No case data', 'Retention complete', 'explicit synthetic'),
                ('library', 'nl', 7, 'geen zaakgegevens', 'bewaarbeleid is toegepast', 'expliciet bewaarbeleid')):
            with self.subTest(solution=solution):
                opts = dict(solution=solution, lang=lang)
                config = self.config[solution]
                other = SupportCases(self.config['library' if solution == 'workshop' else 'workshop'])
                other_before = other.journal.read_bytes()
                w = SupportCases(config)
                actor = solution + '-operator'
                cfg = json.loads(config.read_text())
                cfg['operators'][actor].append('retention')
                config.write_text(json.dumps(cfg))
                now = 2_000_000_000
                cutoff = now - days * 86400
                app = retention_app(config, clock=lambda: now)

                def preview(limit=1, status=200, user=actor):
                    return self.retention(app, '/preview', dict(limit=limit), user, lang, status)

                def apply(batch, status=200, user=actor):
                    return self.retention(app, '/apply', dict(confirm=batch), user, lang, status)

                self.assertIn(denied, preview(status=409)['message'])
                preview(user=solution + '-handler', status=403)
                for limit in (True, 0, 101):
                    preview(limit, status=400)
                apply('a' * 32, status=409)
                data = dict(request='1' * 64, subject='Erase this subject', description='Erase this body')
                receipt = self.api('/intake', data, sign=True, status=201, **opts)
                key = receipt['case']
                route = '/cases/' + key
                self.api('/conversation/' + key, dict(request='a' * 32, text='Erase this question'),
                         token=receipt['token'], status=201, **opts)
                self.submit(route, 'reply', dict(text='Erase this reply'), **opts)
                with self.receiver(w, LostAcknowledgment):
                    self.submit(route, 'send', {'password': PASSWORD}, **opts)
                def create(subject):
                    return urlsplit(self.create(subject, **opts)).path.rsplit('/', 1)[1]

                held, opened, second, fresh, reopened = map(create, ('Held', 'Open', 'Second', 'Fresh', 'Resumed'))
                self.submit('/cases/' + held, 'compose', dict(text='Keep this delivery'), **opts)
                with self.receiver(w):
                    self.submit('/cases/' + held, 'send', {'password': PASSWORD}, **opts)
                self.submit('/cases/' + opened, 'link', dict(related=key), **opts)
                events, cases = w.load()
                for target, closed in ((key, cutoff - 1), (held, cutoff - 2), (second, cutoff),
                                       (fresh, cutoff + 1), (reopened, cutoff - 3)):
                    for state in ('in-progress', 'resolved'):
                        w._record(events, cases, target, actor, 'status', dict(state=state), now=closed)
                w._record(events, cases, reopened, actor, 'status', dict(state='in-progress'), now=cutoff)
                survivors = {k: cases[k].history for k in (held, opened, second, fresh, reopened)}
                policy = dict(scope=solution, approval='synthetic-test-only', days=days, holds=[held])
                for invalid in ({**policy, 'scope': other.scope}, {**policy, 'approval': 'production'},
                                {**policy, 'days': False}, {**policy, 'holds': None}):
                    config.write_text(json.dumps({**cfg, 'retention': invalid}))
                    preview(status=409)
                cfg['retention'] = policy
                config.write_text(json.dumps(cfg))
                plan = preview()
                self.assertEqual(plan['cases'], [key])
                self.assertIn(preview_text, plan['message'])
                self.assertEqual(w.load()[1], cases)
                batch = plan['preview']
                apply(batch, status=403, user=solution + '-reader')
                cfg['operators'][solution + '-sender'].append('retention')
                config.write_text(json.dumps(cfg))
                apply(batch, status=409, user=solution + '-sender')
                policy['holds'].append(key)
                config.write_text(json.dumps(cfg))
                apply(batch, status=409)
                self.assertEqual(preview()['cases'], [second])
                policy['holds'].remove(key)
                config.write_text(json.dumps(cfg))
                apply(batch, status=409)
                batch = preview()['preview']
                with self.receiver(w):
                    apply(batch, status=409)
                self.assertEqual(w.load()[1], cases)
                with closing(sqlite3.connect(w.outbox)) as db:
                    self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], 2)
                self.assertIn(complete, apply(batch)['message'])
                archived, remaining = w.load()
                self.assertEqual({k: c.history for k, c in remaining.items()}, survivors)
                self.assertEqual(remaining[held].messages, cases[held].messages)
                self.assertFalse(remaining[opened].related)
                self.assertEqual(self.request('/cases/' + opened, **opts)[0], 200)
                self.assertEqual(self.request(route, **opts)[0], 404)
                self.api('/conversation/' + key, token=receipt['token'], status=403, **opts)
                self.api('/intake', data, sign=True, status=403, **opts)
                for secret in ('Erase this', cases[key].capability_hash):
                    self.assertNotIn(secret, w.journal.read_text())
                with closing(sqlite3.connect(w.outbox)) as db:
                    self.assertEqual([json.loads(r[0])['case'] for r in db.execute('SELECT payload FROM messages')],
                                     [held])
                self.assertEqual([e['action'].split(':')[0] for e in archived
                                  if e['action'].endswith(':' + batch)], ['support.preview', 'support.purge',
                                                                          'support.purged'])
                self.assertEqual(apply(batch)['cases'], [key])
                self.assertEqual(w.load()[0], archived)
                next_plan = preview()
                self.assertEqual(next_plan['cases'], [second])
                apply(next_plan['preview'])
                self.assertEqual(preview()['cases'], [])
                self.assertEqual(other.journal.read_bytes(), other_before)

    def test_retention_reopen_invalidates_preview_and_interrupted_cleanup_resumes(self):
        config = self.config['workshop']
        w = SupportCases(config)
        actor = 'workshop-operator'
        cfg = json.loads(config.read_text())
        cfg['operators'][actor].append('retention')
        cfg['retention'] = dict(scope=w.scope, approval='synthetic-test-only', days=1, holds=[])
        config.write_text(json.dumps(cfg))
        app = retention_app(config, clock=lambda: 2_000_000_000)
        route = self.create()
        key = route.rsplit('/', 1)[1]
        self.submit(route, 'compose', dict(text='Local copy'))
        with self.receiver(w):
            self.submit(route, 'send', {'password': PASSWORD})
        def transition(state):
            events, cases = w.load()
            w._record(events, cases, key, actor, 'status', dict(state=state), now=1_900_000_000)
        def call(route, status=200, **body):
            return self.retention(app, route, body, actor, 'en', status)
        transition('in-progress')
        transition('resolved')
        batch = call('/preview', limit=10)['preview']
        transition('in-progress')
        call('/apply', 409, confirm=batch)
        transition('resolved')
        batch = call('/preview', limit=10)['preview']
        with closing(sqlite3.connect(w.outbox)) as db:
            db.execute('BEGIN IMMEDIATE')
            call('/apply', 503, confirm=batch)
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], 1)
            call('/preview', 409, limit=1)
        self.assertNotIn(key, w.load()[1])
        self.assertEqual(call('/apply', confirm=batch)['cases'], [key])
        with closing(sqlite3.connect(w.outbox)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
