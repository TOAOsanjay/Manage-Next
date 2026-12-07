import base64
import io
import json
import shutil
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import auditlog
import promotional_credits as credits

EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
PASSWORD = 'local-synthetic-test'
NOW = datetime(2026, 12, 8, 23, 59, 59, tzinfo=timezone.utc)
CREATED = 'finance.promotional-credit.created'
REDEEMED = 'finance.promotional-credit.redeemed'
DEACTIVATED = 'finance.promotional-credit.deactivated'


class Form(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.action = None
        self.fields = {'confirm': 'yes', 'password': PASSWORD}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'form':
            self.action = attrs['action']
        if tag == 'input' and attrs.get('type') == 'hidden':
            self.fields[attrs['name']] = attrs['value']


def request(app, user, path='/', fields=None, *, gateway=True, method=None):
    route, _, query = path.partition('?')
    raw = urlencode(fields or {}).encode()
    env = {'REQUEST_METHOD': method or ('GET' if fields is None else 'POST'), 'PATH_INFO': route,
           'QUERY_STRING': query, 'CONTENT_TYPE': 'application/x-www-form-urlencoded',
           'CONTENT_LENGTH': str(len(raw)), 'wsgi.input': io.BytesIO(raw), 'HTTP_REMOTE_USER': 'library-reader'}
    if gateway:
        if user is not None:
            env['HTTP_AUTHORIZATION'] = 'Basic ' + base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
        app = auditlog.local_login(app, user or 'library-reader', PASSWORD)
    elif user is not None:
        env['REMOTE_USER'] = user
    result = []
    body = b''.join(app(env, lambda status, headers: result.append((int(status[:3]), dict(headers))))).decode()
    return *result[0], body


class PromotionalCredits(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.apps = {}
        for site in ('library', 'workshop'):
            example = self.root / site
            example.mkdir()
            for filename in ('promotional-credits.json', 'promotional-credit-events.json', 'finance.json',
                             f'{site}-finance.json'):
                shutil.copyfile(EXAMPLES / site / filename, example / filename)
            self.apps[site] = credits.create_app(example / 'promotional-credits.json')
        clock = patch.object(credits, 'datetime', wraps=datetime)
        self.clock = clock.start()
        self.clock.now.return_value = NOW
        self.addCleanup(clock.stop)
        self.site = self.root / 'library'
        self.journal = self.site / 'promotional-credit-events.json'
        self.finance = self.site / 'library-finance.json'
        self.actor = 'library-reader'
        self.app = self.apps['library']

    def form(self, route, *, site='library', user=None):
        status, _, text = request(self.apps[site], user or f'{site}-reader', route)
        self.assertEqual(status, 200, text)
        form = Form(text)
        self.assertEqual(form.action, route)
        return form

    def create(self, code='winter', *, site='library', lang='', amount='300', uses='2', expires='2026-12-09'):
        route = '/create' + lang
        form = self.form(route, site=site)
        return request(self.apps[site], f'{site}-reader', route, form.fields | {
            'credit': code, 'amount_minor': amount, 'max_uses': uses, 'expires_on': expires})

    def redeem(self, transaction, code='winter', *, site='library', lang=''):
        route = f'/redeem/{code}{lang}'
        form = self.form(route, site=site)
        return request(self.apps[site], f'{site}-reader', route, form.fields | {'transaction': transaction})

    def test_bilingual_lifecycle_isolated_and_audit_compatible(self):
        for site, lang, currency, transaction, title, deactivated in (
                ('library', '', 'USD', 'sample-membership', 'Redemption history', 'Deactivated'),
                ('workshop', '?lang=nl', 'EUR', 'sample-start', 'Inwisselgeschiedenis', 'Gedeactiveerd')):
            with self.subTest(site=site):
                app, actor = self.apps[site], f'{site}-reader'
                directory = self.root / site
                source = directory / f'{site}-finance.json'
                before = source.read_bytes()
                observer = f'{site}-credit-observer'
                status, _, overview = request(app, observer, '/' + lang)
                self.assertEqual(status, 200)
                self.assertNotIn('href="/create', overview)
                status, headers, _ = self.create(site=site, lang=lang)
                self.assertEqual((status, headers['Location']), (303, '/' + lang + '#winter'))
                other_transaction = 'sample-start' if site == 'library' else 'sample-membership'
                self.assertEqual(self.redeem(other_transaction, site=site, lang=lang)[0], 400)
                status, headers, _ = self.redeem(transaction, site=site, lang=lang)
                self.assertEqual((status, headers['Location']), (303, '/history' + lang))
                form = self.form('/deactivate/winter' + lang, site=site)
                self.assertEqual(request(app, actor, form.action, form.fields)[0], 303)
                _, _, body = request(app, observer, '/' + lang)
                self.assertIn(deactivated, body)
                self.assertIn(currency, body)
                self.assertNotIn('href="/redeem', body)
                self.assertEqual(request(app, actor, '/redeem/winter' + lang)[0], 409)
                self.assertEqual(request(app, actor, form.action)[0], 409)
                self.assertEqual(self.create(site=site, lang=lang)[0], 409)
                persisted = credits.create_app(directory / 'promotional-credits.json')
                _, _, body = request(persisted, observer, headers['Location'])
                self.assertIn(f'<html lang="{"nl" if lang else "en"}">', body)
                self.assertIn(title, body)
                self.assertIn(transaction, body)
                self.assertIn('300', body)
                self.assertIn(actor, body)
                self.assertIn('2026-12-08T23:59:59Z', body)
                self.assertNotIn(other_transaction, body)
                self.assertEqual(source.read_bytes(), before)
                config = directory / 'credit-audit.json'
                config.write_text(json.dumps({'version': 1, 'name': site, 'readers': [observer],
                                              'events': self.journal.name}))
                audit = auditlog.create_app(config)
                status, _, payload = request(audit, observer, '/api/events')
                self.assertEqual(status, 200)
                events = json.loads(payload)
                self.assertCountEqual([event['action'] for event in events], [CREATED, REDEEMED, DEACTIVATED])
                self.assertTrue(all(event['outcome'] == 'success' and event['actor'] == actor for event in events))
                stored = (directory / self.journal.name).read_text()
                self.assertNotIn(PASSWORD, stored)
                self.assertNotIn(form.fields['csrf'], stored)

    def test_every_mutation_checks_scope_confirmation_csrf_and_fresh_authentication(self):
        self.assertEqual(self.create()[0], 303)
        baseline = self.journal.read_bytes()
        for route, payload in (
                ('/create', {'credit': 'spring', 'amount_minor': '300', 'max_uses': '2', 'expires_on': '2026-12-10'}),
                ('/deactivate/winter', {}), ('/redeem/winter', {'transaction': 'sample-membership'})):
            with self.subTest(route=route):
                form = self.form(route)
                fields = form.fields | payload
                for outsider in ('workshop-reader', 'library-credit-observer'):
                    self.assertEqual(request(self.app, outsider, route)[0], 403)
                    self.assertEqual(request(self.app, outsider, route, fields)[0], 403)
                self.assertEqual(request(self.app, None, route, gateway=False)[0], 403)
                self.assertEqual(request(self.app, None, route, fields)[0], 401)
                for key, value, expected in (('confirm', 'no', 400), ('password', 'wrong', 403),
                                             ('password', '', 403), ('csrf', '0' * 64, 403)):
                    self.assertEqual(request(self.app, self.actor, route, fields | {key: value})[0], expected)
                absent = fields.copy()
                del absent['confirm']
                self.assertEqual(request(self.app, self.actor, route, absent)[0], 400)
                self.assertEqual(request(self.app, self.actor, route, fields, gateway=False)[0], 403)
                self.assertEqual(request(self.app, self.actor, route, fields, method='PUT')[0], 405)
        self.assertEqual(request(self.app, 'workshop-reader', '/history')[0], 403)
        self.assertEqual(request(self.app, self.actor, '/history', {})[0], 405)
        self.assertEqual(self.journal.read_bytes(), baseline)

    def test_tokens_bind_to_user_action_solution_and_state(self):
        self.assertEqual(self.create()[0], 303)
        form = self.form('/deactivate/winter')
        wrong_action = form.fields | {'transaction': 'sample-membership'}
        self.assertEqual(request(self.app, self.actor, '/redeem/winter', wrong_action)[0], 403)
        for config in (self.site / 'promotional-credits.json', self.root / 'workshop/promotional-credits.json'):
            current = json.loads(config.read_bytes())
            current['readers'].extend([self.actor, 'another-manager'])
            current['managers'].extend([self.actor, 'another-manager'])
            config.write_text(json.dumps(current))
        self.assertEqual(request(self.app, 'another-manager', form.action, form.fields)[0], 403)
        self.assertEqual(request(self.apps['workshop'], self.actor, form.action, form.fields)[0], 403)
        self.assertEqual(self.redeem('sample-membership')[0], 303)
        self.assertEqual(request(self.app, self.actor, form.action, form.fields)[0], 409)
        self.assertEqual([event['action'] for event in json.loads(self.journal.read_bytes())], [CREATED, REDEEMED])

    def test_manager_and_redeemer_grants_are_independent_and_revocation_applies(self):
        config = self.site / 'promotional-credits.json'
        current = json.loads(config.read_bytes())
        manager = 'library-credit-observer'
        current['managers'] = [manager]
        config.write_text(json.dumps(current))
        form = self.form('/create', user=manager)
        fields = form.fields | {'credit': 'winter', 'amount_minor': '300', 'max_uses': '2', 'expires_on': '2026-12-10'}
        self.assertEqual(request(self.app, self.actor, '/create')[0], 403)
        self.assertEqual(request(self.app, manager, '/create', fields)[0], 303)
        self.assertEqual(request(self.app, manager, '/redeem/winter')[0], 403)
        form = self.form('/redeem/winter')
        current['redeemers'] = []
        config.write_text(json.dumps(current))
        self.assertEqual(request(self.app, self.actor, form.action, form.fields |
                                 {'transaction': 'sample-membership'})[0], 403)
        self.assertEqual([event['action'] for event in json.loads(self.journal.read_bytes())], [CREATED])

    def test_expiry_limits_eligibility_and_transaction_uniqueness(self):
        for options in ({'amount': '501'}, {'amount': '0'}, {'uses': '4'}, {'uses': '0'},
                        {'expires': '2026-12-08'}, {'expires': '2026-12-07'}, {'expires': '2027-01-08'},
                        {'expires': '2026-02-31'}):
            with self.subTest(options=options):
                self.assertEqual(self.create(**options)[0], 400)
        self.assertEqual(self.create(amount='500', uses='1')[0], 303)
        self.assertEqual(self.create('spring', uses='3', expires='2027-01-07')[0], 303)
        baseline = self.journal.read_bytes()
        self.assertEqual(self.redeem('sample-supplies')[0], 400)
        self.assertEqual(self.redeem('missing')[0], 400)
        self.assertEqual(self.journal.read_bytes(), baseline)
        self.assertEqual(self.redeem('sample-membership')[0], 303)
        self.assertIn('Redemption limit reached', request(self.app, self.actor)[2])
        self.assertEqual(request(self.app, self.actor, '/redeem/winter')[0], 409)
        self.assertIn('already redeemed', self.redeem('sample-membership', 'spring')[2])
        self.assertEqual(self.create('leap')[0], 303)
        form = self.form('/redeem/leap')
        before_expiry = self.journal.read_bytes()
        self.clock.now.return_value = NOW + timedelta(seconds=1)
        status, _, text = request(self.app, self.actor, form.action, form.fields | {'transaction': 'missing'})
        self.assertEqual(status, 409)
        self.assertIn('has expired', text)
        self.assertEqual(self.journal.read_bytes(), before_expiry)
        self.assertEqual(self.create(site='workshop', amount='401', expires='2026-12-10')[0], 303)
        self.assertEqual(self.redeem('sample-next', site='workshop')[0], 400)

    def test_two_concurrent_redemptions_for_same_transaction_commit_once(self):
        self.assertEqual(self.create()[0], 303)
        self.assertEqual(self.create('spring')[0], 303)
        forms = [self.form(f'/redeem/{key}') for key in ('winter', 'spring')]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda form: request(self.app, self.actor, form.action, form.fields |
                                                        {'transaction': 'sample-membership'})[0], forms))
        self.assertCountEqual(results, [303, 409])
        events = json.loads(self.journal.read_bytes())
        self.assertEqual([event['action'] for event in events], [CREATED, CREATED, REDEEMED])
        history = request(self.app, self.actor, '/history')[2]
        self.assertEqual(history.count('sample-membership'), 1)

    def test_failed_writes_do_not_change_state_audit_or_finance_source(self):
        self.assertEqual(self.create()[0], 303)
        baseline = self.journal.read_bytes()
        finance = self.finance.read_bytes()
        listing = set(self.site.iterdir())
        for route, payload in (
                ('/create', {'credit': 'spring', 'amount_minor': '300', 'max_uses': '2', 'expires_on': '2026-12-10'}),
                ('/deactivate/winter', {}), ('/redeem/winter', {'transaction': 'sample-membership'})):
            form = self.form(route + '?lang=nl')
            with self.subTest(route=route), patch.object(Path, 'replace', side_effect=OSError('synthetic disk error')):
                status, _, body = request(self.app, self.actor, form.action, form.fields | payload)
                self.assertEqual(status, 503)
                self.assertIn('niet opgeslagen', body)
            self.assertEqual(self.journal.read_bytes(), baseline)
            self.assertEqual(self.finance.read_bytes(), finance)
            self.assertEqual(set(self.site.iterdir()), listing)
        self.assertEqual(self.redeem('sample-membership')[0], 303)

    def test_bad_sources_and_missing_journal_fail_closed(self):
        self.assertEqual(self.create()[0], 303)
        baseline = self.journal.read_bytes()
        form = self.form('/redeem/winter')
        data = json.loads(self.finance.read_bytes())
        data['entries'].append(data['entries'][0])
        self.finance.write_text(json.dumps(data))
        self.assertEqual(request(self.app, self.actor, form.action, form.fields |
                                 {'transaction': 'sample-membership'})[0], 503)
        self.assertEqual(self.journal.read_bytes(), baseline)
        self.assertEqual(request(self.app, self.actor, '/history')[0], 200)
        self.journal.unlink()
        self.assertEqual(request(self.app, self.actor)[0], 503)
        self.assertEqual(request(self.app, self.actor, form.action, form.fields |
                                 {'transaction': 'sample-membership'})[0], 503)
        self.assertFalse(self.journal.exists())
        self.assertEqual(self.create(site='workshop')[0], 303)
        foreign = self.root / 'workshop' / self.journal.name
        self.journal.write_bytes(foreign.read_bytes())
        self.assertEqual(request(self.app, self.actor, '/history')[0], 503)
        original_config = self.site / 'promotional-credits.json'
        config = json.loads(original_config.read_bytes())
        config['mode'] = 'production'
        original_config.write_text(json.dumps(config))
        with self.assertRaises(ValueError):
            credits.create_app(original_config)
