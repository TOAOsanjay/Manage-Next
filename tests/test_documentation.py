import json
import shutil
import tempfile
import unittest
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode
from wsgiref.validate import validator

from documentation import create_app
from test_knowledge import request

ROOT = Path(__file__).resolve().parents[1]
SOLUTIONS = {
    'workshop': ('workshop-reader', 'bench-guide', ('Practice bench guide', 'Handleiding voor de oefenwerkbank')),
    'library': ('catalog-reader', 'shelf-guide', ('Practice shelf guide', 'Handleiding voor de oefenplank')),
}


class Links(HTMLParser):
    def __init__(self, page):
        super().__init__()
        self.links = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.links.append(dict(attrs)['href'])


def link(route, lang, key, revision):
    return route + '?' + urlencode({'lang': lang, 'id': key, 'snapshot': revision})


class DocumentationReader(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.roots = {}
        for solution in SOLUTIONS:
            source = ROOT / 'examples' / solution
            folder = Path(directory.name) / solution
            folder.mkdir()
            shutil.copyfile(source / 'documentation.json', folder / 'documentation.json')
            shutil.copytree(source / 'documentation-snapshot', folder / 'documentation-snapshot')
            self.roots[solution] = folder

    def config(self, solution):
        return self.roots[solution] / 'documentation.json'

    def snapshot(self, solution):
        return self.roots[solution] / 'documentation-snapshot' / 'inventory.json'

    def published(self, solution):
        config = self.config(solution)
        return validator(create_app(config)), json.loads(config.read_text())['approved_sha256']

    def approve_fixture(self, solution, data):
        self.snapshot(solution).write_bytes(data)
        config = self.config(solution)
        manifest = json.loads(config.read_text())
        manifest['approved_sha256'] = sha256(data).hexdigest()
        config.write_text(json.dumps(manifest))
        return self.published(solution)

    def result(self, app, actor, path, expected, **kwargs):
        status, body, headers = request(app, actor, path, **kwargs)
        self.assertEqual(status, expected, (path, body))
        self.assertEqual(headers['Cache-Control'], 'no-store')
        if expected != 200:
            self.assertNotIn('Content-Disposition', headers)
        return body, headers

    def test_scoped_navigation_and_exact_downloads_in_both_languages(self):
        for solution, (reader, key, titles) in SOLUTIONS.items():
            app, digest = self.published(solution)
            foreign_reader = next(row[0] for name, row in SOLUTIONS.items() if name != solution)
            for lang, other, title, disclaimer in (
                ('en', 'nl', titles[0], 'does not report live service status'),
                ('nl', 'en', titles[1], 'zegt niets over de actuele servicestatus'),
            ):
                with self.subTest(solution=solution, lang=lang):
                    index = '/?lang=' + lang
                    detail = link('/', lang, key, digest)
                    download = link('/download', lang, key, digest)
                    filename = f'{key}.{lang}.txt'
                    expected = self.snapshot(solution).with_name(filename).read_bytes()
                    body, _ = self.result(app, reader, index, 200)
                    self.assertIn(f'<html lang="{lang}">', body)
                    self.assertIn(title, body)
                    self.assertIn(digest, body)
                    self.assertIn(disclaimer, body)
                    self.assertIn(detail, Links(body).links)
                    body, _ = self.result(app, reader, detail, 200)
                    self.assertIn(expected.decode(), body)
                    self.assertIn(disclaimer, body)
                    self.assertIn(download, Links(body).links)
                    self.assertIn(link('/', other, key, digest), Links(body).links)
                    body, headers = self.result(app, reader, download, 200)
                    self.assertEqual(body.encode(), expected)
                    self.assertEqual(headers['Content-Type'], 'text/plain; charset=utf-8')
                    self.assertEqual(headers['X-Content-Type-Options'], 'nosniff')
                    self.assertEqual(headers['Content-Disposition'], f'attachment; filename="{filename}"')
                    for denied in (None, foreign_reader):
                        for path in (index, detail, download):
                            body, _ = self.result(app, denied, path, 403, HTTP_REMOTE_USER=reader)
                            self.assertNotIn(title, body)
                            self.assertNotIn(digest, body)
                            self.assertNotIn(expected.decode(), body)

    def test_selection_is_not_a_file_path_or_directory_listing(self):
        app, digest = self.published('workshop')
        self.snapshot('workshop').with_name('unlisted.en.txt').write_text('Unapproved copy')
        for route in ('/', '/download'):
            for key, status in (('unlisted', 404), ('folder/bench-guide', 400), ('bench-guide.en.txt', 400)):
                body, _ = self.result(app, 'workshop-reader', link(route, 'en', key, digest), status)
                self.assertNotIn('Unapproved copy', body)
            duplicate = link(route, 'en', 'bench-guide', digest) + '&id=bench-guide'
            self.result(app, 'workshop-reader', duplicate, 400)
            _, headers = self.result(app, 'workshop-reader', route, 405, method='POST')
            self.assertEqual(headers['Allow'], 'GET')
        self.result(app, 'workshop-reader', '/download', 400)

    def test_missing_stale_and_unavailable_have_distinct_outcomes(self):
        solution = 'workshop'
        reader, key, _ = SOLUTIONS[solution]
        app, digest = self.published(solution)
        inventory = self.snapshot(solution)
        definition = inventory.read_bytes()
        renewed, new_digest = self.approve_fixture(solution, definition + b'\n')
        for lang, stale, missing, unavailable in (
            ('en', 'no longer matches', 'file is missing', 'publication is unavailable'),
            ('nl', 'niet meer overeen', 'documentbestand ontbreekt', 'publicatie is niet beschikbaar'),
        ):
            member = inventory.with_name(f'{key}.{lang}.txt')
            original = member.read_bytes()
            for route in ('/', '/download'):
                with self.subTest(route=route, lang=lang):
                    old = link(route, lang, key, digest)
                    current = link(route, lang, key, new_digest)
                    self.assertIn(stale, self.result(renewed, reader, old, 409)[0])
                    self.assertIn(stale, self.result(app, reader, old, 409)[0])
                    member.unlink()
                    self.assertIn(missing, self.result(renewed, reader, current, 404)[0])
                    member.write_bytes(b'Not the approved copy.\n')
                    body, _ = self.result(renewed, reader, current, 409)
                    self.assertIn(stale, body)
                    self.assertNotIn('Not the approved copy', body)
                    member.write_bytes(original)
                    inventory.unlink()
                    self.assertIn(unavailable, self.result(renewed, reader, current, 503)[0])
                    self.assertIn(unavailable, self.result(renewed, reader, '/?lang=' + lang, 503)[0])
                    self.result(renewed, None, current, 403)
                    inventory.write_bytes(definition + b'\n')

    def test_foreign_inventory_or_invalid_approved_content_is_unavailable(self):
        solution = 'workshop'
        reader, key, _ = SOLUTIONS[solution]
        for content in (self.snapshot('library').read_bytes(), b'{invalid json'):
            app, digest = self.approve_fixture(solution, content)
            for route in ('/', '/download'):
                self.result(app, reader, link(route, 'nl', key, digest), 503)

    def test_document_markup_is_text_and_not_active_content(self):
        solution = 'workshop'
        reader, key, _ = SOLUTIONS[solution]
        inventory = self.snapshot(solution)
        document = b'Use <sample> & label.\n'
        inventory.with_name(f'{key}.en.txt').write_bytes(document)
        data = json.loads(inventory.read_text())
        data['documents'][key]['en']['sha256'] = sha256(document).hexdigest()
        app, digest = self.approve_fixture(solution, json.dumps(data).encode())
        body, _ = self.result(app, reader, link('/', 'en', key, digest), 200)
        self.assertIn('Use &lt;sample&gt; &amp; label.', body)
        self.assertNotIn('<sample>', body)
        body, _ = self.result(app, reader, link('/download', 'en', key, digest), 200)
        self.assertEqual(body.encode(), document)


if __name__ == '__main__':
    unittest.main()
