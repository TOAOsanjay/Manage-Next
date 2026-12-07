import base64
import io
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults
from wsgiref.validate import validator

from auditlog import local_login
from notifications import MESSAGES, create_app


EXAMPLES = Path(__file__).resolve().parents[1] / 'examples'
NOW = datetime(2026, 3, 5, 12, tzinfo=timezone.utc)
PASSWORD = 'synthetic-only'


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.links = []
        self.action = None
        self.fields = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if tag == 'a':
            self.links.append(data['href'])
        elif tag == 'form':
            self.action = data['action']
        elif tag == 'input':
            self.fields[data['name']] = data['value']


def client(app, user):
    application = validator(local_login(app, user, PASSWORD, catalog=MESSAGES))

    def request(url='/', *, fields=None, method=None, signed_in=True):
        target = urlsplit(url)
        encoded = urlencode(fields).encode('ascii') if fields is not None else b''
        env = {'SCRIPT_NAME': '', 'PATH_INFO': target.path, 'QUERY_STRING': target.query,
               'REQUEST_METHOD': method or ('POST' if fields is not None else 'GET'),
               'wsgi.input': io.BytesIO(encoded), 'CONTENT_TYPE': 'application/x-www-form-urlencoded',
               'CONTENT_LENGTH': str(len(encoded)), 'HTTP_X_REMOTE_USER': 'workshop-member'}
        setup_testing_defaults(env)
        if signed_in:
            auth = base64.b64encode(f'{user}:{PASSWORD}'.encode()).decode()
            env['HTTP_AUTHORIZATION'] = f'Basic {auth}'
        result = []
        response = application(env, lambda status, headers: result.extend((int(status[:3]), headers)))
        try:
            body = b''.join(response).decode()
        finally:
            response.close()
        return result[0], body, dict(result[1])

    return request


class NotificationInbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.now = NOW
        self.workshop, self.library = (self.copy_solution(name) for name in ('workshop', 'library'))
        self.app = create_app(self.workshop, clock=lambda: self.now)
        self.library_app = create_app(self.library, clock=lambda: self.now)
        self.member = client(self.app, 'workshop-member')
        self.guest = client(self.app, 'workshop-guest')
        self.catalog = client(self.library_app, 'catalog-member')

    def copy_solution(self, name):
        directory = self.root / name
        directory.mkdir()
        for file in ('notification-inbox.json', 'notifications.json'):
            shutil.copyfile(EXAMPLES / name / file, directory / file)
        return directory / 'notification-inbox.json'

    @property
    def source(self):
        return self.workshop.with_name('notifications.json')

    def read_source(self):
        return json.loads(self.source.read_text())

    def write_source(self, data):
        self.source.write_text(json.dumps(data), encoding='utf-8')

    def page(self, request, url='/', *, status=200):
        code, html, headers = request(url)
        self.assertEqual(code, status)
        self.assertEqual(headers['Cache-Control'], 'no-store')
        return html, Page(html)

    def test_bilingual_detail_is_read_only_until_post(self):
        before = self.read_source()
        html, inbox = self.page(self.member)
        self.assertIn('2 notifications · 2 unread', html)
        self.assertNotIn('Guest introduction ready', html)
        self.assertIn('/?notice=workbench-check', inbox.links)
        html, detail = self.page(self.member, '/?notice=workbench-check')
        self.assertIn('The practice workbench passed', html)
        self.assertIn('/?lang=nl&notice=workbench-check', detail.links)
        self.assertEqual(self.read_source(), before)
        html, dutch = self.page(self.member, '/?lang=nl&notice=workbench-check')
        self.assertIn('<html lang="nl">', html)
        self.assertIn('gereedschapscontrole', html)
        self.assertIn('Markeren als gelezen', html)
        code, _, headers = self.member(dutch.action, fields=dutch.fields)
        self.assertEqual(code, 303)
        self.assertEqual(headers['Location'], '/?lang=nl&notice=workbench-check')
        html, detail = self.page(self.member, headers['Location'])
        self.assertIn('Gelezen ·', html)
        self.assertIsNone(detail.action)
        self.assertIn('/?lang=nl', detail.links)
        before['accounts']['workshop-member']['workbench-check']['read'] = True
        self.assertEqual(self.read_source(), before)
        self.assertIn('2 notifications · 1 unread', self.page(self.member)[0])

    def test_pagination_and_bulk_across_pages_stay_within_account_and_solution(self):
        data = self.read_source()
        seed = data['accounts']['workshop-member']['training-notes']
        rows = {f'n{i:02}': seed | {'title': {'en': f'Notice {i:02}', 'nl': f'Notificatie {i:02}'}}
                for i in range(23)}
        rows['n00'] = rows['n00'] | {'created_at': '2026-03-05T10:00:00Z'}
        data['accounts']['workshop-member'] = rows
        self.write_source(data)
        other_solution = self.library.with_name('notifications.json').read_bytes()
        first_html, first = self.page(self.member, '/?lang=nl')
        self.assertIn('Pagina 1 van 2', first_html)
        self.assertIn('/?lang=nl&page=2', first.links)
        second_html, second = self.page(self.member, '/?lang=nl&page=2')
        self.assertIn('Pagina 2 van 2', second_html)
        self.assertIn('/?lang=nl', second.links)
        self.assertIn('/?page=2', second.links)
        ids = [urlsplit(link).query.split('notice=')[1] for link in first.links + second.links if 'notice=' in link]
        self.assertEqual(ids, ['n00', *(f'n{i:02}' for i in range(22, 0, -1))])
        self.assertEqual(self.member('/?page=3')[0], 404)
        html, detail = self.page(self.member, '/?lang=nl&page=2&notice=n01')
        self.assertIn('/?lang=nl&page=2', detail.links)
        self.assertIn('Notificatie 01', html)
        code, _, headers = self.member(second.action, fields=second.fields)
        self.assertEqual((code, headers['Location']), (303, '/?lang=nl&page=2'))
        html, page = self.page(self.member, headers['Location'])
        self.assertIn('23 notificaties · 0 ongelezen', html)
        self.assertIsNone(page.action)
        for row in rows.values():
            row['read'] = True
        self.assertEqual(self.read_source(), data)
        self.assertEqual(self.library.with_name('notifications.json').read_bytes(), other_solution)
        self.assertIn('2 notificaties · 2 ongelezen', self.page(self.catalog, '/?lang=nl')[0])

    def test_foreign_detail_and_retargeted_or_foreign_forms_are_denied(self):
        _, bulk = self.page(self.member)
        _, detail = self.page(self.member, '/?notice=workbench-check')
        before = self.source.read_bytes()
        library_before = self.library.with_name('notifications.json').read_bytes()
        for url in ('/', '/?notice=workbench-check'):
            self.assertEqual(self.member(url, signed_in=False)[0], 401)
            self.assertEqual(client(self.app, 'catalog-member')(url)[0], 403)
            self.assertEqual(client(self.library_app, 'workshop-member')(url, fields=bulk.fields)[0], 403)
        self.assertEqual(self.guest(detail.action)[0], 404)
        self.assertEqual(self.member('/?notice=guest-introduction')[0], 404)
        self.assertEqual(self.member('/?notice=catalog-export')[0], 404)
        self.assertEqual(self.guest(detail.action, fields=detail.fields)[0], 403)
        self.assertEqual(self.guest(bulk.action, fields=bulk.fields)[0], 403)
        self.assertEqual(self.catalog(bulk.action, fields=bulk.fields)[0], 403)
        self.assertEqual(self.member('/?notice=guest-introduction', fields=detail.fields)[0], 403)
        self.assertEqual(self.member('/?notice=training-notes', fields=detail.fields)[0], 403)
        self.assertEqual(self.member('/', fields=detail.fields)[0], 403)
        self.assertEqual(self.member('/', fields=bulk.fields | {'user': 'workshop-guest'})[0], 400)
        self.assertEqual(self.member('/', fields={})[0], 400)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(self.library.with_name('notifications.json').read_bytes(), library_before)

    def test_explicit_empty_is_not_missing_stale_or_unavailable(self):
        _, form = self.page(self.member)
        data = self.read_source()
        for lang in ('en', 'nl'):
            url = f'/?lang={lang}'
            with self.subTest(lang=lang):
                self.now = NOW
                data['accounts']['workshop-member'] = {}
                self.write_source(data)
                html, page = self.page(self.member, url)
                self.assertIn(MESSAGES[lang]['empty'], html)
                self.assertIsNone(page.action)
                self.now = NOW + timedelta(hours=24)
                html, page = self.page(self.member, url)
                self.assertIn(MESSAGES[lang]['stale'], html)
                self.assertNotIn(MESSAGES[lang]['empty'], html)
                self.assertIsNone(page.action)
                self.assertEqual(self.member(form.action, fields=form.fields)[0], 409)
                self.now = NOW
                del data['accounts']['workshop-member']
                self.write_source(data)
                html, page = self.page(self.member, url, status=503)
                self.assertIn(MESSAGES[lang]['unavailable'], html)
                self.assertNotIn(MESSAGES[lang]['empty'], html)
                self.assertIsNone(page.action)
                self.source.unlink()
                self.assertEqual(self.member(url)[0], 503)
                self.assertEqual(self.member(form.action, fields=form.fields)[0], 503)
                self.assertFalse(self.source.exists())
                self.source.write_text('{broken', encoding='utf-8')
                self.assertEqual(self.member(url)[0], 503)

    def test_revision_prevents_bulk_marking_unseen_arrivals(self):
        _, original = self.page(self.member)
        data = self.read_source()
        rows = data['accounts']['workshop-member']
        rows['new'] = rows['training-notes'] | {'title': {'en': 'New arrival', 'nl': 'Nieuw bericht'}}
        self.write_source(data)
        code, body, _ = self.member(original.action, fields=original.fields)
        self.assertEqual(code, 409)
        self.assertIn('Your inbox changed before the update', body)
        self.assertEqual(self.read_source(), data)
        self.assertIn('New arrival', self.page(self.member)[0])

    def test_stale_nonempty_detail_and_write_failure_do_not_mark_read(self):
        url = '/?lang=nl&notice=workbench-check'
        _, form = self.page(self.member, url)
        before = self.source.read_bytes()
        self.now = NOW + timedelta(hours=23)
        self.assertIn('Markeren als gelezen', self.page(self.member, url)[0])
        self.now += timedelta(seconds=1)
        html, page = self.page(self.member, url)
        self.assertIn('De laatste inboxcontrole is verouderd', html)
        self.assertNotIn('gereedschapscontrole', html)
        self.assertIsNone(page.action)
        self.assertEqual(self.member(form.action, fields=form.fields)[0], 409)
        self.assertEqual(self.source.read_bytes(), before)
        self.now = NOW
        other = self.library.with_name('notifications.json')
        library_before = other.read_bytes()
        self.source.unlink()
        self.source.hardlink_to(other)
        self.assertEqual(self.member(url)[0], 503)
        self.assertEqual(self.member(form.action, fields=form.fields)[0], 503)
        self.assertEqual(other.read_bytes(), library_before)

    def test_invalid_queries_and_escaped_notification_copy(self):
        for url in ('/?page=0', '/?page=2&page=1', '/?notice=../workbench-check', '/?lang=de', '/?user=workshop-guest'):
            self.assertEqual(self.member(url)[0], 400)
        self.assertEqual(self.member('/', method='PUT')[0], 405)
        data = self.read_source()
        row = data['accounts']['workshop-member']['workbench-check']
        row['title']['en'] = '<Sample & title>'
        row['detail']['en'] = '<em>Plain text</em>'
        self.write_source(data)
        html, _ = self.page(self.member, '/?notice=workbench-check')
        self.assertIn('&lt;Sample &amp; title&gt;', html)
        self.assertIn('&lt;em&gt;Plain text&lt;/em&gt;', html)
        self.assertNotIn('<em>Plain text</em>', html)
