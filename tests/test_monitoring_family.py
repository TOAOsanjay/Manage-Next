"""Cross-block acceptance for the monitoring and incidents family.

Drives one synthetic service-level breach through the alert register, the
signal register, the incident register with reviewed local notice delivery,
the notification inbox and the public status workflow, in two independent
solutions (Workshop in English, Library in Dutch). Stale, missing, duplicate
and expired sources must fail closed, and every grant has a cross-solution or
least-privilege denial twin. Loopback WSGI and local Unix sockets only: no
network, no virtual machine and no live monitoring.
"""

import base64
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from socketserver import UnixStreamServer
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

import alerts
import incident_register
import notifications
import service_status
import signal_register
from auditlog import local_login
from incident_receiver import Receiver
from test_incident_register import Forms as IncidentForms
from test_service_status import Forms as StatusForms
from test_signal_register import Forms as SignalForms

PASSWORD = 'local-test-only'
NOW = datetime(2026, 7, 1, 11, tzinfo=timezone.utc)
INCIDENT = 'sla-breach'
SIGNAL = 'sla-signal'
DETAIL = f'/incidents/{INCIDENT}'
ACK_TARGET = f'/signals/{SIGNAL}/acknowledge'
PRIVATE_DETAIL = 'PRIVATE-RAW-DETAILS'
PRIVATE_NAME = 'PRIVATE-RAW-NAME'
PRIVATE_REASON = 'internal-only-breach'
JOURNAL_ACTIONS = ('create', 'acknowledge', 'investigate', 'flag', 'resolve',
                   'draft', 'review', 'attempt', 'delivery', 'attempt', 'delivery')

DRAFT = {'en': 'The synthetic service-level breach is resolved.',
         'nl': 'De fictieve overschrijding van de servicenorm is opgelost.'}
BULLETIN = {'en': {'title': 'Service level restored',
                   'body': 'The synthetic breach of the response-time service level is resolved.'},
            'nl': {'title': 'Servicenorm hersteld',
                   'body': 'De fictieve overschrijding van de reactietijd-servicenorm is opgelost.'}}
INBOX_TITLE = {'en': 'Service level breach recorded', 'nl': 'Overschrijding van servicenorm vastgelegd'}

SOLUTIONS = {
    'workshop': {
        'lang': 'en',
        'identities': {'reader': 'workshop-reader', 'responder': 'workshop-responder',
                       'reviewer': 'workshop-reviewer', 'sender': 'workshop-sender',
                       'operator': 'workshop-operator', 'publisher': 'workshop-publisher',
                       'member': 'workshop-member'},
        'checks': {'response-time': 'Response time budget', 'backup-window': 'Backup window'},
        'parties': {'synthetic-desk': ('en', 'desk.sock'), 'synthetic-counter': ('nl', 'counter.sock')},
    },
    'library': {
        'lang': 'nl',
        'identities': {'reader': 'library-reader', 'responder': 'library-responder',
                       'reviewer': 'library-reviewer', 'sender': 'library-sender',
                       'operator': 'library-operator', 'publisher': 'library-publisher',
                       'member': 'library-member'},
        'checks': {'response-time': 'Reactietijdbudget', 'backup-window': 'Back-upvenster'},
        'parties': {'synthetic-archives': ('en', 'archives.sock'), 'synthetic-balie': ('nl', 'balie.sock')},
    },
}


def stamp(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


class MonitoringFamily(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='mn-family-')
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.now = NOW
        self.apps = {}
        for solution in SOLUTIONS:
            self.build(solution)

    # --- fixtures -----------------------------------------------------------

    def build(self, solution):
        sol = SOLUTIONS[solution]
        ids = sol['identities']
        root = self.root / solution
        root.mkdir()
        self.write(solution, 'alerts-manifest.json', {
            'version': 1, 'name': solution.title(), 'readers': [ids['reader']],
            'adapter': 'json-monitoring', 'alerts': 'feed.json', 'max_age_hours': 2,
            'monitoring': {'source_id': f'{solution}-monitor', 'checks': sol['checks']},
            'incidents': {INCIDENT: f'https://incidents.example.invalid/{solution}/{INCIDENT}'}})
        self.write(solution, 'feed.json', self.feed_payload(solution))
        self.write(solution, 'incident-register.json', {
            'version': 1, 'name': solution.title(), 'mode': 'synthetic-test-only',
            'scope': solution, 'events': 'incident-events.json', 'audience': 'incident-audience.json',
            'max_age_hours': 24,
            'readers': [ids[role] for role in ('reader', 'responder', 'reviewer', 'sender', 'operator')],
            'operators': {ids['responder']: ['respond'], ids['reviewer']: ['review'],
                          ids['sender']: ['send'],
                          ids['operator']: ['respond', 'review', 'send']},
            'parties': {party: {'lang': lang, 'socket': socket}
                        for party, (lang, socket) in sol['parties'].items()}})
        self.write(solution, 'incident-events.json', [])
        self.write(solution, 'incident-audience.json', self.audience_payload(solution))
        self.write(solution, 'signal-register.json', {
            'version': 1, 'name': solution.title(), 'mode': 'synthetic-test-only',
            'scope': solution, 'events': 'signal-events.json', 'source': 'signal-source.json',
            'max_age_hours': 2, 'readers': [ids['reader'], ids['operator']],
            'operators': {ids['operator']: ['acknowledge']}})
        self.write(solution, 'signal-events.json', [])
        self.write(solution, 'signal-source.json', self.signal_payload(solution))
        self.write(solution, 'service-status.json', {
            'version': 1, 'name': solution.title(), 'proposals': 'status-proposals.json',
            'readers': [ids['reader'], ids['publisher']], 'publishers': [ids['publisher']]})
        self.write(solution, 'status-proposals.json', {
            'sla-notice': {'incident': INCIDENT, 'reason': PRIVATE_REASON,
                           'public': {'kind': 'notice', **BULLETIN}}})
        self.write(solution, 'status-journal.json', [])
        self.write(solution, 'notification-inbox.json', {
            'version': 1, 'name': solution.title(), 'readers': [ids['member']],
            'notifications': 'inbox.json', 'max_age_hours': 24})
        self.write(solution, 'inbox.json', {
            'observed_at': stamp(self.now - timedelta(minutes=15)),
            'accounts': {ids['member']: {'sla-note': {
                'created_at': stamp(self.now - timedelta(minutes=30)),
                'title': INBOX_TITLE,
                'detail': {'en': 'The synthetic breach is followed as an incident.',
                           'nl': 'De fictieve overschrijding wordt gevolgd als incident.'},
                'read': False}}}})
        clock = lambda: self.now
        self.apps[solution] = {
            'alerts': alerts.create_app(root / 'alerts-manifest.json', clock=clock),
            'incidents': incident_register.create_app(root / 'incident-register.json', clock=clock),
            'signals': signal_register.create_app(root / 'signal-register.json', clock=clock),
            'status': service_status.create_app(root / 'service-status.json'),
            'inbox': notifications.create_app(root / 'notification-inbox.json', clock=clock),
        }

    def write(self, solution, name, value):
        (self.root / solution / name).write_text(json.dumps(value, ensure_ascii=False),
                                                 encoding='utf-8')

    def read(self, solution, name):
        return json.loads((self.root / solution / name).read_text(encoding='utf-8'))

    def feed_payload(self, solution, *, alerting=True, observed=None, duplicate=False):
        checks = [{'id': 'response-time', 'status': 'alerting' if alerting else 'ok',
                   'incident_id': INCIDENT, 'name': PRIVATE_NAME, 'details': PRIVATE_DETAIL},
                  {'id': 'backup-window', 'status': 'ok'}]
        if duplicate:
            checks.append({'id': 'response-time', 'status': 'alerting'})
        return {'observed_at': stamp(observed or self.now - timedelta(minutes=30)),
                'source_id': f'{solution}-monitor', 'status': 'available', 'checks': checks}

    def audience_payload(self, solution, *, observed=None):
        return {'mode': 'synthetic-test-only', 'scope': solution,
                'observed_at': stamp(observed or self.now),
                'incidents': {INCIDENT: sorted(SOLUTIONS[solution]['parties'])}}

    def signal_payload(self, solution, *, observed=None, expires=None):
        return {'mode': 'synthetic-test-only', 'scope': solution, 'status': 'available',
                'observed_at': stamp(observed or self.now),
                'signals': [{'id': SIGNAL,
                             'en': 'Queue breached its service level',
                             'nl': 'Wachtrij overschreed de servicenorm',
                             'expires_at': stamp(expires or self.now + timedelta(hours=1))}]}

    # --- request helpers ----------------------------------------------------

    def call(self, solution, block, path='/', *, user, method='GET', form=None, auth=True):
        url = urlsplit(path)
        body = urlencode(form or {}).encode()
        env = {}
        setup_testing_defaults(env)
        env.update(PATH_INFO=url.path, QUERY_STRING=url.query, REQUEST_METHOD=method,
                   CONTENT_TYPE='application/x-www-form-urlencoded',
                   CONTENT_LENGTH=str(len(body)))
        if auth:
            env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(
                f'{user}:{PASSWORD}'.encode()).decode()
        env['wsgi.input'] = BytesIO(body)
        response = []
        gateway = local_login(self.apps[solution][block], user, PASSWORD)
        page = b''.join(gateway(env, lambda status, headers: response.extend(
            (status, dict(headers)) if isinstance(headers, list) else (status, headers)))).decode()
        return int(response[0].split()[0]), response[1], page

    def get(self, solution, block, role, path='/'):
        code, _, page = self.call(solution, block, path,
                                  user=SOLUTIONS[solution]['identities'][role])
        self.assertEqual(code, 200, page)
        return page

    def suffix(self, solution):
        return '?lang=nl' if SOLUTIONS[solution]['lang'] == 'nl' else ''

    def incident_post(self, solution, action, role, *, status=303, form=None, **fields):
        path = ('/' if action == 'create' else DETAIL) + self.suffix(solution)
        user = SOLUTIONS[solution]['identities'][role]
        if form is None:
            form = IncidentForms(self.get(solution, 'incidents', role, path)).forms[action]
        code, headers, body = self.call(solution, 'incidents', path, user=user,
                                        method='POST', form={**form, **fields})
        self.assertEqual(code, status, body)
        return body

    def api(self, solution):
        code, _, page = self.call(solution, 'alerts', '/api/alerts',
                                  user=SOLUTIONS[solution]['identities']['reader'])
        return code, json.loads(page)

    @contextmanager
    def receiver(self, solution, party):
        root = self.root / solution
        lang, socket = SOLUTIONS[solution]['parties'][party]
        path = root / socket
        with UnixStreamServer(os.fspath(path), Receiver) as server:
            server.recipient = (solution, party, lang)
            server.database = path.with_name(path.name + '.sqlite3')
            thread = threading.Thread(target=server.serve_forever,
                                      kwargs={'poll_interval': 0.01}, daemon=True)
            thread.start()
            try:
                yield server.database
            finally:
                server.shutdown()
                thread.join()
                path.unlink(missing_ok=True)

    def outbox(self, database):
        with closing(sqlite3.connect(database)) as connection:
            return [json.loads(message)
                    for message, in connection.execute('SELECT message FROM notices')]

    # --- acceptance path ----------------------------------------------------

    def test_breach_becomes_alert_incident_and_resolution(self):
        for solution, sol in SOLUTIONS.items():
            with self.subTest(solution=solution):
                lang = sol['lang']
                ids = sol['identities']
                suffix = self.suffix(solution)
                alert_messages = alerts.MESSAGES[lang]
                incident_messages = incident_register.MESSAGES[lang]
                status_messages = service_status.MESSAGES[lang]

                # The breach fires an alert that links to the incident; raw
                # feed metadata stays out of page and API.
                code, data = self.api(solution)
                self.assertEqual(code, 200)
                self.assertEqual(data['state'], 'firing')
                self.assertEqual(data['alerts'], [{
                    'name': sol['checks']['response-time'], 'state': 'firing',
                    'incident_id': INCIDENT,
                    'incident_url': f'https://incidents.example.invalid/{solution}/{INCIDENT}'}])
                self.assertNotIn(PRIVATE_DETAIL, json.dumps(data))
                page = self.get(solution, 'alerts', 'reader', '/' + suffix)
                self.assertIn(alert_messages['firing'], page)
                self.assertIn(f'https://incidents.example.invalid/{solution}/{INCIDENT}', page)
                self.assertNotIn(PRIVATE_NAME, page)
                self.assertNotIn(PRIVATE_DETAIL, page)

                # The matching operational signal is acknowledged explicitly.
                page = self.get(solution, 'signals', 'operator', '/' + suffix)
                form = SignalForms(page).forms[ACK_TARGET + suffix]
                code, headers, _ = self.call(solution, 'signals', ACK_TARGET + suffix,
                                             user=ids['operator'], method='POST', form=form)
                self.assertEqual(code, 303)
                page = self.get(solution, 'signals', 'operator', '/' + suffix)
                self.assertIn(ids['operator'], page)
                self.assertNotIn('<form', page)
                self.assertEqual(len(self.read(solution, 'signal-events.json')), 1)

                # The incident is created, worked explicitly and resolved.
                self.incident_post(solution, 'create', 'responder', id=INCIDENT,
                                   title='Response-time service level breached',
                                   note='Synthetic breach from the alert register')
                self.incident_post(solution, 'acknowledge', 'responder', note='Picked up')
                self.incident_post(solution, 'investigate', 'responder', note='Checking the feed')
                self.incident_post(solution, 'flag', 'responder', note='Service-level breach confirmed')
                self.incident_post(solution, 'resolve', 'responder', note='Threshold restored')
                page = self.get(solution, 'incidents', 'reader', DETAIL + suffix)
                self.assertIn(incident_messages['resolved'], page)
                self.assertIn(incident_messages['flagged'], page)

                # The resolution notice is drafted, reviewed and delivered.
                self.incident_post(solution, 'draft', 'responder', **DRAFT)
                self.incident_post(solution, 'review', 'reviewer')
                parties = sorted(sol['parties'])
                with self.receiver(solution, parties[0]) as first, \
                        self.receiver(solution, parties[1]) as second:
                    self.incident_post(solution, 'send', 'sender', password=PASSWORD)
                    delivered = {party: self.outbox(database)
                                 for party, database in ((parties[0], first), (parties[1], second))}
                for party, rows in delivered.items():
                    party_lang = sol['parties'][party][0]
                    self.assertEqual(len(rows), 1)
                    self.assertEqual(
                        {key: rows[0][key] for key in ('scope', 'incident', 'party', 'lang', 'text')},
                        {'scope': solution, 'incident': INCIDENT, 'party': party,
                         'lang': party_lang, 'text': DRAFT[party_lang]})
                page = self.get(solution, 'incidents', 'sender', DETAIL + suffix)
                self.assertIn(incident_messages['delivery_complete'].format(accepted=2, total=2),
                              page)
                events = self.read(solution, 'incident-events.json')
                self.assertEqual([event['action'] for event in events],
                                 [f'incidents.{action}:{INCIDENT}' for action in JOURNAL_ACTIONS])
                self.assertEqual(events[0]['actor'], ids['responder'])

                # The recovered feed empties the register; empty is not health.
                self.write(solution, 'feed.json', self.feed_payload(solution, alerting=False))
                code, data = self.api(solution)
                self.assertEqual((code, data['state'], data['alerts']), (200, 'empty', []))
                page = self.get(solution, 'alerts', 'reader', '/' + suffix)
                self.assertIn(alert_messages['empty'], page)

                # The public bulletin needs the fresh password and hides internals.
                review = '/review' + suffix
                forms = StatusForms(self.get(solution, 'status', 'publisher', review)).forms
                code, _, _ = self.call(solution, 'status', review, user=ids['publisher'],
                                       method='POST', form={**forms['publish'], 'password': 'wrong'})
                self.assertEqual(code, 403)
                self.assertEqual(self.read(solution, 'status-journal.json'), [])
                code, headers, _ = self.call(solution, 'status', review, user=ids['publisher'],
                                             method='POST', form=forms['publish'])
                self.assertEqual(code, 303)
                self.assertEqual(headers['Location'], review)
                page = self.get(solution, 'status', 'reader', '/' + suffix)
                self.assertIn(BULLETIN[lang]['title'], page)
                self.assertNotIn(PRIVATE_REASON, page)
                self.assertNotIn(INCIDENT, page)
                page = self.get(solution, 'status', 'publisher', review)
                self.assertIn(BULLETIN['en']['title'], page)
                self.assertIn(BULLETIN['nl']['title'], page)
                forms = StatusForms(page).forms
                code, _, _ = self.call(solution, 'status', review, user=ids['publisher'],
                                       method='POST', form=forms['withdraw'])
                self.assertEqual(code, 303)
                page = self.get(solution, 'status', 'reader', '/' + suffix)
                self.assertIn(status_messages['empty'], page)

                # The inbox shows the member's own notification in its language.
                page = self.get(solution, 'inbox', 'member', '/' + suffix)
                self.assertIn(INBOX_TITLE[lang], page)
                code, _, _ = self.call(solution, 'inbox', '/' + suffix, user=ids['reader'])
                self.assertEqual(code, 403)

    # --- fail-closed twins --------------------------------------------------

    def test_stale_missing_duplicate_and_expired_signals_fail_closed(self):
        for solution, sol in SOLUTIONS.items():
            with self.subTest(solution=solution):
                lang = sol['lang']
                ids = sol['identities']
                suffix = self.suffix(solution)
                alert_messages = alerts.MESSAGES[lang]
                incident_messages = incident_register.MESSAGES[lang]
                signal_messages = signal_register.MESSAGES[lang]

                # Forms are fetched while every source is fresh.
                ack_form = SignalForms(self.get(solution, 'signals', 'operator',
                                                '/' + suffix)).forms[ACK_TARGET + suffix]
                self.incident_post(solution, 'create', 'responder', id=INCIDENT,
                                   title='Response-time service level breached', note='Synthetic')
                self.incident_post(solution, 'flag', 'responder', note='Breach assessment')
                self.incident_post(solution, 'draft', 'responder', **DRAFT)
                review_form = IncidentForms(self.get(solution, 'incidents', 'reviewer',
                                                     DETAIL + suffix)).forms['review']
                journal_length = 3

                # Stale sources report last evidence and refuse decisions.
                self.now += timedelta(hours=26)
                code, data = self.api(solution)
                self.assertEqual((code, data['state'], data['last_result']), (200, 'stale', 'firing'))
                page = self.get(solution, 'alerts', 'reader', '/' + suffix)
                self.assertIn(alert_messages['stale'], page)
                self.assertIn(alert_messages['last_result'].format(
                    result=alert_messages['firing']), page)
                page = self.get(solution, 'signals', 'operator', '/' + suffix)
                self.assertIn(signal_messages['source_stale'], page)
                code, _, page = self.call(solution, 'signals', ACK_TARGET + suffix,
                                          user=ids['operator'], method='POST', form=ack_form)
                self.assertEqual(code, 409)
                self.assertIn(signal_messages['source_stale'], page)
                self.assertEqual(self.read(solution, 'signal-events.json'), [])
                code, _, page = self.call(solution, 'incidents', DETAIL + suffix,
                                          user=ids['reviewer'], method='POST', form=review_form)
                self.assertEqual(code, 409)
                self.assertIn(incident_messages['source_stale'], page)
                self.now = NOW

                # Missing sources are unavailable, never empty-as-healthy.
                (self.root / solution / 'feed.json').unlink()
                code, data = self.api(solution)
                self.assertEqual((code, data['state'], data['alerts']),
                                 (503, 'unavailable', []))
                code, _, page = self.call(solution, 'alerts', '/' + suffix, user=ids['reader'])
                self.assertEqual(code, 503)
                self.assertIn(alert_messages['unavailable'], page)
                self.write(solution, 'feed.json', self.feed_payload(solution))

                # A duplicated approved check makes the whole register unavailable.
                self.write(solution, 'feed.json', self.feed_payload(solution, duplicate=True))
                code, data = self.api(solution)
                self.assertEqual((code, data['state']), (503, 'unavailable'))
                self.write(solution, 'feed.json', self.feed_payload(solution))

                (self.root / solution / 'signal-source.json').unlink()
                code, _, page = self.call(solution, 'signals', '/' + suffix, user=ids['operator'])
                self.assertEqual(code, 503)
                self.assertIn(signal_messages['source_unavailable'], page)
                self.write(solution, 'signal-source.json', self.signal_payload(solution))

                (self.root / solution / 'incident-audience.json').unlink()
                code, _, page = self.call(solution, 'incidents', DETAIL + suffix,
                                          user=ids['reviewer'], method='POST', form=review_form)
                self.assertEqual(code, 503)
                self.assertIn(incident_messages['source_unavailable'], page)
                self.write(solution, 'incident-audience.json', self.audience_payload(solution))

                # An expired signal stays visible but cannot be acknowledged.
                self.write(solution, 'signal-source.json', self.signal_payload(
                    solution, expires=NOW - timedelta(minutes=5)))
                page = self.get(solution, 'signals', 'operator', '/' + suffix)
                self.assertIn(signal_messages['expired'], page)
                self.assertNotIn('<form', page)
                code, _, page = self.call(solution, 'signals', ACK_TARGET + suffix,
                                          user=ids['operator'], method='POST', form=ack_form)
                self.assertEqual(code, 409)
                self.assertIn(signal_messages['expired'], page)
                self.assertEqual(self.read(solution, 'signal-events.json'), [])
                self.assertEqual(len(self.read(solution, 'incident-events.json')), journal_length)

    # --- denial twins -------------------------------------------------------

    def test_cross_solution_denial_and_least_privilege_twins(self):
        # Workshop carries a drafted incident; its review form is the foreign token.
        self.incident_post('workshop', 'create', 'responder', id=INCIDENT,
                           title='Response-time service level breached', note='Synthetic')
        self.incident_post('workshop', 'flag', 'responder', note='Breach assessment')
        self.incident_post('workshop', 'draft', 'responder', **DRAFT)
        review_form = IncidentForms(self.get('workshop', 'incidents', 'reviewer',
                                             DETAIL)).forms['review']

        for home, foreign in (('workshop', 'library'), ('library', 'workshop')):
            with self.subTest(home=home):
                ids = SOLUTIONS[foreign]['identities']
                for block, role, path in (('alerts', 'reader', '/'),
                                          ('incidents', 'responder', '/'),
                                          ('signals', 'operator', '/'),
                                          ('status', 'reader', '/'),
                                          ('status', 'publisher', '/review'),
                                          ('inbox', 'member', '/')):
                    code, _, _ = self.call(home, block, path, user=ids[role])
                    self.assertEqual(code, 403, (block, role))

        # No credentials means 401 at the gateway, not 403.
        code, _, _ = self.call('library', 'alerts', '/', user='workshop-reader', auth=False)
        self.assertEqual(code, 401)

        # A workshop token is worthless on the library register.
        code, _, _ = self.call('library', 'incidents', DETAIL,
                               user=SOLUTIONS['library']['identities']['reviewer'],
                               method='POST', form=review_form)
        self.assertEqual(code, 403)

        # Foreign-scope journals and feeds surface as unavailable, never as data.
        shutil.copyfile(self.root / 'workshop' / 'incident-events.json',
                        self.root / 'library' / 'incident-events.json')
        code, _, page = self.call('library', 'incidents', '/',
                                  user=SOLUTIONS['library']['identities']['reader'])
        self.assertEqual(code, 503)
        self.assertIn(incident_register.MESSAGES['en']['journal_unavailable'], page)
        self.write('library', 'signal-events.json', [{
            'scope': 'workshop', 'actor': 'workshop-operator', 'time': stamp(NOW),
            'action': f'signals.acknowledge:{SIGNAL}', 'outcome': 'success'}])
        code, _, page = self.call('library', 'signals', '/',
                                  user=SOLUTIONS['library']['identities']['reader'])
        self.assertEqual(code, 503)
        self.assertIn(signal_register.MESSAGES['en']['journal_unavailable'], page)
        shutil.copyfile(self.root / 'workshop' / 'feed.json', self.root / 'library' / 'feed.json')
        code, data = self.api('library')
        self.assertEqual((code, data['state']), (503, 'unavailable'))

        # Least privilege inside a solution: reading grants no mutation.
        ids = SOLUTIONS['workshop']['identities']
        page = self.get('workshop', 'signals', 'reader', '/')
        self.assertNotIn('<form', page)
        ack_form = SignalForms(self.get('workshop', 'signals', 'operator', '/')).forms[ACK_TARGET]
        code, _, _ = self.call('workshop', 'signals', ACK_TARGET, user=ids['reader'],
                               method='POST', form=ack_form)
        self.assertEqual(code, 403)
        self.assertEqual(self.read('workshop', 'signal-events.json'), [])
        forms = IncidentForms(self.get('workshop', 'incidents', 'responder', DETAIL)).forms
        self.assertNotIn('review', forms)
        self.assertNotIn('send', forms)
        code, _, _ = self.call('workshop', 'incidents', DETAIL, user=ids['responder'],
                               method='POST', form=review_form)
        self.assertEqual(code, 403)
        self.assertEqual(len(self.read('workshop', 'incident-events.json')), 3)


if __name__ == '__main__':
    unittest.main()
