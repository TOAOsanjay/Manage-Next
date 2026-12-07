"""Self-service profile and minimized activity for a solution's signed-in accounts."""

import fcntl
import hmac
import json
import os
import sys
from hashlib import sha256
from heapq import nlargest
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs, urlencode

from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, reply, serve_local, unique_keys
from reporting import report_date, solution_path
from snapshot import write_snapshot


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name('locales') / f'personal-profile.{lang}.json').read_text(encoding='utf-8'))}
    for lang, common in COMMON_MESSAGES.items()
}
NAME_LIMIT = 80
ACTIVITY_LIMIT = 10
ACTIVITY_KINDS = ('sign_in', 'profile_updated')
STORAGE_ERRORS = (OSError, ValueError, RuntimeError)


def _read_accounts(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('Expected a regular snapshot at the configured path')
    with path.open(encoding='utf-8') as file:
        data = json.load(file, object_pairs_hook=unique_keys)
    if not isinstance(data, dict):
        raise ValueError('Expected a snapshot keyed by account')
    return data


def _valid_name(value):
    return (isinstance(value, str) and bool(value.strip()) and value.isprintable()
            and len(value.encode('utf-16-le')) <= 2 * NAME_LIMIT)


def _profile(accounts, user):
    name = accounts[user]
    if not _valid_name(name):
        raise ValueError('Invalid display name')
    return name


def _activities(accounts, user):
    rows = accounts.get(user, [])
    if not isinstance(rows, list):
        raise ValueError('Expected account activity records')
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('kind'), str):
            raise ValueError('Invalid activity record')
        if row['kind'] in ACTIVITY_KINDS:
            yield report_date(row.get('date')), row['kind']


def _read_form(env):
    if env.get('CONTENT_TYPE', '').split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
        raise ValueError('Expected form data')
    size = int(env.get('CONTENT_LENGTH') or 0)
    if not 0 < size <= 2048:
        raise ValueError('Invalid form length')
    raw = env['wsgi.input'].read(size)
    if len(raw) != size:
        raise ValueError('Incomplete form data')
    fields = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=3)
    if fields.keys() != {'display_name', 'csrf', 'revision'} or any(len(values) != 1 for values in fields.values()):
        raise ValueError('Invalid form fields')
    return fields['display_name'][0].strip(), fields['csrf'][0], fields['revision'][0]


def _link(lang, *, saved=False):
    params = {} if lang == 'en' else {'lang': lang}
    if saved:
        params['saved'] = '1'
    return '/?' + urlencode(params) if params else '/'


def _form(messages, lang, name, revision, token, *, invalid=False):
    error = f'<p id="name-error">{messages["invalid_name"].format(limit=NAME_LIMIT)}</p>' if invalid else ''
    state = ' aria-invalid="true" aria-describedby="name-error" autofocus' if invalid else ''
    return (f'<form action="{_link(lang)}" method="post">'
            f'<label for="display-name">{messages["display_name"]}</label>{error}'
            f'<input id="display-name" name="display_name" type="text" autocomplete="nickname"'
            f' required maxlength="{NAME_LIMIT}" value="{escape(name)}"{state}>'
            f'<input type="hidden" name="revision" value="{revision}">'
            f'<input type="hidden" name="csrf" value="{token}">'
            f'<button type="submit">{messages["save"]}</button></form>')


def create_app(config_path):
    """Use only the solution grant and the authenticated gateway's REMOTE_USER."""
    config = Path(config_path).resolve(strict=True)
    name, profiles, readers, activity_file = load_solution(config, 'profiles', 'activity')
    if not isinstance(activity_file, str) or not activity_file.strip():
        raise ValueError('Expected a relative activity snapshot path')
    relative = Path(activity_file)
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('Activity path must stay in the solution directory')
    try:
        activity = solution_path(config.parent / relative, config)
    except (OSError, RuntimeError) as error:
        raise ValueError('Cannot resolve activity snapshot path') from error
    if profiles == activity:
        raise ValueError('Profiles and activity must be separate snapshots')

    secret = token_bytes(32)
    solution = escape(name)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def csrf(user, revision):
        return hmac.digest(secret, json.dumps([user, revision]).encode('ascii'), 'sha256').hex()

    def application(env, start):
        method = env['REQUEST_METHOD']
        try:
            params = parse_qs(env['QUERY_STRING'], keep_blank_values=True, strict_parsing=True, max_num_fields=2)
            language = params.pop('lang', ['en'])
            saved = method == 'GET' and params.get('saved') == ['1']
            if saved:
                params.pop('saved')
            valid_query = language in (['en'], ['nl']) and not params
        except ValueError:
            language, saved, valid_query = ['en'], False, False
        lang = 'nl' if language == ['nl'] else 'en'
        other = 'en' if lang == 'nl' else 'nl'
        messages = MESSAGES[lang]
        user = env.get('REMOTE_USER')

        def fail(status, key, headers=()):
            return reply(start, status, messages[key], headers=headers)

        if env['PATH_INFO'] != '/':
            return fail('404 Not Found', 'not_found')
        if user not in readers:
            return fail('403 Forbidden', 'forbidden')
        if method not in ('GET', 'POST'):
            return fail('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST')])
        if not valid_query:
            return fail('400 Bad Request', 'invalid_request')

        def render(profile, status='200 OK'):
            try:
                recent = nlargest(ACTIVITY_LIMIT, _activities(_read_accounts(activity), user))
            except STORAGE_ERRORS:
                recent = None
                if status == '200 OK':
                    status = '503 Service Unavailable'
            if recent:
                items = ''.join(f'<li><time datetime="{day}">{day}</time> · {messages[kind]}</li>'
                                for day, kind in recent)
                content = f'<ol>{items}</ol>'
            else:
                key = 'activity_unavailable' if recent is None else 'activity_empty'
                content = f'<p>{messages[key]}</p>'
            page = template.substitute(messages, lang=lang, solution=solution, user=escape(user),
                                       profile=profile, activity=content,
                                       other=other, other_url=_link(other), other_label=MESSAGES[other]['language_name'])
            return reply(start, status, page, 'text/html', headers=[('Content-Security-Policy', "form-action 'self'")])

        if method == 'POST':
            try:
                display_name, token, revision = _read_form(env)
            except ValueError:
                return fail('400 Bad Request', 'invalid_request')
            if (not fullmatch('[a-f0-9]{64}', revision) or not fullmatch('[a-f0-9]{64}', token)
                    or not hmac.compare_digest(token, csrf(user, revision))):
                return fail('403 Forbidden', 'invalid_csrf')
            try:
                # Lock the directory, not the snapshot inode replaced by write_snapshot.
                directory = os.open(profiles.parent, os.O_RDONLY | os.O_DIRECTORY)
                try:
                    fcntl.flock(directory, fcntl.LOCK_EX)
                    accounts = _read_accounts(profiles)
                    current = _profile(accounts, user)
                    if revision != sha256(current.encode('utf-8')).hexdigest():
                        return fail('409 Conflict', 'profile_changed')
                    invalid = not _valid_name(display_name)
                    if not invalid and display_name != current:
                        accounts[user] = display_name
                        write_snapshot(profiles, accounts)
                finally:
                    os.close(directory)
            except KeyError:
                return fail('404 Not Found', 'profile_missing')
            except STORAGE_ERRORS:
                return fail('503 Service Unavailable', 'save_unavailable')
            if invalid:
                return render(_form(messages, lang, display_name, revision, token, invalid=True), '400 Bad Request')
            return reply(start, '303 See Other', '', headers=[('Location', _link(lang, saved=True))])

        try:
            display_name = _profile(_read_accounts(profiles), user)
        except KeyError:
            return render(f'<p>{messages["profile_missing"]}</p>', '404 Not Found')
        except STORAGE_ERRORS:
            return render(f'<p>{messages["profile_unavailable"]}</p>', '503 Service Unavailable')
        revision = sha256(display_name.encode('utf-8')).hexdigest()
        confirmation = f'<p>{messages["saved"]}</p>' if saved else ''
        return render(confirmation + _form(messages, lang, display_name, revision, csrf(user, revision)))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'PERSONAL_PROFILE_LANG'))
