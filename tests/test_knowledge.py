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

from knowledge import create_app


ROOT = Path(__file__).resolve().parents[1]
API = '/api/knowledge'


class FormTokens(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.fields = {}
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and attrs.get('type') == 'hidden':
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
    response = app(env, lambda status, response_headers: result.extend((int(status[:3]), dict(response_headers))))
    try:
        return result[0], b''.join(response).decode(), result[1]
    finally:
        response.close()


class KnowledgeCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.solutions = {}
        for solution in ('workshop', 'library'):
            folder = Path(tmp.name, solution)
            folder.mkdir()
            for filename in ('knowledge.json', 'support-catalog.json'):
                shutil.copyfile(ROOT / 'examples' / solution / filename, folder / filename)
            self.solutions[solution] = folder

    def app(self, solution):
        return validator(create_app(self.solutions[solution] / 'knowledge.json'))

    def source(self, solution='workshop'):
        return self.solutions[solution] / 'support-catalog.json'

    def form(self, app, user='workshop-editor', path='/edit', **updates):
        code, page, _ = request(app, user, path)
        self.assertEqual(code, 200)
        return FormTokens(page).fields | {
            'kind': 'template', 'audience': 'customer', 'status': 'draft',
            'en_title': 'A practice response', 'en_body': 'First line\r\nSecond line',
            'nl_title': 'Een oefenantwoord', 'nl_body': 'Eerste regel\nTweede regel',
        } | updates

    def test_audiences_and_publication_on_html_and_api_in_both_languages(self):
        examples = [
            ('workshop', 'workshop', ('bench-booking', 'bench-confirmation'), 'bench-checklist', 'bench-transfer',
             ('Book a workbench', 'Reserveer een werkbank')),
            ('library', 'catalog', ('practice-return', 'return-confirmation'), 'return-review', 'practice-renewal',
             ('Return a practice book', 'Lever een oefenboek in')),
        ]
        for solution, prefix, public, internal, draft, titles in examples:
            app = self.app(solution)
            source = json.loads(self.source(solution).read_text(encoding='utf-8'))
            for role, expected in (('customer', public), ('support', public + (internal,)),
                                   ('editor', public + (internal, draft))):
                user = f'{prefix}-{role}'
                for lang, title in zip(('en', 'nl'), titles):
                    with self.subTest(solution=solution, role=role, lang=lang):
                        query = f'?lang={lang}'
                        code, data, headers = request(app, user, API + query)
                        self.assertEqual(code, 200)
                        self.assertEqual(headers['Cache-Control'], 'no-store')
                        self.assertEqual([entry['id'] for entry in json.loads(data)], list(expected))
                        code, page, _ = request(app, user, '/' + query)
                        self.assertEqual(code, 200)
                        self.assertIn(f'<html lang="{lang}">', page)
                        self.assertIn(title, page)
                        for entry_id, entry in source.items():
                            visible = entry_id in expected
                            self.assertEqual(entry['content'][lang]['title'] in page, visible)
                            for route in ('/', API):
                                detail = query + '&id=' + entry_id
                                code, body, _ = request(app, user, route + detail)
                                self.assertEqual(code, 200 if visible else 404)
                                self.assertEqual(entry['content'][lang]['body'] in body, visible)
                                if route == '/' and visible and entry['kind'] == 'template':
                                    self.assertIn('copy this text' if lang == 'en' else 'kopieer deze tekst', body)

    def test_creates_edits_publishes_and_unpublishes_without_cross_solution_changes(self):
        for solution, prefix, original in (('workshop', 'workshop', 'bench-booking'),
                                           ('library', 'catalog', 'practice-return')):
            with self.subTest(solution=solution):
                app = self.app(solution)
                editor, customer = f'{prefix}-editor', f'{prefix}-customer'
                other = 'library' if solution == 'workshop' else 'workshop'
                before = self.source(other).read_bytes()
                path = '/edit?lang=nl'
                form = self.form(app, editor, path)
                code, _, headers = request(app, editor, path, form=form)
                self.assertEqual(code, 303)
                detail = headers['Location']
                self.assertIn('lang=nl', detail)
                self.assertIn('Een oefenantwoord', request(app, editor, detail)[1])
                self.assertEqual(request(app, customer, detail)[0], 404)
                path = '/edit' + detail[1:]
                form = self.form(app, editor, path, status='published', nl_title='Gepubliceerd oefenantwoord')
                self.assertEqual(request(app, editor, path, form=form)[0], 303)
                self.assertIn('Gepubliceerd oefenantwoord', request(app, customer, detail)[1])
                english = API + detail[1:].replace('lang=nl&', '')
                data = json.loads(request(app, customer, english)[1])
                self.assertEqual(data['body'], 'First line\nSecond line')
                form = self.form(app, editor, path, status='published', audience='internal')
                self.assertEqual(request(app, editor, path, form=form)[0], 303)
                self.assertEqual(request(app, customer, english)[0], 404)
                self.assertEqual(request(app, f'{prefix}-support', english)[0], 200)
                form = self.form(app, editor, path, status='draft', audience='internal')
                self.assertEqual(request(app, editor, path, form=form)[0], 303)
                self.assertEqual(request(app, f'{prefix}-support', english)[0], 404)
                self.assertEqual(request(app, customer, API + '?id=' + original)[0], 200)
                self.assertEqual(self.source(other).read_bytes(), before)

    def test_refused_edits_identity_csrf_binding_and_stale_forms(self):
        app = self.app('workshop')
        editor = 'workshop-editor'
        path = '/edit?id=bench-booking'
        form = self.form(app, editor, path)
        before = self.source().read_bytes()
        for user in (None, 'catalog-editor', 'workshop-customer', 'workshop-support'):
            with self.subTest(user=user):
                self.assertEqual(request(app, user, path, HTTP_REMOTE_USER=editor)[0], 403)
                self.assertEqual(request(app, user, path, form=form, HTTP_X_REMOTE_USER=editor)[0], 403)
        self.assertEqual(request(app, 'catalog-editor', API, HTTP_REMOTE_USER=editor)[0], 403)
        missing_token = {field: value for field, value in form.items() if field != 'csrf'}
        for rejected in (missing_token, form | {'csrf': '0' * 64}, form | {'csrf': 'é' * 64},
                         form | {'revision': '0' * 64}):
            self.assertEqual(request(app, editor, path, form=rejected)[0], 403)
        self.assertEqual(request(app, 'workshop-review-editor', path, form=form)[0], 403)
        self.assertEqual(request(app, editor, '/edit?id=bench-transfer', form=form)[0], 403)
        for route in ('/', API):
            self.assertEqual(request(app, editor, route, form=form)[0], 405)
        self.assertEqual(self.source().read_bytes(), before)
        self.assertEqual(request(app, editor, path, form=form)[0], 303)
        self.assertEqual(request(app, editor, path, form=form | {'en_title': 'Stale content'})[0], 409)
        self.assertIn('A practice response', request(app, editor, '/?id=bench-booking')[1])

    def test_invalid_form_preserves_input_and_saved_text_is_markup_safe(self):
        app = self.app('workshop')
        editor, path = 'workshop-editor', '/edit?lang=nl&id=bench-booking'
        before = self.source().read_bytes()
        literal = '</textarea><strong>Practice</strong>'
        form = self.form(app, editor, path, en_body=literal, nl_body=' ')
        code, page, _ = request(app, editor, path, form=form)
        self.assertEqual(code, 400)
        self.assertIn('Controleer de gemarkeerde velden', page)
        self.assertIn('&lt;/textarea&gt;&lt;strong&gt;Practice&lt;/strong&gt;', page)
        self.assertNotIn(literal, page)
        for updates in ({'en_title': 'x' * 121}, {'en_body': 'x' * 4001}, {'status': 'private'},
                        {'audience': ['internal', 'customer']}, {'kind': 'note'}, {'id': 'bench-checklist'}):
            self.assertEqual(request(app, editor, path, form=form | {'nl_body': 'Oefening'} | updates)[0], 400)
        self.assertEqual(self.source().read_bytes(), before)
        code, _, headers = request(app, editor, path, form=form | {'nl_body': 'Oefening'})
        self.assertEqual(code, 303)
        detail = headers['Location'].replace('lang=nl&', '')
        self.assertIn('&lt;/textarea&gt;&lt;strong&gt;Practice&lt;/strong&gt;', request(app, editor, detail)[1])
        self.assertEqual(json.loads(request(app, editor, API + detail[1:])[1])['body'], literal)

    def test_unavailable_sources_fail_closed_and_recover(self):
        for solution, prefix in (('workshop', 'workshop'), ('library', 'catalog')):
            with self.subTest(solution=solution):
                app = self.app(solution)
                source = self.source(solution)
                before = source.read_bytes()
                editor = f'{prefix}-editor'
                form = self.form(app, editor)
                source.unlink()
                for replacement in (None, b'{"hidden":[}', b'{"hidden":{"kind":"article"}}'):
                    if replacement is not None:
                        source.write_bytes(replacement)
                    for route in ('/?lang=nl', API, '/edit'):
                        self.assertEqual(request(app, 'outsider', route)[0], 403)
                        code, data, _ = request(app, editor, route)
                        self.assertEqual(code, 503)
                        self.assertNotIn(str(source), data)
                    self.assertEqual(request(app, editor, '/edit', form=form)[0], 503)
                    self.assertEqual(source.read_bytes() if source.exists() else None, replacement)
                source.write_text('{}', encoding='utf-8')
                self.assertEqual(json.loads(request(app, editor, API)[1]), [])
                source.write_bytes(before)
                self.assertIn('Knowledge articles', request(app, editor)[1])

    def test_invalid_grants_or_source_path_refused_at_configuration(self):
        config = self.solutions['workshop'] / 'knowledge.json'
        original = json.loads(config.read_text(encoding='utf-8'))
        for override in ({'editors': ['catalog-editor']}, {'internal_readers': ['outsider']},
                         {'knowledge': '../library/support-catalog.json'}, {'knowledge': 'knowledge.json'}):
            config.write_text(json.dumps(original | override), encoding='utf-8')
            with self.assertRaises(ValueError):
                create_app(config)
