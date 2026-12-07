import base64
import io
import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode

import auditlog
import plans

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
PASSWORD = 'local-synthetic-test'


class ApprovalForm(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.action = None
        self.fields = {'confirm': 'yes', 'password': PASSWORD}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.action = attrs['action']
        elif tag == 'input' and attrs.get('type') == 'hidden':
            self.fields[attrs['name']] = attrs['value']


def request(app, user, path='/', fields=None, *, gateway=True):
    route, _, query = path.partition('?')
    raw = urlencode(fields or {}).encode()
    env = {'REQUEST_METHOD': 'GET' if fields is None else 'POST', 'PATH_INFO': route, 'QUERY_STRING': query,
           'CONTENT_TYPE': 'application/x-www-form-urlencoded', 'CONTENT_LENGTH': str(len(raw)),
           'wsgi.input': io.BytesIO(raw), 'HTTP_REMOTE_USER': 'library-plan-approver'}
    if gateway:
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        app = auditlog.local_login(app, user, PASSWORD)
    else:
        env['REMOTE_USER'] = user
    result = []
    body = b''.join(app(env, lambda status, headers: result.append((int(status[:3]), dict(headers))))).decode()
    return *result[0], body


class PlanApprovals(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.catalog = self.root / 'plan-catalog.json'
        shutil.copyfile(EXAMPLES / self.catalog.name, self.catalog)
        self.before = self.catalog.read_bytes()
        self.apps = {}
        for site in ('library', 'workshop'):
            (self.root / site).mkdir()
            for name in ('plans.json', 'plan-history.json'):
                shutil.copyfile(EXAMPLES / site / name, self.root / site / name)
            self.apps[site] = plans.create_app(self.root / site / 'plans.json')
        self.app = self.apps['library']
        self.actor = 'library-plan-approver'
        self.journal = self.root / 'library/plan-history.json'

    def preview(self, path='/change/small'):
        status, _, text = request(self.app, self.actor, path)
        self.assertEqual(status, 200)
        form = ApprovalForm(text)
        self.assertEqual(form.action, path)
        return form, text

    def test_independent_solutions_share_catalog_but_not_approvals(self):
        for site, lang, plan, impact, project_impact, heading in (
                ('library', 'en', 'small', 'Seats: limit 12 → 5 (-7); in use: 8; over proposed limit: 3.',
                 'Projects: limit 6 → 2 (-4); in use: 2; over proposed limit: 0.', 'Change history'),
                ('workshop', 'nl', 'studio', 'Plaatsen: limiet 12 → 24 (+12); in gebruik: 3; boven de voorgestelde limiet: 0.',
                 'Projecten: limiet 6 → 10 (+4); in gebruik: 4; boven de voorgestelde limiet: 0.', 'Wijzigingshistorie')):
            with self.subTest(site=site):
                app, approver, reader = self.apps[site], f'{site}-plan-approver', f'{site}-plan-reader'
                suffix = f'?lang={lang}'
                expected_suffix = '?lang=nl' if lang == 'nl' else ''
                for route in ('/', '/catalog', '/history'):
                    _, _, body = request(app, approver, route + suffix)
                    self.assertIn(f'href="/change{expected_suffix}"', body)
                    _, _, read_only = request(app, reader, route + suffix)
                    self.assertNotIn('href="/change', read_only)
                _, _, choices = request(app, approver, '/change' + suffix)
                action = f'/change/{plan}{expected_suffix}'
                self.assertIn(f'href="{action}"', choices)
                status, _, preview = request(app, approver, action)
                self.assertEqual(status, 200)
                self.assertIn(f'<html lang="{lang}">', preview)
                self.assertIn(impact, preview)
                self.assertIn(project_impact, preview)
                self.assertIn('12 seats' if lang == 'en' else '12 plaatsen', request(app, reader, '/' + suffix)[2])
                form = ApprovalForm(preview)
                status, headers, _ = request(app, approver, form.action, form.fields)
                self.assertEqual((status, headers['Location']), (303, '/history' + expected_suffix))
                _, _, history = request(app, reader, headers['Location'])
                self.assertIn(heading, history)
                self.assertIn(f'team → {plan}', history)
                self.assertIn(approver, history)
                self.assertIn(impact, history)
                journal = json.loads((self.root / site / 'plan-history.json').read_text())
                self.assertEqual(len(journal), 1)
                event = journal[0]
                self.assertEqual((event['actor'], event['action'], event['outcome']),
                                 (approver, f'plans.approve:{site}', 'success'))
                self.assertEqual(event['after']['plan'], plan)
                self.assertEqual(event['before']['limits'], {'seats': 12, 'projects': 6})
                self.assertNotIn(PASSWORD, json.dumps(event))
                persisted = plans.create_app(self.root / site / 'plans.json')
                self.assertIn(f'<strong>{plan}</strong>', request(persisted, reader, '/' + suffix)[2])
        self.assertEqual(self.catalog.read_bytes(), self.before)
        (self.root / 'library/audit.json').write_text(json.dumps({
            'version': 1, 'name': 'Library', 'events': self.journal.name, 'readers': [self.actor]}))
        audit = auditlog.create_app(self.root / 'library/audit.json')
        self.assertEqual(json.loads(request(audit, self.actor, '/api/events')[2])[0]['action'], 'plans.approve:library')

    def test_confirmation_fresh_authentication_and_scoped_denial(self):
        form, _ = self.preview()
        for user in ('library-plan-reader', 'workshop-plan-approver'):
            for fields in (None, form.fields):
                self.assertEqual(request(self.app, user, form.action, fields)[0], 403)
        for route in ('/', '/catalog', '/history'):
            self.assertEqual(request(self.app, 'workshop-plan-approver', route)[0], 403)
        for fields, code in ((form.fields | {'confirm': 'no'}, 400),
                             (form.fields | {'password': ''}, 403),
                             (form.fields | {'password': 'wrong'}, 403),
                             ({k: v for k, v in form.fields.items() if k != 'confirm'}, 400)):
            self.assertEqual(request(self.app, self.actor, form.action, fields)[0], code)
        self.assertEqual(request(self.app, self.actor, form.action, form.fields, gateway=False)[0], 403)
        self.assertEqual(request(self.app, self.actor, '/change/studio')[0], 404)
        self.assertEqual(request(self.app, self.actor, '/change/studio', form.fields)[0], 403)
        self.assertEqual(request(self.app, self.actor, '/catalog', form.fields)[0], 405)
        other = self.root / 'workshop/plans.json'
        config = json.loads(other.read_text())
        config['readers'].append(self.actor)
        config['approvers'].append(self.actor)
        config['plans'].append('small')
        other.write_text(json.dumps(config))
        self.assertEqual(request(self.apps['workshop'], self.actor, form.action)[0], 200)
        self.assertEqual(request(self.apps['workshop'], self.actor, form.action, form.fields)[0], 403)
        self.assertEqual(json.loads(self.journal.read_text()), [])
        self.assertEqual(json.loads((other.parent / 'plan-history.json').read_text()), [])

    def test_stale_catalog_usage_and_revoked_permission(self):
        form, _ = self.preview()
        source = json.loads(self.before)
        source['plans']['small']['limits']['seats'] = 7
        self.catalog.write_text(json.dumps(source))
        self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 409)
        self.assertIn('limit 12 → 7 (-5); in use: 8; over proposed limit: 1', self.preview()[1])
        self.assertIn('12 seats', request(self.app, self.actor)[2])
        form, _ = self.preview()
        path = self.root / 'library/plans.json'
        config = json.loads(path.read_text())
        config['usage']['seats'] = 7
        path.write_text(json.dumps(config))
        self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 409)
        form, _ = self.preview()
        config['approvers'] = []
        path.write_text(json.dumps(config))
        self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 403)
        self.assertEqual(json.loads(self.journal.read_text()), [])

    def test_conflicting_submissions_commit_once(self):
        form, _ = self.preview()
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: request(self.app, self.actor, form.action, form.fields)[0], range(2)))
        self.assertCountEqual(codes, [303, 409])
        events = json.loads(self.journal.read_text())
        self.assertEqual([event['after']['plan'] for event in events], ['small'])
        self.assertIn('5 seats', request(self.app, self.actor)[2])

    def test_catalog_unavailability_never_changes_current_assignment_or_history(self):
        form, _ = self.preview('/change/small?lang=nl')
        source = json.loads(self.before)
        del source['plans']['small']
        unsupported = json.loads(self.before)
        unsupported['plans']['small']['pricing'] = 10
        for broken in (None, b'{', json.dumps(source).encode(), json.dumps(unsupported).encode()):
            with self.subTest(broken=broken):
                if broken is None:
                    self.catalog.unlink()
                else:
                    self.catalog.write_bytes(broken)
                for path in ('/catalog', '/change', '/change/small'):
                    status, _, body = request(self.app, self.actor, path + '?lang=nl')
                    self.assertEqual(status, 503)
                    self.assertIn('niet beschikbaar', body)
                    self.assertNotIn('<form', body)
                self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 503)
                self.assertEqual(request(self.app, self.actor, '/history')[0], 200)
                self.assertIn('12 seats', request(self.app, self.actor)[2])
                self.assertEqual(json.loads(self.journal.read_text()), [])

    def test_catalog_revisions_do_not_apply_new_limits_until_approved(self):
        updated = json.loads(self.before)
        updated['plans']['team']['limits']['seats'] = 10
        self.catalog.write_text(json.dumps(updated))
        self.assertIn('12 seats', request(self.app, self.actor)[2])
        form, body = self.preview('/change/team')
        self.assertIn('limit 12 → 10 (-2)', body)
        self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 303)
        self.assertIn('10 seats', request(self.app, self.actor)[2])
        self.assertIn('12 seats', request(self.apps['workshop'], 'workshop-plan-reader')[2])

    def test_no_journal_no_approval(self):
        form, _ = self.preview()
        self.journal.unlink()
        self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 503)
        self.assertFalse(self.journal.exists())
