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
import feedback

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
PASSWORD = 'synthetic-only'


class Forms(HTMLParser):
    def __init__(self, body):
        super().__init__()
        self.forms = {}
        self.current = None
        self.feed(body)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'form':
            self.current = {}
        elif tag == 'input' and a.get('type') == 'hidden':
            self.current[a['name']] = a['value']

    def handle_endtag(self, tag):
        if tag == 'form':
            self.forms[self.current.get('action', 'submit')] = self.current


def request(app, user, path, fields=None, **extra):
    route, _, query = path.partition('?')
    raw = urlencode(fields or {}).encode()
    env = {'REQUEST_METHOD': 'POST' if fields is not None else 'GET', 'PATH_INFO': route, 'QUERY_STRING': query,
           'CONTENT_TYPE': 'application/x-www-form-urlencoded', 'CONTENT_LENGTH': str(len(raw)),
           'wsgi.input': io.BytesIO(raw), **extra}
    if user:
        env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
    gateway = feedback.feedback_gateway(app, user or 'test-member', PASSWORD, catalog=feedback.MESSAGES)
    result = []
    body = b''.join(gateway(env, lambda status, headers: result.append(int(status[:3])))).decode()
    return result[0], body


class Feedback(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.now = 1800000000
        self.apps = {}
        for site in ('library', 'workshop'):
            shutil.copytree(EXAMPLES / site, self.root / site)
            self.apps[site] = feedback.create_app(self.root / site / 'feedback.json', clock=lambda: self.now)
        self.app = self.apps['library']
        self.site = self.root / 'library'
        self.path = '/inbox/library-index'
        self.user = 'catalog-reviewer'
        self.journal = self.site / 'feedback-journal.json'
        self.proof = self.site / 'feedback-evidence.json'
        self.policy = self.site / 'feedback-policy.json'

    def form(self, action, user=None, route=None, app=None):
        code, body = request(app or self.app, user, route or self.path)
        self.assertEqual(code, 200)
        fields = Forms(body).forms[action]
        if action != 'submit':
            fields.update(password=PASSWORD, confirm='yes')
        if action == 'decide':
            fields.update(classification='idea', decision='defer')
        return fields

    def test_submit_inspect_classify_and_decide_in_each_solution_and_language(self):
        for site, prefix in [('library', 'catalog'), ('workshop', 'workshop')]:
            app = self.apps[site]
            member, reviewer = prefix + '-member', prefix + '-reviewer'
            journal = self.root / site / 'feedback-journal.json'
            for lang, path, user in [('nl', '/public', None), ('en', '/', member)]:
                route = path + '?lang=' + lang
                m = feedback.MESSAGES[lang]
                fields = self.form('submit', user, route, app) | dict(message='Synthetic <note>', proposal='Trial proposal', attachment='private-sample.txt')
                code, receipt = request(app, user, route, fields)
                self.assertEqual(code, 201)
                self.assertIn(m['receipt'], receipt)
                self.assertNotIn('private-sample', receipt + journal.read_text())
                rid = json.loads(journal.read_text())[-1]['action'].split(':')[1]
                self.assertNotIn(rid, receipt)
                self.assertIn('Synthetic &lt;note&gt;', request(app, reviewer, '/inbox?lang='+lang)[1])
                detail = '/inbox/' + rid + '?lang=' + lang
                code, body = request(app, reviewer, detail)
                self.assertEqual(code, 200)
                for label in ('redacted', 'pending', 'unverified'):
                    self.assertIn(m[label], body)
                self.assertIn('Trial proposal', body)
                decision = self.form('decide', reviewer, detail, app) | {'decision': 'accept'}
                self.assertEqual(request(app, reviewer, detail, decision)[0], 303)
                body = request(app, reviewer, detail)[1]
                for label in ('idea', 'accept', 'unverified'):
                    self.assertIn(m[label], body)
                audit = auditlog.create_app(self.root / site / 'feedback-audit.json')
                code, rows = request(audit, prefix + '-auditor', '/api/events')
                self.assertEqual(code, 200)
                self.assertIn('feedback.decide:'+rid, rows)
                for private in ('Synthetic <note>', 'Trial proposal', 'private-sample', PASSWORD):
                    self.assertNotIn(private, rows)
                self.assertEqual(request(app, member, detail)[0], 403)
                other = 'library' if site == 'workshop' else 'workshop'
                self.assertEqual(request(self.apps[other], reviewer, detail)[0], 403)

    def test_solution_wide_public_quota_survives_restart_and_expires_at_boundary(self):
        config = self.site / 'feedback.json'
        def submit(i):
            form = self.form('submit', None, '/public') | {'message': 'Quota check'}
            return request(self.app, None, '/public', form, REMOTE_ADDR=f'192.0.2.{i}')[0]
        with ThreadPoolExecutor(max_workers=5) as pool:
            self.assertEqual(sorted(pool.map(submit, range(5))), [201, 201, 201, 429, 429])
        self.app = feedback.create_app(config, clock=lambda: self.now)
        self.now += 59
        self.assertEqual(submit(6), 429)
        member = 'catalog-member'
        self.assertEqual(request(self.app, member, '/', self.form('submit', member, '/') | {'message': 'Member check'})[0], 201)
        other = self.apps['workshop']
        self.assertEqual(request(other, None, '/public', self.form('submit', None, '/public', other) | {'message': 'Other check'})[0], 201)
        self.now += 1
        self.assertEqual(submit(7), 201)
        config.write_text(json.dumps(json.loads(config.read_text()) | {'public_intake': False}))
        self.assertEqual(request(feedback.create_app(config), None, '/public')[0], 403)

    def test_unauthorized_requests_and_malformed_or_oversized_submissions_are_not_saved(self):
        before = self.journal.read_bytes()
        self.assertEqual(request(self.app, None, '/inbox', HTTP_REMOTE_USER=self.user)[0], 401)
        self.assertEqual(request(self.app, 'workshop-member', '/')[0], 403)
        member = 'catalog-member'
        private = self.form('submit', member, '/') | {'message': 'Synthetic'}
        self.assertEqual(request(self.app, None, '/public', private)[0], 403)
        for changes in [{'message': ' '}, {'message': 'x' * 2001}, {'proposal': 'x' * 1001}, {'synthetic': 'yes'}]:
            self.assertEqual(request(self.app, member, '/', private | changes)[0], 400)
        for env in [{'CONTENT_TYPE': 'multipart/form-data'}, {'CONTENT_LENGTH': str(feedback.MAX_FORM + 1)}]:
            self.assertEqual(request(self.app, member, '/', private, **env)[0], 400)
        form = self.form('decide', self.user)
        for override, status in [({'password': 'incorrect'}, 403), ({'confirm': 'no'}, 400), ({'decision': 'execute'}, 400)]:
            self.assertEqual(request(self.app, self.user, self.path, form | override)[0], status)
        self.assertEqual(request(self.app, 'catalog-steward', self.path, form)[0], 403)
        self.assertEqual(request(self.app, member, self.path, form)[0], 403)
        self.assertEqual(self.journal.read_bytes(), before)

    def test_conflicting_decisions_from_independent_workers_have_one_winner(self):
        other = feedback.create_app(self.site / 'feedback.json')
        jobs = [(self.app, self.form('decide', self.user)), (other, self.form('decide', self.user, app=other) | {'decision': 'decline'})]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda job: request(job[0], self.user, self.path, job[1])[0], jobs))
        self.assertEqual(sorted(results), [303, 409])
        events = json.loads(self.journal.read_text())
        self.assertEqual(events[-1]['decision'], jobs[results.index(303)][1]['decision'])
        self.assertEqual(events[-1]['version'], 3)

    def test_evidence_must_be_current_passing_and_independent_even_after_link(self):
        source = json.loads(self.proof.read_text())
        form = self.form('link', self.user)
        for override in ({'verifier': self.user}, {'result': 'failed'}, {'review': '0'*64}):
            self.proof.write_text(json.dumps({'library-index': source['library-index'] | override}))
            self.assertEqual(request(self.app, self.user, self.path, form)[0], 409)
            self.assertNotIn('link', Forms(request(self.app, self.user, self.path)[1]).forms)
        self.proof.write_text(json.dumps(source))
        before = self.proof.read_bytes()
        self.assertEqual(request(self.app, self.user, self.path, form)[0], 303)
        self.assertEqual(self.proof.read_bytes(), before)
        self.assertIn('Verified delivery · linked evidence', request(self.app, self.user, self.path)[1])
        self.proof.unlink()
        code, body = request(self.app, self.user, self.path)
        self.assertEqual(code, 503)
        self.assertNotIn('Verified delivery · linked evidence', body)
        self.assertIn('Evidence is unavailable', body)
        self.proof.write_bytes(before)
        form = self.form('decide', self.user) | {'decision': 'accept'}
        self.assertEqual(request(self.app, self.user, self.path, form)[0], 303)
        self.assertIn('Delivery has not been independently verified', request(self.app, self.user, self.path)[1])

    def test_erase_only_allowlisted_fixture_with_fresh_authorization_and_keep_audit(self):
        steward = 'catalog-steward'
        form = self.form('erase', steward)
        self.assertEqual(request(self.app, self.user, self.path, form)[0], 403)
        self.assertEqual(request(self.app, steward, self.path, form | {'password': ''})[0], 403)
        self.policy.write_text('{"synthetic_erasures":[]}')
        self.assertEqual(request(self.app, steward, self.path, form)[0], 403)
        self.policy.unlink()
        self.assertEqual(request(self.app, steward, self.path, form)[0], 503)
        self.assertNotIn('erase', Forms(request(self.app, steward, self.path)[1]).forms)
        other = self.root / 'workshop/feedback-journal.json'
        before = other.read_bytes()
        self.assertEqual(request(self.app, None, '/public', self.form('submit', None, '/public') | {'message': 'Keep this trial'})[0], 201)
        rid = json.loads(self.journal.read_text())[-1]['action'].partition(':')[2]
        self.policy.write_text(json.dumps({'synthetic_erasures':['library-index', rid]}))
        self.assertNotIn('erase', Forms(request(self.app, steward, '/inbox/'+rid)[1]).forms)
        self.assertEqual(request(self.app, steward, '/inbox/'+rid, form)[0], 403)
        self.assertEqual(request(self.app, steward, self.path, form)[0], 303)
        self.assertEqual(request(self.app, steward, self.path)[0], 404)
        self.assertIn('Keep this trial', request(self.app, steward, '/inbox')[1])
        erased = self.journal.read_text()
        self.assertNotIn('last shelf', erased)
        self.assertNotIn('final shelf', erased)
        self.assertIn('feedback.erase:library-index', erased)
        self.assertIn('feedback.decide:library-index', erased)
        self.assertEqual(before, other.read_bytes())

    def test_missing_corrupt_or_redirected_sources_do_not_become_empty_success(self):
        form = self.form('link', self.user)
        external = self.root / 'workshop/feedback-evidence.json'
        self.proof.unlink()
        self.proof.symlink_to(external)
        self.assertEqual(request(self.app, self.user, self.path, form)[0], 503)
        form = self.form('submit', None, '/public') | {'message': 'Unavailable trial'}
        self.journal.unlink()
        self.assertEqual(request(self.app, self.user, '/inbox')[0], 503)
        self.assertEqual(request(self.app, None, '/public', form)[0], 503)
        self.assertFalse(self.journal.exists())
        for corrupt in ['{}', '[null]', '[{"time":"invalid"}]']:
            self.journal.write_text(corrupt)
            self.assertEqual(request(self.app, None, '/public', form)[0], 503)
            self.assertEqual(self.journal.read_text(), corrupt)
