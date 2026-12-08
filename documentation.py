"""View and export approved synthetic documentation for one solution."""

import json
import os
import re
import stat
import sys
from hashlib import sha256
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlencode

from auditlog import load_solution, reply, serve_local, unique_keys
from publication_copy import LANGUAGES
from publications import ID, MODE
from reporting import solution_path

MESSAGES = {lang: json.loads((Path(__file__).with_name('locales') / f'documentation.{lang}.json')
                            .read_text(encoding='utf-8')) for lang in LANGUAGES}
DIGEST = re.compile(r'[0-9a-f]{64}')
MAX_FILE_BYTES = 1024 * 1024


class _Stale(ValueError):
    pass


def _digest(value):
    return isinstance(value, str) and DIGEST.fullmatch(value) is not None


def _approved_bytes(config, path, digest):
    if solution_path(path, config) != path:
        raise ValueError('Publication path changed')
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as file:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError('Publication requires regular files')
        data = file.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError('Publication file too large')
    if sha256(data).hexdigest() != digest:
        raise _Stale
    return data


def _inventory(config, snapshot, digest, scope):
    data = json.loads(_approved_bytes(config, snapshot, digest).decode('utf-8'), object_pairs_hook=unique_keys)
    if not isinstance(data, dict) or data.keys() != {'scope', 'documents'} or data['scope'] != scope:
        raise ValueError('Invalid or foreign publication inventory')
    documents = data['documents']
    if not isinstance(documents, dict):
        raise ValueError('Expected a document inventory')
    for key, translations in documents.items():
        if not ID.fullmatch(key) or not isinstance(translations, dict) or translations.keys() != set(LANGUAGES):
            raise ValueError('Invalid document entry')
        for entry in translations.values():
            if not isinstance(entry, dict) or entry.keys() != {'title', 'sha256'} or not _digest(entry['sha256']):
                raise ValueError('Invalid translation entry')
            title = entry['title']
            if not isinstance(title, str) or not title.strip() or len(title) > 120 or not title.isprintable():
                raise ValueError('Invalid document title')
    return documents


def _link(route, lang, key=None, digest=None):
    query = {'lang': lang}
    if key is not None:
        query.update(id=key, snapshot=digest)
    return escape(f'{route}?{urlencode(query)}')


def create_app(config_path):
    """Use the gateway's REMOTE_USER and the configured approval for one solution."""
    config = Path(config_path).resolve(strict=True)
    name, snapshot, readers, mode, scope, approved = load_solution(
        config, 'snapshot', 'mode', 'scope', 'approved_sha256')
    if mode != MODE or not isinstance(scope, str) or not ID.fullmatch(scope) or not _digest(approved):
        raise ValueError('Invalid documentation publication configuration')
    name = escape(name)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def application(env, start):
        route = env['PATH_INFO']
        try:
            params = parse_qs(env['QUERY_STRING'], keep_blank_values=True, strict_parsing=True, max_num_fields=3)
        except ValueError:
            params = None
        languages = params.pop('lang', ['en']) if params is not None else []
        lang = 'nl' if languages == ['nl'] else 'en'
        messages = MESSAGES[lang]
        other = 'en' if lang == 'nl' else 'nl'

        def page(status, content, *, key=None, back=False):
            return reply(start, status, template.substitute(
                lang=lang, title=messages['heading'], name=name, content=content,
                back=(f'<p><a href="{_link("/", lang)}">{messages["back"]}</a></p>' if back else ''),
                other=other, other_url=_link('/', other, key, approved), other_label=MESSAGES[other]['language_name'],
            ), 'text/html')

        def error(status, message):
            if route == '/download':
                return reply(start, status, messages[message])
            return page(status, f'<p>{messages[message]}</p>', back=True)

        if route not in ('/', '/download'):
            return reply(start, '404 Not Found', messages['not_found'])
        if env.get('REMOTE_USER') not in readers:
            return reply(start, '403 Forbidden', messages['forbidden'])
        if env['REQUEST_METHOD'] != 'GET':
            return reply(start, '405 Method Not Allowed', messages['invalid_method'], headers=[('Allow', 'GET')])
        keys = params.pop('id', []) if params is not None else []
        snapshots = params.pop('snapshot', []) if params is not None else []
        listing = route == '/' and not keys and not snapshots
        if (languages not in (['en'], ['nl']) or params or not (listing or (
                len(keys) == len(snapshots) == 1 and ID.fullmatch(keys[0]) and _digest(snapshots[0])))):
            return error('400 Bad Request', 'invalid_selection')
        if not listing and snapshots[0] != approved:
            return error('409 Conflict', 'stale')
        try:
            documents = _inventory(config, snapshot, approved, scope)
        except _Stale:
            return error('409 Conflict', 'stale')
        except (OSError, ValueError, RuntimeError):
            return error('503 Service Unavailable', 'unavailable')

        boundary = (f'<p>{messages["boundary"]}</p>'
                    f'<p>{messages["digest"]}: <code>{approved}</code></p>')
        if listing:
            if not documents:
                return page('200 OK', boundary + f'<p>{messages["empty"]}</p>')
            items = ''.join(f'<li><a href="{_link("/", lang, key, approved)}">'
                            f'{escape(translations[lang]["title"])}</a></li>'
                            for key, translations in sorted(documents.items()))
            return page('200 OK', f'{boundary}<ul>{items}</ul>')

        key = keys[0]
        if key not in documents:
            return error('404 Not Found', 'not_found')
        entry = documents[key][lang]
        filename = f'{key}.{lang}.txt'
        try:
            body = _approved_bytes(config, snapshot.with_name(filename), entry['sha256']).decode('utf-8')
        except FileNotFoundError:
            return error('404 Not Found', 'missing')
        except _Stale:
            return error('409 Conflict', 'stale')
        except (OSError, ValueError, RuntimeError):
            return error('503 Service Unavailable', 'document_unavailable')
        if route == '/download':
            return reply(start, '200 OK', body, headers=[('Content-Disposition', f'attachment; filename="{filename}"')])
        section = (f'<article><h2>{escape(entry["title"])}</h2>'
                   f'<p><a href="{_link("/download", lang, key, approved)}">{messages["download"]}</a></p>'
                   f'<div class="document-text">{escape(body)}</div></article>')
        return page('200 OK', boundary + section, key=key, back=True)

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'DOCUMENTATION_LANG'))
