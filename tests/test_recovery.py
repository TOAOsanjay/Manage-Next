import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
from http.client import HTTPConnection
from pathlib import Path
from wsgiref.simple_server import make_server

from auditlog import local_login
from recovery import MESSAGES, create_app
from test_auditlog import Links, QuietHandler


ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 3, 5, 12, tzinfo=timezone.utc)
TIME = '2026-03-05T11:00:00Z'
API = '/api/status'
COVERAGE = 'backup_coverage'
RECOVERY = 'recovery_test'


@contextmanager
def running(config, user='operator'):
    app = local_login(create_app(config, clock=lambda: NOW), user, 'synthetic-only', catalog=MESSAGES)
    with make_server('127.0.0.1', 0, app, handler_class=QuietHandler) as server:
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01})
        worker.start()
        try:
            def request(path=API, method='GET', authenticated=True, headers=None):
                request_headers = dict(headers or {})
                if authenticated:
                    token = base64.b64encode(f'{user}:synthetic-only'.encode()).decode()
                    request_headers['Authorization'] = f'Basic {token}'
                conn = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                try:
                    conn.request(method, path, headers=request_headers)
                    response = conn.getresponse()
                    return response.status, response.read().decode(), dict(response.getheaders())
                finally:
                    conn.close()
            yield request
        finally:
            server.shutdown()
            worker.join()


class RecoveryOperation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name, 'solution')
        self.folder.mkdir()
        self.config = self.folder / 'recovery.json'
        self.source = self.folder / 'snapshot.json'
        self.manifest = {'version': 1, 'name': 'Sample', 'readers': ['operator'], 'status': self.source.name,
                         'max_age_hours': {COVERAGE: 24, RECOVERY: 1}}
        self.config.write_text(json.dumps(self.manifest))

    def write(self, snapshot):
        self.source.write_text(json.dumps(snapshot), encoding='utf-8')

    def check_states(self, request, coverage, recovery, status=200):
        code, body, headers = request()
        self.assertEqual(code, status)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        rows = json.loads(body)
        self.assertEqual((rows[COVERAGE]['state'], rows[RECOVERY]['state']), (coverage, recovery))
        return rows

    def test_independent_solutions_and_cross_project_denial_on_both_routes(self):
        workshop = ROOT / 'examples/workshop/recovery.json'
        library = ROOT / 'examples/library/recovery.json'
        with ExitStack() as stack:
            w = stack.enter_context(running(workshop, 'workshop-reader'))
            lib = stack.enter_context(running(library, 'catalog-reader'))
            w_rows = self.check_states(w, 'covered', 'failed')
            lib_rows = self.check_states(lib, 'stale', 'absent')
            self.assertEqual(w_rows[COVERAGE]['protected'], 3)
            self.assertEqual(lib_rows[COVERAGE]['protected'], 1)
            self.assertNotIn('Library', w('/')[1])
            self.assertNotIn('Workshop', lib('/')[1])
            self.assertIn('No restore evidence linked.', w('/')[1])
            w_scenarios, lib_scenarios = w_rows['scenarios'], lib_rows['scenarios']
            workshop_drill = w_scenarios['restore-records']
            library_drill = lib_scenarios['restore-records']
            self.assertEqual((workshop_drill['state'], workshop_drill['missed_objectives']),
                             ('missed', ['rto_minutes']))
            self.assertEqual((library_drill['state'], library_drill['reason'], library_drill['objectives']),
                             ('unknown', 'missing_objectives', None))
            self.assertEqual(w_scenarios['restore-inventory']['reason'], 'untested')
            self.assertEqual(lib_scenarios['restore-loans']['state'], 'expired')
            self.assertNotIn('evidence_url', w_scenarios['restore-inventory'])
            self.assertNotIn('report', workshop_drill)
            w_url, lib_url = workshop_drill['evidence_url'], library_drill['evidence_url']
            for request, own_url, foreign_url, expected in (
                (w, w_url, lib_url, 'isolated booking dataset'),
                (lib, lib_url, w_url, 'isolated catalog dataset'),
            ):
                code, report, headers = request(own_url)
                self.assertEqual((code, headers['Cache-Control']), (200, 'no-store'))
                self.assertIn(expected, report)
                self.assertNotIn(expected, request('/')[1])
                self.assertEqual(request(foreign_url)[0], 404)
                self.assertEqual(request(own_url, method='POST')[0], 405)
            w_links = Links(w('/')[1]).targets
            self.assertEqual(w_links['Open drill evidence: Restore booking records'], w_url)
            dutch = w(w_links['Nederlands'])[1]
            self.assertIn('Hersteldoelen niet gehaald.', dutch)
            self.assertIn('Onbekend — geen herstelproef vastgelegd.', dutch)
            w_url_nl = Links(dutch).targets['Open herstelproefbewijs: Reserveringen herstellen']
            dutch_report = w(w_url_nl)[1]
            self.assertIn('geïsoleerde reserveringsgegevens', dutch_report)
            self.assertEqual(Links(dutch_report).targets['English'], w_url)
            self.assertEqual(Links(dutch_report).targets['Terug naar de herstelstatus'], '/?lang=nl')
            library_nl = lib('/?lang=nl')[1]
            self.assertIn('Onbekend — geen goedgekeurde hersteldoelen.', library_nl)
            self.assertIn('Herstelproefbewijs verlopen.', library_nl)
            self.assertEqual(lib(lib_scenarios['restore-loans']['evidence_url'])[0], 200)
            for manifest, outsider, allowed, evidence_url in (
                (workshop, 'catalog-reader', 'workshop-reader', w_url),
                (library, 'workshop-reader', 'catalog-reader', lib_url),
            ):
                request = stack.enter_context(running(manifest, outsider))
                forged = {'X-Remote-User': allowed, 'Remote-User': allowed}
                for path in ('/', API, evidence_url):
                    self.assertEqual(request(path, authenticated=False, headers=forged)[0], 401)
                    code, body, _ = request(path, headers=forged)
                    self.assertEqual(code, 403)
                    self.assertEqual(body, 'You do not have access to this backup and recovery status.')

    def test_freshness_boundary_failed_results_and_separate_evidence(self):
        evidence = 'https://restore.example.invalid/run/one?scope=sample&format=text'
        coverage = {'observed_at': TIME, 'protected': 0, 'expected': 3}
        recovery = {'observed_at': TIME, 'result': 'passed', 'restore_evidence_url': evidence}
        self.write({COVERAGE: coverage, RECOVERY: recovery})
        with running(self.config) as request:
            rows = self.check_states(request, 'failed', 'passed')
            self.assertEqual(rows[RECOVERY]['restore_evidence_url'], evidence)
            self.assertEqual(rows[RECOVERY]['observed_at'], TIME)
            code, html, _ = request('/')
            self.assertEqual(code, 200)
            self.assertIn('Protected: 0 of 3', html)
            self.assertIn('It does not run or verify a backup or restore.', html)
            self.assertIn('scope=sample&amp;format=text', html)
            links = Links(html).targets
            self.assertEqual(links['Open restore evidence'], evidence)
            status, dutch, _ = request(links['Nederlands'])
            self.assertEqual(status, 200)
            self.assertIn('<html lang="nl">', dutch)
            self.assertIn('Open herstelbewijs', dutch)
            self.assertIn('Gedekt: 0 van 3', dutch)
            self.write({COVERAGE: coverage, RECOVERY: dict(recovery, observed_at='2026-03-05T10:59:59Z')})
            rows = self.check_states(request, 'failed', 'stale')
            self.assertEqual(rows[RECOVERY]['last_result'], 'passed')
            self.assertIn('Last reported: Passed', request('/')[1])
            self.assertEqual(rows[RECOVERY]['restore_evidence_url'], evidence)

    def test_absence_invalid_observations_and_unavailable_source_are_distinct(self):
        valid = {'observed_at': TIME, 'result': 'failed'}
        with running(self.config) as request:
            self.check_states(request, 'unavailable', 'unavailable', status=503)
            self.assertIn('Observation unavailable', request('/')[1])
            self.write({})
            self.check_states(request, 'absent', 'absent')
            self.assertIn('No observation recorded', request('/')[1])
            for bad_coverage in (
                {'observed_at': TIME, 'protected': 0, 'expected': 0},
                {'observed_at': TIME, 'protected': True, 'expected': 1},
                {'observed_at': '2026-03-05T12:00:01Z', 'protected': 3, 'expected': 3},
                {'observed_at': '2026-3-5T11:00:00Z', 'protected': 3, 'expected': 3},
                {'observed_at': TIME, 'protected': 4, 'expected': 3},
            ):
                with self.subTest(bad_coverage=bad_coverage):
                    self.write({COVERAGE: bad_coverage, RECOVERY: valid})
                    self.check_states(request, 'unavailable', 'failed')
            self.write({COVERAGE: None, RECOVERY: {'observed_at': TIME}})
            self.check_states(request, 'absent', 'unavailable')
            for content in ('{', '[]', '{"recovery_test":null,"recovery_test":null}'):
                self.source.write_text(content)
                self.check_states(request, 'unavailable', 'unavailable', status=503)
            self.source.unlink()
            self.source.mkdir()
            self.check_states(request, 'unavailable', 'unavailable', status=503)

    def test_read_only_and_evidence_url_not_trusted_as_markup(self):
        with running(self.config) as request:
            for url in ('javascript:alert(1)', '//elsewhere.invalid/run', 'https://user:secret@example.invalid/run'):
                with self.subTest(url=url):
                    self.write({RECOVERY: {'observed_at': TIME, 'result': 'failed', 'restore_evidence_url': url}})
                    rows = self.check_states(request, 'absent', 'failed')
                    self.assertNotIn('restore_evidence_url', rows[RECOVERY])
                    html = request('/')[1]
                    self.assertNotIn(url, html)
                    self.assertIn('No restore evidence linked.', html)
            previous = self.source.read_bytes()
            for path in ('/', API):
                status, _, headers = request(path, method='POST')
                self.assertEqual((status, headers['Allow']), (405, 'GET'))
            self.assertEqual(self.source.read_bytes(), previous)

    def test_configuration_rejects_bad_limits_and_external_storage(self):
        for fields in ({'max_age_hours': {COVERAGE: 0, RECOVERY: 1}},
                       {'max_age_hours': {COVERAGE: 1, RECOVERY: True}},
                       {'max_age_hours': {COVERAGE: 1}}, {'status': '../foreign.json'}):
            with self.subTest(fields=fields):
                self.config.write_text(json.dumps(self.manifest | fields))
                with self.assertRaises(ValueError):
                    create_app(self.config)
        self.config.write_text(json.dumps(self.manifest))
        foreign = self.folder.parent / 'foreign.json'
        foreign.write_text(json.dumps({RECOVERY: {'observed_at': TIME, 'result': 'passed'}}))
        with running(self.config) as request:
            self.source.symlink_to(foreign)
            self.check_states(request, 'unavailable', 'unavailable', status=503)
        with self.assertRaises(ValueError):
            create_app(self.config)

    def test_scoped_adapter_outages_and_drill_boundaries(self):
        source = self.folder / 'drills.json'
        config = {'scope': 'sample', 'source': source.name, 'definitions': {
            'records': {'label': {'en': 'Records', 'nl': 'Gegevens'},
                        'objectives': {'rto_minutes': 10, 'rpo_minutes': 0, 'approval_ref': 'synthetic-01'}},
            'inventory': {'label': {'en': 'Inventory', 'nl': 'Inventaris'}},
        }}
        self.config.write_text(json.dumps(self.manifest | {'scenarios': config}))
        self.write({COVERAGE: {'observed_at': TIME, 'protected': 1, 'expected': 1}})
        record = {'id': 'drill-1', 'observed_at': TIME, 'restore_minutes': 10, 'data_loss_minutes': 0,
                  'report': {'en': 'Observed <sample> records.', 'nl': 'Voorbeeldgegevens gecontroleerd.'}}
        valid = {'scope': 'sample', 'drills': {'records': record}}
        link = '/evidence/sample/records/drill-1'
        with running(self.config) as request:
            def rows():
                return self.check_states(request, 'covered', 'absent')['scenarios']

            for bad_data in (None, '{', json.dumps(valid | {'scope': 'other-solution'})):
                with self.subTest(bad_data=bad_data):
                    if bad_data is not None:
                        source.write_text(bad_data)
                    result = rows()
                    self.assertEqual(result['records']['reason'], 'source_unavailable')
                    self.assertEqual(result['inventory']['reason'], 'source_unavailable')
                    self.assertNotIn('measurements', result['records'])
                    self.assertNotIn('evidence_url', result['records'])
                    self.assertEqual(request(link)[0], 503)
                    self.assertIn('Bron van herstelproeven niet beschikbaar.', request('/?lang=nl')[1])
            outside = self.folder.parent / 'outside.json'
            outside.write_text(json.dumps(valid))
            source.unlink()
            source.symlink_to(outside)
            self.assertEqual(rows()['records']['reason'], 'source_unavailable')
            source.unlink()

            for fields, state, reason, missed in (
                ({}, 'met', 'objectives_met', []),
                ({'data_loss_minutes': 1}, 'missed', 'objectives_missed', ['rpo_minutes']),
                ({'observed_at': '2026-03-05T10:59:59Z'}, 'expired', 'evidence_expired', None),
                ({'observed_at': '2026-03-05T12:00:01Z'}, 'unavailable', 'invalid_observation', None),
                ({'restore_minutes': True}, 'unavailable', 'invalid_observation', None),
            ):
                with self.subTest(fields=fields):
                    source.write_text(json.dumps(valid | {'drills': {'records': record | fields, 'foreign': record}}))
                    result = rows()
                    row = result['records']
                    self.assertNotIn('foreign', result)
                    self.assertEqual((row['state'], row['reason'], row.get('missed_objectives')),
                                     (state, reason, missed))
                    self.assertEqual((result['inventory']['state'], result['inventory']['reason']),
                                     ('unknown', 'untested'))
                    self.assertEqual(request('/evidence/sample/foreign/drill-1')[0], 404)
                    if state == 'unavailable':
                        self.assertNotIn('evidence_url', row)
                        self.assertEqual(request(link)[0], 404)
                    else:
                        self.assertEqual(row['evidence_url'], link)
                        status, html, _ = request(link)
                        self.assertEqual(status, 200)
                        self.assertIn('Observed &lt;sample&gt; records.', html)
            source.write_text(json.dumps(valid | {'drills': {'records': record | {'id': 'drill-2'}}}))
            self.assertEqual(request(link)[0], 404)
            self.assertEqual(rows()['records']['evidence_url'], '/evidence/sample/records/drill-2')

    def test_scenario_configuration_rejects_unscoped_or_unapproved_targets(self):
        definition = {'label': {'en': 'Records', 'nl': 'Gegevens'}}
        settings = {'scope': 'sample', 'source': 'drills.json', 'definitions': {'records': definition}}
        for scenarios in (
            settings | {'source': '../external.json'},
            settings | {'scope': 'other/solution'},
            settings | {'definitions': {'records': definition | {
                'objectives': {'rto_minutes': 10, 'rpo_minutes': 0},
            }}},
        ):
            with self.subTest(scenarios=scenarios):
                self.config.write_text(json.dumps(self.manifest | {'scenarios': scenarios}))
                with self.assertRaises(ValueError):
                    create_app(self.config)

    def test_launcher_help_and_invalid_config_in_both_languages(self):
        program = ROOT / 'recovery.py'
        for lang, help_word, invalid_word in (('en', 'Usage:', 'Cannot load'), ('nl', 'Gebruik:', 'Kan de oplossing')):
            with self.subTest(lang=lang):
                env = os.environ | {'RECOVERY_LANG': lang}
                help_result = subprocess.run([sys.executable, program, '--help'], env=env, capture_output=True, text=True)
                self.assertEqual(help_result.returncode, 0)
                self.assertIn(help_word, help_result.stdout)
                invalid = subprocess.run([sys.executable, program, self.config.parent / 'missing.json', '--user', 'operator'],
                                         env=env, capture_output=True, text=True)
                self.assertEqual(invalid.returncode, 2)
                self.assertIn(invalid_word, invalid.stderr)
