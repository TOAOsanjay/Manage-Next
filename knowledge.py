"""Solution-scoped, bilingual support articles and reusable response templates."""

import fcntl
import hmac
import json
import os
import sys
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes, token_hex
from string import Template
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs, urlencode

from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, reply, serve_local, unique_keys


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name('locales') / f'knowledge.{lang}.json').read_text(encoding='utf-8'))}
    for lang, common in COMMON_MESSAGES.items()
}
KINDS = ('article', 'template')
AUDIENCES = ('internal', 'customer')
STATES = ('draft', 'published')
CHOICES = {'kind': KINDS, 'audience': AUDIENCES, 'status': STATES}
LIMITS = {'title': 120, 'body': 4000}
FORM_FIELDS = {*CHOICES, 'csrf', 'revision',
               *(f'{lang}_{field}' for lang in MESSAGES for field in LIMITS)}


def _entry_id(value):
    return isinstance(value, str) and fullmatch(r'[a-z0-9][a-z0-9-]{0,63}', value)


def _identities(values):
    if not isinstance(values, list) or not all(isinstance(value, str) and value.strip() for value in values):
        raise ValueError('Expected an array of non-blank identities')
    return frozenset(values)


def _valid_content(field, value):
    return (isinstance(value, str) and len(value) <= LIMITS[field] and value.strip()
            and all(ord(char) >= 32 or (field == 'body' and char in '\n\t') for char in value))


def _read_catalog(source, *, with_revision):
    if source.resolve(strict=True) != source or not source.is_file():
        raise ValueError('Expected a regular catalog file at the configured path')
    raw = source.read_bytes()
    rows = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys)
    if not isinstance(rows, dict):
        raise ValueError('Expected a catalog keyed by entry ID')
    for key, row in rows.items():
        if (not _entry_id(key) or not isinstance(row, dict)
                or row.keys() != {'kind', 'audience', 'status', 'content'}
                or row['kind'] not in KINDS or row['audience'] not in AUDIENCES or row['status'] not in STATES):
            raise ValueError('Invalid catalog entry')
        content = row['content']
        if not isinstance(content, dict) or content.keys() != MESSAGES.keys():
            raise ValueError('Both translations are required')
        for translation in content.values():
            if not isinstance(translation, dict) or translation.keys() != LIMITS.keys():
                raise ValueError('Invalid translation fields')
            for field, value in translation.items():
                if not _valid_content(field, value):
                    raise ValueError('Invalid translated text')
                value.encode('utf-8')
    return rows, sha256(raw).hexdigest() if with_revision else None


def _save_catalog(source, rows):
    # Readers observe either the previous complete file or the next complete file.
    with NamedTemporaryFile(mode='w', encoding='utf-8', dir=source.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(rows, file, ensure_ascii=False, indent=2)
            file.write('\n')
            file.close()
            temporary.replace(source)
        finally:
            temporary.unlink(missing_ok=True)


def _link(path, lang, key=None):
    params = {} if lang == 'en' else {'lang': lang}
    if key is not None:
        params['id'] = key
    return path + ('?' + urlencode(params) if params else '')


def _read_form(env):
    if env.get('CONTENT_TYPE', '').split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
        raise ValueError('Expected form data')
    size = int(env.get('CONTENT_LENGTH') or 0)
    if not 0 < size <= 128_000:
        raise ValueError('Invalid form length')
    raw = env['wsgi.input'].read(size)
    if len(raw) != size:
        raise ValueError('Incomplete form data')
    values = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=len(FORM_FIELDS))
    if values.keys() - FORM_FIELDS or any(len(items) != 1 for items in values.values()):
        raise ValueError('Invalid form fields')
    return {field: items[0] for field, items in values.items()}


def _render_list(rows, editor, lang, messages):
    add = f'<p><a href="{escape(_link("/edit", lang))}">{messages["new_entry"]}</a></p>' if editor else ''
    parts = [add]
    for kind in KINDS:
        parts.append(f'<section><h2>{messages[kind + "_list"]}</h2>')
        links = [f'<li><a href="{escape(_link("/", lang, row["id"]))}">{escape(row["title"])}</a>'
                 f' <span>· {messages[row["audience"]]} · {messages[row["status"]]}</span></li>'
                 for row in rows if row['kind'] == kind]
        parts.append(f'<ul>{"".join(links)}</ul>' if links else f'<p>{messages["empty"]}</p>')
        parts.append('</section>')
    return ''.join(parts)


def _render_entry(row, editor, lang, messages):
    edit = (f'<p><a href="{escape(_link("/edit", lang, row["id"]))}">{messages["edit_entry"]}</a></p>'
            if editor else '')
    reuse = f'<p>{messages["reuse"]}</p>' if row['kind'] == 'template' else ''
    return (f'<article><h2>{escape(row["title"])}</h2><p>{messages[row["kind"]]} · '
            f'{messages[row["audience"]]} · {messages[row["status"]]}</p>{reuse}'
            f'<div class="entry-text">{escape(row["body"])}</div>{edit}</article>')


def _render_form(key, lang, messages, fields, token, revision, errors=()):
    action = escape(_link('/edit', lang, key))
    heading = messages['edit_entry' if key else 'new_entry']
    parts = [f'<section><h2 id="editor">{heading}</h2><p>{messages["visibility_hint"]}</p>']
    if errors:
        parts.append(f'<p id="form-error" tabindex="-1" autofocus>{messages["invalid_entry"]}</p>')
    parts.append(f'<form action="{action}" method="post" aria-labelledby="editor">'
                 f'<input type="hidden" name="csrf" value="{token}">'
                 f'<input type="hidden" name="revision" value="{revision}">')
    for field, choices in CHOICES.items():
        invalid = ' aria-invalid="true" aria-describedby="form-error"' if field in errors else ''
        parts.append(f'<fieldset><legend>{messages[field]}</legend>')
        for choice in choices:
            checked = ' checked' if fields.get(field) == choice else ''
            parts.append(f'<label class="option"><input type="radio" name="{field}" value="{choice}"'
                         f'{checked}{invalid} required> {messages[choice]}</label>')
        parts.append('</fieldset>')
    for locale, catalog in MESSAGES.items():
        parts.append(f'<fieldset lang="{locale}"><legend>{catalog["language_name"]}</legend>')
        for field, limit in LIMITS.items():
            name = f'{locale}_{field}'
            value = escape(fields.get(name, ''))
            invalid = ' aria-invalid="true" aria-describedby="form-error"' if name in errors else ''
            attrs = f'id="{name}" name="{name}" required maxlength="{limit}"{invalid}'
            control = (f'<input type="text" {attrs} value="{value}">' if field == 'title'
                       else f'<textarea {attrs} rows="5">\n{value}</textarea>')
            parts.append(f'<label class="field" for="{name}">{catalog[field]}</label>{control}')
        parts.append('</fieldset>')
    parts.append(f'<button type="submit">{messages["save"]}</button></form></section>')
    return ''.join(parts)


def create_app(config_path, *, csrf_secret=None):
    """Use the gateway's REMOTE_USER and edit grants from one solution manifest."""
    try:
        config = Path(config_path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError('Cannot resolve solution configuration') from error
    name, source, readers, staff, editors = load_solution(config, 'knowledge', 'internal_readers', 'editors')
    staff, editors = _identities(staff), _identities(editors)
    if not editors <= staff <= readers:
        raise ValueError('Editors must be internal readers; internal readers must be granted readers')
    if csrf_secret is None:
        csrf_secret = token_bytes(32)
    elif not isinstance(csrf_secret, bytes) or len(csrf_secret) < 32:
        raise ValueError('Expected at least 32 bytes of CSRF secret')
    name = escape(name)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def csrf(user, key, revision):
        payload = json.dumps([str(config), user, key, revision]).encode('ascii')
        return hmac.digest(csrf_secret, payload, 'sha256').hex()

    def application(env, start):
        route = env['PATH_INFO']
        query = env['QUERY_STRING']
        lang = 'en'
        try:
            params = parse_qs(query, keep_blank_values=True, strict_parsing=True, max_num_fields=2)
            language = params.pop('lang', ['en'])
            if language == ['nl']:
                lang = 'nl'
            keys = params.pop('id', [])
            key = keys[0] if keys else None
            selection_ok = (language in (['en'], ['nl']) and not params
                            and (not keys or (len(keys) == 1 and _entry_id(key))))
        except ValueError:
            selection_ok = False
        messages = MESSAGES[lang]
        other = 'en' if lang == 'nl' else 'nl'
        user = env.get('REMOTE_USER')
        editor = user in editors
        api = route == '/api/knowledge'
        edit = route == '/edit'
        method = env['REQUEST_METHOD']

        def page(status, content, *, selection=None, show_back=False, back=None):
            return reply(start, status, template.substitute(
                lang=lang, title=messages['heading'], name=name, content=content,
                back=(f'<p><a href="{escape(_link("/", lang, back))}">{messages["back"]}</a></p>'
                      if show_back else ''), other=other,
                other_url=escape(_link(route, other, selection)), other_label=MESSAGES[other]['language_name']),
                'text/html', headers=[('Content-Security-Policy', "form-action 'self'")])

        def error(status, message):
            if api:
                return reply(start, status, json.dumps({'error': message}), 'application/json')
            if status != '403 Forbidden':
                return page(status, f'<p>{messages[message]}</p>', show_back=True)
            return reply(start, status, messages[message])

        if not (api or edit or route == '/'):
            return reply(start, '404 Not Found', messages['not_found'])
        if user not in readers or (edit and not editor):
            return error('403 Forbidden', 'forbidden')
        methods = ('GET', 'POST') if edit else ('GET',)
        if method not in methods:
            return reply(start, '405 Method Not Allowed', messages['invalid_method'],
                         headers=[('Allow', ', '.join(methods))])
        if not selection_ok:
            return error('400 Bad Request', 'invalid_selection')

        try:
            if method == 'POST':
                try:
                    fields = _read_form(env)
                except ValueError:
                    return error('400 Bad Request', 'invalid_entry')
                revision = fields.get('revision', '')
                token = fields.get('csrf', '')
                if (not fullmatch(r'[0-9a-f]{64}', revision) or not fullmatch(r'[0-9a-f]{64}', token)
                        or not hmac.compare_digest(token, csrf(user, key, revision))):
                    return error('403 Forbidden', 'invalid_csrf')
                # Lock the directory rather than the catalog inode, which is replaced on every write.
                directory = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    fcntl.flock(directory, fcntl.LOCK_EX)
                    rows, current = _read_catalog(source, with_revision=True)
                    if key is not None and key not in rows:
                        return error('404 Not Found', 'entry_not_found')
                    if revision != current:
                        return error('409 Conflict', 'catalog_changed')
                    row = {field: fields.get(field) for field in CHOICES}
                    errors = {field for field, options in CHOICES.items() if row[field] not in options}
                    content = {}
                    for locale in MESSAGES:
                        content[locale] = translated = {}
                        for field in LIMITS:
                            form_name = f'{locale}_{field}'
                            value = fields.get(form_name, '').replace('\r\n', '\n').replace('\r', '\n')
                            if not _valid_content(field, value):
                                errors.add(form_name)
                            translated[field] = value
                    if errors:
                        return page('400 Bad Request', _render_form(key, lang, messages, fields, token,
                                                                   revision, errors), selection=key, show_back=True)
                    if key is None:
                        key = token_hex(16)
                        while key in rows:
                            key = token_hex(16)
                    rows[key] = {**row, 'content': content}
                    _save_catalog(source, rows)
                finally:
                    os.close(directory)
                return reply(start, '303 See Other', '', headers=[('Location', _link('/', lang, key))])

            rows, revision = _read_catalog(source, with_revision=edit)
        except (OSError, ValueError, RuntimeError):
            return error('503 Service Unavailable', 'unavailable')

        if edit:
            if key is None:
                fields = {'kind': 'article', 'audience': 'internal', 'status': 'draft'}
            elif key in rows:
                row = rows[key]
                fields = {**row, **{f'{locale}_{field}': value for locale, translated in row['content'].items()
                                    for field, value in translated.items()}}
            else:
                return error('404 Not Found', 'entry_not_found')
            form = _render_form(key, lang, messages, fields, csrf(user, key, revision), revision)
            return page('200 OK', form, selection=key, show_back=True, back=key)

        def visible(entry):
            return editor or (entry['status'] == 'published'
                              and (entry['audience'] == 'customer' or user in staff))

        def present(entry_id, entry):
            return {'id': entry_id, 'kind': entry['kind'], 'status': entry['status'],
                    'audience': entry['audience'], **entry['content'][lang]}

        if key is not None:
            if key not in rows or not visible(rows[key]):
                return error('404 Not Found', 'entry_not_found')
            row = present(key, rows[key])
            if api:
                return reply(start, '200 OK', json.dumps(row, ensure_ascii=False), 'application/json')
            return page('200 OK', _render_entry(row, editor, lang, messages), selection=key, show_back=True)
        visible_rows = [present(entry_id, entry) for entry_id, entry in rows.items() if visible(entry)]
        if api:
            return reply(start, '200 OK', json.dumps(visible_rows, ensure_ascii=False), 'application/json')
        return page('200 OK', _render_list(visible_rows, editor, lang, messages))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'KNOWLEDGE_LANG'))
