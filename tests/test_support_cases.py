import base64
import json
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from socketserver import UnixStreamServer
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

from auditlog import create_app as audit_app, local_login
from messaging import deliver_local
from support_case_receiver import Receiver
from support_case_register import create_app
from support_cases import SupportCases

ROOT = Path(__file__).resolve().parents[1]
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


if __name__ == '__main__':
    unittest.main()
