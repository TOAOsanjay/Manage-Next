import base64
import json
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from socketserver import UnixStreamServer
from unittest.mock import patch
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

from auditlog import local_login
from incident_receiver import Receiver
from incident_register import create_app
from snapshot import write_snapshot

ROOT = Path(__file__).resolve().parents[1]
KEY = 'sample-export'
DETAIL = f'/incidents/{KEY}'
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
        # Commit through the real receiver but drop its acknowledgment.
        self.wfile = BytesIO()
        super().handle()


class IncidentTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='mn-inc-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = datetime(2026, 7, 1, 11, tzinfo=timezone.utc)
        self.apps = {}
        for solution in ('workshop', 'library'):
            root = self.root / solution
            root.mkdir()
            for path in (ROOT / 'examples' / solution).glob('incident-*.json'):
                shutil.copyfile(path, root / path.name)
            self.apps[solution] = create_app(root / 'incident-register.json', clock=lambda: self.now)

    def call(self, solution, route=DETAIL, *, lang='en', role='operator', method='GET', form=None, user=None):
        if lang == 'nl':
            route += ('&' if '?' in route else '?') + 'lang=nl'
        url = urlsplit(route)
        user = user or f'{solution}-{role}'
        body = urlencode(form or {}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=url.path, QUERY_STRING=url.query, REQUEST_METHOD=method,
                   CONTENT_TYPE='application/x-www-form-urlencoded', CONTENT_LENGTH=str(len(body)))
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        env['wsgi.input'] = BytesIO(body)
        response = []
        app = local_login(self.apps[solution], user, PASSWORD)
        page = b''.join(app(env, lambda status, headers: response.extend((status, dict(headers))))).decode()
        return int(response[0].split()[0]), response[1], page

    def forms(self, solution, route=DETAIL, **options):
        status, _, text = self.call(solution, route, **options)
        self.assertEqual(status, 200, text)
        return Forms(text).forms

    def post(self, solution, action, *, role='operator', lang='en', form=None, status=303, **fields):
        route = '/' if action == 'create' else DETAIL
        if form is None:
            form = self.forms(solution, route, role=role, lang=lang)[action]
        code, headers, body = self.call(solution, route, lang=lang, role=role, method='POST', form={**form, **fields})
        self.assertEqual(code, status, body)
        if status == 303:
            self.assertEqual(headers['Location'], DETAIL + ('?lang=nl' if lang == 'nl' else ''))
        return body

    def create(self, solution, lang='en'):
        self.post(solution, 'create', lang=lang, role='responder', id=KEY,
                  title='Oefenexport' if lang == 'nl' else 'Exercise export', note='Synthetic run')

    def draft(self, solution, lang='en'):
        self.create(solution, lang)
        self.post(solution, 'flag', lang=lang, role='responder', note='Possible synthetic exposure')
        self.post(solution, 'draft', lang=lang, role='responder', en='Synthetic notice', nl='Fictief bericht')

    def journal(self, solution):
        return self.root / solution / 'incident-events.json'

    def events(self, solution):
        return json.loads(self.journal(solution).read_text())

    def source(self, solution):
        return self.root / solution / 'incident-audience.json'

    @contextmanager
    def receiver(self, solution, party, handler=Receiver):
        root = self.root / solution
        config = json.loads((root / 'incident-register.json').read_text())
        row = config['parties'][party]
        path = root / row['socket']
        with UnixStreamServer(str(path), handler) as server:
            server.recipient = (solution, party, row['lang'])
            server.database = path.with_name(path.name + '.sqlite3')
            thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
            thread.start()
            try:
                yield server.database
            finally:
                server.shutdown()
                thread.join()
                path.unlink()

    def outbox(self, database):
        with closing(sqlite3.connect(database)) as conn:
            return [json.loads(message) for message, in conn.execute('SELECT message FROM notices')]

    def test_preview_get_head_and_explicit_transitions(self):
        for solution, lang, state, first in (('workshop', 'en', 'Resolved', 'Exercise export'),
                                             ('library', 'nl', 'Opgelost', 'Oefenexport')):
            with self.subTest(lang=lang):
                self.create(solution, lang)
                code, _, index = self.call(solution, '/', lang=lang)
                self.assertIn(first, index)
                self.assertIn(f'href="{DETAIL}', index)
                before = self.events(solution)
                for method, route in (('GET', DETAIL), ('HEAD', DETAIL), ('GET', DETAIL + '?action=acknowledge')):
                    code, _, body = self.call(solution, route, method=method, lang=lang)
                    self.assertEqual(code, 400 if '?' in route else 200)
                    if method == 'HEAD':
                        self.assertEqual(body, '')
                    self.assertEqual(self.events(solution), before)
                acknowledge = self.forms(solution, lang=lang, role='responder')['acknowledge']
                self.post(solution, 'acknowledge', lang=lang, role='responder', note='Preview is not a response')
                self.post(solution, 'acknowledge', lang=lang, role='responder', form=acknowledge,
                          status=409, note='Replay')
                self.post(solution, 'note', lang=lang, role='responder', note='Observed <sample>')
                self.post(solution, 'investigate', lang=lang, role='responder', note='Check fixture')
                self.post(solution, 'resolve', lang=lang, role='responder', note='Exercise done')
                _, _, detail = self.call(solution, lang=lang)
                self.assertIn(f'<strong>{state}</strong>', detail)
                self.assertIn('Observed &lt;sample&gt;', detail)
                self.assertEqual([row['action'] for row in self.events(solution)],
                                 [f'incidents.{action}:{KEY}' for action in
                                  ('create', 'acknowledge', 'note', 'investigate', 'resolve')])
                self.assertEqual(self.events(solution)[1]['actor'], f'{solution}-responder')

    def test_scope_role_csrf_and_action_binding(self):
        self.draft('workshop')
        self.assertEqual(self.call('library', user='workshop-operator')[0], 403)
        self.assertEqual(self.call('library')[0], 404)
        self.assertEqual(self.forms('workshop', role='reader'), {})
        responder = self.forms('workshop', role='responder')
        self.assertNotIn('review', responder)
        self.assertNotIn('send', self.forms('workshop', role='sender'))
        reviewer = self.forms('workshop', role='reviewer')['review']
        before = self.events('workshop')
        self.post('workshop', 'review', role='responder', form=reviewer, status=403)
        self.post('workshop', 'review', role='operator', form=reviewer, status=403)
        self.post('workshop', 'note', role='responder', form={**responder['acknowledge'], 'action': 'note'},
                  status=403, note='Not authorized by this form')
        self.post('workshop', 'acknowledge', role='responder', form={**responder['acknowledge'], 'token': 'é'},
                  status=403, note='Invalid token')
        self.assertEqual(self.events('workshop'), before)
        self.post('workshop', 'review', role='reviewer')
        self.assertEqual(self.forms('workshop', role='reviewer'), {})
        self.post('workshop', 'send', role='sender', status=403, password='wrong')
        self.assertEqual(len(self.events('workshop')), len(before) + 1)

    def test_review_and_send_fail_closed_on_stale_unavailable_or_changed_source(self):
        for solution, lang, stale, unavailable, changed in (
                ('workshop', 'en', 'source is stale', 'No valid affected-party source', 'parties or routes changed'),
                ('library', 'nl', 'bron met betrokkenen is verouderd', 'geen geldige bron', 'betrokkenen of bezorgroutes zijn gewijzigd')):
            with self.subTest(lang=lang):
                self.now = datetime(2026, 7, 1, 11, tzinfo=timezone.utc)
                self.draft(solution, lang)
                source = self.source(solution)
                snapshot = json.loads(source.read_text())
                review = self.forms(solution, lang=lang, role='reviewer')['review']
                self.now += timedelta(days=2)
                self.assertIn(stale, self.post(solution, 'review', role='reviewer', lang=lang, form=review, status=409))
                self.assertNotIn('review', self.forms(solution, lang=lang, role='reviewer'))
                self.now -= timedelta(days=2)
                write_snapshot(source, {**snapshot, 'incidents': {KEY: snapshot['incidents'][KEY][:1]}})
                self.assertIn(changed, self.post(solution, 'review', role='reviewer', lang=lang, form=review, status=409))
                write_snapshot(source, snapshot)
                self.post(solution, 'review', role='reviewer', lang=lang, form=review)
                send = self.forms(solution, lang=lang, role='sender')['send']
                self.now += timedelta(days=2)
                self.assertIn(stale, self.post(solution, 'send', role='sender', lang=lang, form=send,
                                               status=409, password=PASSWORD))
                self.now -= timedelta(days=2)
                source.unlink()
                self.assertIn(unavailable, self.post(solution, 'send', role='sender', lang=lang, form=send,
                                                     status=503, password=PASSWORD))
                write_snapshot(source, {**snapshot, 'scope': 'another-solution'})
                self.assertIn(unavailable, self.call(solution, lang=lang)[2])
                write_snapshot(source, {**snapshot, 'incidents': {KEY: snapshot['incidents'][KEY][:1]}})
                self.assertIn(changed, self.post(solution, 'send', role='sender', lang=lang, form=send,
                                                 status=409, password=PASSWORD))
                self.assertEqual(len(self.events(solution)), 4)
                self.post(solution, 'draft', role='responder', lang=lang, en='Revised notice', nl='Herzien bericht')
                self.assertIn('review', self.forms(solution, lang=lang, role='reviewer'))
                self.assertNotIn('send', self.forms(solution, lang=lang, role='sender'))

    def test_partial_delivery_resumes_without_duplicate_after_lost_ack(self):
        for solution, lang, english, dutch, partial, complete in (
                ('workshop', 'en', 'synthetic-studio', 'synthetic-makers', 'Partial local delivery: 1 of 2',
                 'Local delivery complete: 2 of 2'),
                ('library', 'nl', 'synthetic-archives', 'synthetic-readers', 'Lokale bezorging gedeeltelijk gelukt: 1 van 2',
                 'Lokale bezorging voltooid: 2 van 2')):
            with self.subTest(lang=lang):
                self.draft(solution, lang)
                self.post(solution, 'review', role='reviewer', lang=lang)
                with self.receiver(solution, english) as out_en, self.receiver(solution, dutch, LostAcknowledgment) as out_nl:
                    self.post(solution, 'send', role='sender', lang=lang, password=PASSWORD)
                    self.assertIn(partial, self.call(solution, lang=lang)[2])
                    self.assertEqual({'scope': solution, 'party': english, 'lang': 'en', 'text': 'Synthetic notice'},
                                     {key: value for key, value in self.outbox(out_en)[0].items()
                                      if key in ('scope', 'party', 'lang', 'text')})
                    dutch_message, = self.outbox(out_nl)
                    self.assertEqual(dutch_message['text'], 'Fictief bericht')
                with self.receiver(solution, dutch) as out_nl:
                    # No English receiver running: the already acknowledged party must be skipped.
                    self.post(solution, 'send', role='sender', lang=lang, password=PASSWORD)
                    self.assertEqual(self.outbox(out_nl), [dutch_message])
                self.assertIn(complete, self.call(solution, lang=lang)[2])
                self.assertNotIn('send', self.forms(solution, lang=lang, role='sender'))
                self.assertEqual([event['data']['party'] for event in self.events(solution)
                                  if event['action'] == f'incidents.attempt:{KEY}'].count(english), 1)

    def test_receiver_unavailable_and_journal_failure_before_or_after_handoff(self):
        solution = 'workshop'
        self.draft(solution)
        source = self.source(solution)
        snapshot = json.loads(source.read_text())
        write_snapshot(source, {**snapshot, 'incidents': {KEY: ['synthetic-studio']}})
        self.post(solution, 'review', role='reviewer')
        self.post(solution, 'send', role='sender', password=PASSWORD)
        self.assertIn('No local receiver confirmed acceptance: 0 of 1', self.call(solution)[2])
        with self.receiver(solution, 'synthetic-studio') as outbox:
            form = self.forms(solution, role='sender')['send']
            with patch('incidents.write_snapshot', side_effect=OSError('journal denied')):
                self.post(solution, 'send', role='sender', form=form, status=503, password=PASSWORD)
            self.assertFalse(outbox.exists())

            def fail_after_attempt(path, events):
                if events[-1]['action'].startswith('incidents.delivery:'):
                    raise OSError('journal denied')
                write_snapshot(path, events)

            with patch('incidents.write_snapshot', side_effect=fail_after_attempt):
                self.post(solution, 'send', role='sender', form=form, status=503, password=PASSWORD)
            stored, = self.outbox(outbox)
            self.assertIn('Acceptance unconfirmed', self.call(solution)[2])
            self.assertNotIn('draft', self.forms(solution, role='responder'))
            self.post(solution, 'send', role='sender', password=PASSWORD)
            self.assertEqual(self.outbox(outbox), [stored])
        self.assertIn('Local delivery complete: 1 of 1', self.call(solution)[2])
        shutil.copyfile(self.journal(solution), self.journal('library'))
        self.assertEqual(self.call('library', lang='nl')[0], 503)

    def test_review_cannot_send_to_socket_bound_to_different_party(self):
        self.draft('workshop')
        self.post('workshop', 'review', role='reviewer')
        with self.receiver('workshop', 'synthetic-studio') as database:
            self.post('workshop', 'send', role='sender', password=PASSWORD)
            studio, = self.outbox(database)
            self.assertEqual(studio['party'], 'synthetic-studio')
        makers = self.root / 'workshop' / 'makers.sock'
        with UnixStreamServer(str(makers), Receiver) as server:
            server.recipient = ('library', 'synthetic-makers', 'nl')
            server.database = makers.with_suffix('.sqlite3')
            thread = threading.Thread(target=server.handle_request, daemon=True)
            thread.start()
            try:
                self.post('workshop', 'send', role='sender', password=PASSWORD)
                self.assertIn('Partial local delivery: 1 of 2', self.call('workshop')[2])
                self.assertFalse(server.database.exists())
            finally:
                thread.join(4)


if __name__ == '__main__':
    unittest.main()
