import io
import json
import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from personal_profile import create_app


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
FIXTURES = ('personal-profile.json', 'personal-names.json', 'personal-activity.json')


class Form(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.fields = {}
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input':
            self.fields[attrs['name']] = attrs['value']


def request(app, user, path='/', *, form=None, method=None, **headers):
    url = urlsplit(path)
    payload = urlencode(form, doseq=True).encode() if form is not None else b''
    env = {'SCRIPT_NAME': '', 'PATH_INFO': url.path, 'QUERY_STRING': url.query,
           'REQUEST_METHOD': method or ('POST' if form is not None else 'GET'),
           'wsgi.input': io.BytesIO(payload), **headers}
    if form is not None:
        env.update(CONTENT_LENGTH=str(len(payload)), CONTENT_TYPE='application/x-www-form-urlencoded')
    if user is not None:
        env['REMOTE_USER'] = user
    setup_testing_defaults(env)
    result = []
    response = app(env, lambda status, fields: result.extend((int(status[:3]), dict(fields))))
    try:
        return result[0], b''.join(response).decode(), result[1]
    finally:
        response.close()


class PersonalProfile(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for solution in ('workshop', 'library'):
            folder = self.root / solution
            folder.mkdir()
            for name in FIXTURES:
                shutil.copyfile(EXAMPLES / solution / name, folder / name)

    def app(self, solution='workshop'):
        return validator(create_app(self.root / solution / FIXTURES[0]))

    def source(self, name, solution='workshop'):
        return self.root / solution / name

    def form(self, app, user='workshop-member', path='/'):
        code, page, _ = request(app, user, path)
        self.assertEqual(code, 200)
        return Form(page).fields

    def test_localized_read_and_persistent_update_in_both_solutions(self):
        for solution, prefix, own, peer, date, path, other, label, saved, name in (
                ('workshop', 'workshop', 'Bench Member', 'Bench Guest', '2026-01-09', '/', '/?lang=nl',
                 'Save display name', 'Display name saved.', '  Test & &lt;name&gt;  '),
                ('library', 'catalog', 'Catalog Member', 'Catalog Guest', '2026-02-12', '/?lang=nl', '/',
                 'Weergavenaam opslaan', 'Weergavenaam opgeslagen.', 'Oefennaam Één')):
            with self.subTest(solution=solution):
                app, user = self.app(solution), f'{prefix}-member'
                code, page, headers = request(app, user, path)
                self.assertEqual(code, 200)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                self.assertIn(f'href="{other}"', page)
                self.assertIn(label, page)
                self.assertIn(date, page)
                self.assertNotIn(peer, page)
                self.assertEqual(Form(page).fields['display_name'], own)
                fields = Form(page).fields | {'display_name': name}
                code, _, headers = request(app, user, path, form=fields)
                self.assertEqual(code, 303)
                code, page, _ = request(self.app(solution), user, headers['Location'])
                self.assertEqual(code, 200)
                self.assertIn(saved, page)
                self.assertEqual(Form(page).fields['display_name'], name.strip())
                if solution == 'workshop':
                    self.assertIn('Test &amp; &amp;lt;name&amp;gt;', page)
                self.assertEqual(self.form(app, f'{prefix}-guest')['display_name'], peer)
                self.assertEqual(request(app, 'catalog-member' if prefix == 'workshop' else 'workshop-member')[0], 403)

    def test_account_selectors_and_foreign_tokens_fail_even_during_outages(self):
        app = self.app()
        owner, peer = 'workshop-member', 'workshop-guest'
        malicious_selection = '/?account=workshop-guest'
        owner_fields = self.form(app, owner) | {'display_name': 'Not saved'}
        peer_fields = self.form(app, peer) | {'display_name': 'Not saved'}
        profiles = self.source(FIXTURES[1])
        baseline = profiles.read_bytes()
        for outage in (False, True):
            with self.subTest(outage=outage):
                if outage:
                    profiles.unlink()
                    self.source(FIXTURES[2]).unlink()
                for target, code, method, fields in (
                        (malicious_selection, 400, 'GET', None),
                        (malicious_selection, 400, 'POST', owner_fields),
                        ('/accounts/workshop-guest', 404, 'GET', None),
                        ('/accounts/workshop-guest', 404, 'POST', owner_fields),
                        ('/', 400, 'POST', owner_fields | {'account': peer}),
                        ('/', 400, 'POST', {key: value for key, value in owner_fields.items() if key != 'csrf'}),
                        ('/', 403, 'POST', peer_fields),
                        ('/', 403, 'POST', owner_fields | {'csrf': '0' * 64}),
                        ('/', 403, 'POST', owner_fields | {'revision': peer_fields['revision']})):
                    status, body, _ = request(app, owner, target, method=method, form=fields)
                    self.assertEqual(status, code)
                    self.assertNotIn('Bench Guest', body)
                    self.assertNotIn('2026-01-11', body)
                for user in (None, 'catalog-member'):
                    for fields in (None, owner_fields):
                        status, body, _ = request(app, user, '/?lang=nl', form=fields, HTTP_REMOTE_USER=owner)
                        self.assertEqual(status, 403)
                        self.assertNotIn('Bench Member', body)
                if outage:
                    self.assertFalse(profiles.exists())
                else:
                    self.assertEqual(profiles.read_bytes(), baseline)

    def test_activity_is_scoped_ordered_minimal_and_bounded(self):
        activity = self.source(FIXTURES[2])
        data = json.loads(activity.read_text())
        data['workshop-member'] = [
            {'date': f'2026-03-{day:02d}', 'kind': 'sign_in', 'detail': 'PRIVATE IP ADDRESS'}
            for day in range(1, 13)
        ] + [{'date': '2026-04-01', 'kind': 'admin_only'}]
        activity.write_text(json.dumps(data))
        app = self.app()
        code, page, _ = request(app, 'workshop-member', '/?lang=nl')
        self.assertEqual(code, 200)
        self.assertEqual(page.count('<time '), 10)
        self.assertLess(page.index('2026-03-12'), page.index('2026-03-03'))
        for hidden in ('2026-03-02', '2026-04-01', '2026-01-11', 'admin_only', 'PRIVATE IP ADDRESS', 'Bench Guest'):
            self.assertNotIn(hidden, page)
        self.assertIn('· Aangemeld', page)
        code, page, _ = request(self.app('library'), 'catalog-guest')
        self.assertEqual(code, 200)
        self.assertIn('No recent activity recorded.', page)
        self.assertNotIn('2026-02-12', page)

    def test_each_source_failure_is_visible_and_activity_does_not_block_saving(self):
        app = self.app()
        form = self.form(app) | {'display_name': 'Local Update'}
        activity = self.source(FIXTURES[2])
        events = activity.read_bytes()
        activity.unlink()
        code, page, _ = request(app, 'workshop-member')
        self.assertEqual(code, 503)
        self.assertIn('Recent activity is temporarily unavailable.', page)
        self.assertEqual(Form(page).fields['display_name'], 'Bench Member')
        code, _, headers = request(app, 'workshop-member', form=form)
        self.assertEqual(code, 303)
        code, page, _ = request(app, 'workshop-member', headers['Location'])
        self.assertEqual(code, 503)
        self.assertIn('Display name saved.', page)
        self.assertEqual(Form(page).fields['display_name'], 'Local Update')
        activity.write_bytes(events)
        profiles = self.source(FIXTURES[1])
        form = self.form(app)
        profiles.write_text('{')
        code, page, _ = request(app, 'workshop-member', '/?lang=nl')
        self.assertEqual(code, 503)
        self.assertIn('Je profiel is tijdelijk niet beschikbaar.', page)
        self.assertIn('2026-01-09', page)
        self.assertNotIn('2026-01-11', page)
        self.assertNotIn('<form', page)
        code, page, _ = request(app, 'workshop-member', '/?lang=nl', form=form)
        self.assertEqual(code, 503)
        self.assertIn('De weergavenaam is niet opgeslagen.', page)
        self.assertEqual(profiles.read_text(), '{')

    def test_stale_forms_do_not_overwrite_new_names_or_affect_another_account(self):
        app = self.app()
        owner, peer = 'workshop-member', 'workshop-guest'
        first, other = self.form(app, owner), self.form(app, peer)
        for invalid in ('  ', 'a\nb', 'x' * 81):
            code, page, _ = request(app, owner, '/?lang=nl', form=first | {'display_name': invalid})
            self.assertEqual(code, 400)
            self.assertIn('aria-invalid="true"', page)
            self.assertIn('Vul een weergavenaam', page)
        self.assertEqual(self.form(app, owner)['display_name'], 'Bench Member')
        self.assertEqual(request(app, owner, form=first | {'display_name': '<Local & Safe>'})[0], 303)
        code, page, _ = request(app, owner, '/')
        self.assertEqual(code, 200)
        self.assertIn('&lt;Local &amp; Safe&gt;', page)
        self.assertNotIn('<Local & Safe>', page)
        self.assertEqual(request(app, owner, form=first | {'display_name': 'Stale'})[0], 409)
        self.assertEqual(request(app, peer, form=other | {'display_name': 'Peer Update'})[0], 303)
        self.assertEqual(self.form(app, owner)['display_name'], '<Local & Safe>')
        self.assertEqual(self.form(app, peer)['display_name'], 'Peer Update')

    def test_same_account_in_another_solution_cannot_reuse_form(self):
        for filename in FIXTURES[:2]:
            solution = self.source(filename, 'library')
            data = json.loads(solution.read_text())
            if filename == FIXTURES[0]:
                data['readers'].append('workshop-member')
            else:
                data['workshop-member'] = 'Bench Member'
            solution.write_text(json.dumps(data))
        library = self.app('library')
        fields = self.form(self.app()) | {'display_name': 'Unexpected update'}
        self.assertEqual(request(library, 'workshop-member', form=fields)[0], 403)
        self.assertEqual(self.form(library)['display_name'], 'Bench Member')
