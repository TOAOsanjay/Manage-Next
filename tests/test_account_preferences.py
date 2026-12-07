import json
import shutil
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from wsgiref.validate import validator

from account_preferences import create_app
from test_personal_profile import request


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
CONFIG = 'account-preferences.json'
STORE = 'account-settings.json'


class SettingsForm(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.fields = {}
        self.names = set()
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'input' and 'name' in attrs:
            self.names.add(attrs['name'])
            if attrs['type'] == 'hidden' or 'checked' in attrs:
                self.fields[attrs['name']] = attrs['value']


class AccountPreferences(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for solution in ('workshop', 'library'):
            folder = self.root / solution
            folder.mkdir()
            for name in (CONFIG, STORE):
                shutil.copyfile(EXAMPLES / solution / name, folder / name)

    def app(self, solution='workshop'):
        return validator(create_app(self.root / solution / CONFIG))

    def store(self, solution='workshop'):
        return self.root / solution / STORE

    def form(self, app, account):
        status, page, _ = request(app, account)
        self.assertEqual(status, 200)
        return SettingsForm(page).fields

    def test_localized_saves_persist_without_writing_other_accounts_or_device_settings(self):
        for solution, other, user_prefix, lang, label, device, mandatory, confirmation in (
                ('workshop', 'library', 'workshop', 'en', 'Save account preferences',
                 'On this device only', 'Mandatory notifications stay on.', 'Account preferences saved.'),
                ('library', 'workshop', 'catalog', 'nl', 'Accountvoorkeuren opslaan',
                 'Alleen op dit apparaat', 'Verplichte meldingen blijven aan.', 'Accountvoorkeuren opgeslagen.')):
            with self.subTest(solution=solution):
                app = self.app(solution)
                user, peer = f'{user_prefix}-member', f'{user_prefix}-guest'
                baseline = json.loads(self.store(solution).read_bytes())
                other_bytes = self.store(other).read_bytes()
                status, page, headers = request(app, user)
                self.assertEqual(status, 200)
                self.assertEqual(headers['Cache-Control'], 'no-store')
                for text in (f'<html lang="{lang}">', device, label, mandatory):
                    self.assertIn(text, page)
                self.assertNotIn(peer, page)
                form = SettingsForm(page)
                self.assertEqual(form.names, {'language', 'product_updates', 'revision', 'csrf'})
                self.assertEqual(form.fields.pop('product_updates'), 'on')
                status, page, _ = request(app, user, f'/?lang={lang}', form=form.fields)
                self.assertEqual(status, 200)
                self.assertIn(confirmation, page)
                self.assertIn(mandatory, page)
                self.assertNotIn('product_updates', self.form(self.app(solution), user))
                self.assertEqual(json.loads(self.store(solution).read_bytes()), baseline | {
                    user: {'language': lang, 'product_updates': False}})
                self.assertEqual(self.store(other).read_bytes(), other_bytes)
                status, _, _ = request(app, user, f'/?lang={lang}',
                                       form=self.form(app, user) | {'product_updates': 'on'})
                self.assertEqual(status, 200)
                self.assertIn('product_updates', self.form(self.app(solution), user))

    def test_language_preview_is_not_saved_but_language_choice_is(self):
        app, user = self.app(), 'workshop-member'
        initial = self.store().read_bytes()
        status, page, _ = request(app, user, '/?lang=nl')
        self.assertEqual(status, 200)
        self.assertIn('<html lang="nl">', page)
        form = SettingsForm(page).fields
        self.assertEqual(form['language'], 'en')
        self.assertEqual(self.store().read_bytes(), initial)
        status, page, _ = request(app, user, '/?lang=nl', form=form | {'language': 'nl'})
        self.assertEqual(status, 200)
        self.assertIn('Accountvoorkeuren opgeslagen.', page)
        self.assertIn('<html lang="nl">', request(self.app(), user)[1])
        self.assertIn('<html lang="en">', request(app, user, '/?lang=en')[1])
        self.assertIn('<html lang="nl">', request(app, user)[1])
        self.assertEqual(request(app, user, '/?lang=en', form=form)[0], 409)

    def test_account_solution_and_csrf_boundaries(self):
        workshop, library = self.app(), self.app('library')
        owner, peer = 'workshop-member', 'workshop-guest'
        own = self.form(workshop, owner)
        initial = self.store().read_bytes(), self.store('library').read_bytes()
        for foreign in (None, 'catalog-member'):
            for form in (None, own):
                self.assertEqual(request(workshop, foreign, form=form, HTTP_REMOTE_USER=owner)[0], 403)
        for form in (None, own):
            self.assertEqual(request(library, owner, form=form)[0], 403)
            self.assertEqual(request(workshop, owner, '/?account=workshop-guest', form=form)[0], 400)
        self.assertEqual(request(workshop, peer, form=own)[0], 403)
        self.assertEqual(request(workshop, owner, form=own | {'account': peer})[0], 400)
        self.assertEqual(request(workshop, owner, form=own | {'csrf': '0' * 64})[0], 403)
        self.assertEqual(request(workshop, owner, form={k: v for k, v in own.items() if k != 'csrf'})[0], 400)
        self.assertEqual((self.store().read_bytes(), self.store('library').read_bytes()), initial)

        config = self.root / 'library' / CONFIG
        grant = json.loads(config.read_bytes())
        grant['readers'].append(owner)
        config.write_text(json.dumps(grant))
        accounts = json.loads(initial[1]) | {owner: {'language': 'en', 'product_updates': True}}
        self.store('library').write_text(json.dumps(accounts))
        library = self.app('library')
        library_form = self.form(library, owner)
        self.assertEqual(library_form['revision'], own['revision'])
        self.assertEqual(request(library, owner, form=own)[0], 403)
        self.assertEqual(json.loads(self.store('library').read_bytes()), accounts)

    def test_mandatory_device_and_invalid_fields_cannot_enter_account_store(self):
        app, user = self.app(), 'workshop-member'
        form = self.form(app, user)
        initial = self.store().read_bytes()
        for changes in ({'security_notices': 'off'}, {'appearance': 'dark'}, {'language': 'fr'},
                        {'product_updates': 'off'}, {'language': ['en', 'nl']}):
            with self.subTest(changes=changes):
                status, page, _ = request(app, user, '/?lang=nl', form=form | changes)
                self.assertEqual(status, 400)
                self.assertIn('Ongeldig verzoek', page)
        self.assertEqual(self.store().read_bytes(), initial)
        status, page, _ = request(app, user, HTTP_COOKIE='appearance=dark',
                                  HTTP_SEC_CH_PREFERS_COLOR_SCHEME='dark')
        self.assertEqual(status, 200)
        self.assertEqual(SettingsForm(page).fields, form)
        self.assertEqual(self.store().read_bytes(), initial)

    def test_missing_corrupt_or_unwritable_persistence_never_reports_success(self):
        app, user = self.app(), 'workshop-member'
        form = self.form(app, user) | {'language': 'nl'}
        path = self.store()
        baseline = path.read_bytes()
        with patch('account_preferences.write_snapshot', side_effect=PermissionError):
            status, body, _ = request(app, user, '/?lang=nl', form=form)
        self.assertEqual(status, 503)
        self.assertIn('Je accountvoorkeuren zijn niet opgeslagen.', body)
        self.assertEqual(path.read_bytes(), baseline)
        for corrupt in (None, b'{', b'{"workshop-member":{"language":"en","product_updates":false,"security_notices":false}}'):
            with self.subTest(corrupt=corrupt):
                if corrupt is None:
                    path.unlink()
                else:
                    path.write_bytes(corrupt)
                status, body, _ = request(app, user)
                self.assertEqual(status, 503)
                self.assertIn('Your account preferences are unavailable.', body)
                self.assertNotIn('<form', body)
                status, body, _ = request(app, user, form=form)
                self.assertEqual(status, 503)
                self.assertIn('Your account preferences were not saved.', body)
                if corrupt is None:
                    self.assertFalse(path.exists())
                else:
                    self.assertEqual(path.read_bytes(), corrupt)
        path.write_text('{}')
        self.assertEqual(request(app, user)[0], 404)
        self.assertEqual(request(app, user, form=form)[0], 404)
        self.assertEqual(path.read_text(), '{}')

    def test_cross_solution_snapshot_links_are_not_read_or_written(self):
        app, user = self.app(), 'workshop-member'
        form = self.form(app, user) | {'language': 'nl'}
        local, other = self.store(), self.store('library')
        before = other.read_bytes()
        for link in (local.symlink_to, local.hardlink_to):
            with self.subTest(link=link.__name__):
                local.unlink()
                link(other)
                self.assertEqual(request(app, user)[0], 503)
                self.assertEqual(request(app, user, form=form)[0], 503)
                self.assertEqual(other.read_bytes(), before)
                if local.is_symlink():
                    with self.assertRaises(ValueError):
                        self.app()
