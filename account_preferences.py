"""Manage interface and notification preferences for the signed-in account."""

import json
import sys
from hashlib import sha256
from html import escape
from pathlib import Path
from stat import S_ISREG
from string import Template

from account_forms import account_csrf, read_form
from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, reply, serve_local, unique_keys
from device_notifications import create_device_page
from snapshot import locked_directory, write_snapshot


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name('locales') / f'account-preferences.{lang}.json').read_text(encoding='utf-8'))}
    for lang, common in COMMON_MESSAGES.items()
}
LANGUAGES = {'lang=en': 'en', 'lang=nl': 'nl'}
STORAGE_ERRORS = (OSError, ValueError, RuntimeError)


def _read_current(path, user):
    info = path.stat()
    if not S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
        raise ValueError('Expected an unshared, regular solution snapshot')
    with path.open(encoding='utf-8') as file:
        accounts = json.load(file, object_pairs_hook=unique_keys)
    if not isinstance(accounts, dict):
        raise ValueError('Expected a snapshot keyed by account')
    row = accounts[user]
    if (not isinstance(row, dict) or row.keys() != {'language', 'product_updates'}
            or row['language'] not in ('en', 'nl') or type(row['product_updates']) is not bool):
        raise ValueError('Invalid account preferences')
    return accounts, row


def _revision(row):
    return sha256(json.dumps(row, sort_keys=True).encode('ascii')).hexdigest()


def _form(messages, lang, row, revision, csrf, *, saved):
    choices = ''.join(
        f'<label><input type="radio" name="language" value="{choice}" required'
        f'{" checked" if row["language"] == choice else ""}> '
        f'<span lang="{choice}">{MESSAGES[choice]["language_name"]}</span></label>'
        for choice in MESSAGES
    )
    checked = ' checked' if row['product_updates'] else ''
    confirmation = f'<p role="status">{messages["saved"]}</p>' if saved else ''
    return (f'{confirmation}<form action="/?lang={lang}" method="post" autocomplete="off">'
            f'<fieldset><legend>{messages["interface_language"]}</legend>{choices}</fieldset>'
            f'<fieldset><legend>{messages["optional_notifications"]}</legend>'
            f'<label><input type="checkbox" name="product_updates" value="on"{checked}> '
            f'{messages["product_updates"]}</label></fieldset>'
            f'<input type="hidden" name="revision" value="{revision}">'
            f'<input type="hidden" name="csrf" value="{csrf}">'
            f'<button type="submit">{messages["save"]}</button></form>')


def create_app(config_path):
    """Use the solution grant and the authenticated gateway's REMOTE_USER."""
    name, path, readers, devices = load_solution(config_path, 'preferences', optional=('device_notifications',))
    device_page = (create_device_page(config_path, path, readers, devices, name, MESSAGES)
                   if devices is not None else None)
    solution = escape(name)
    token, valid_token = account_csrf()
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def application(env, start):
        user = env.get('REMOTE_USER')
        method = env['REQUEST_METHOD']
        query = env['QUERY_STRING']
        language = LANGUAGES.get(query)
        lang = language or 'en'

        def fail(status, key, headers=()):
            return reply(start, status, MESSAGES[lang][key], headers=headers)

        if env['PATH_INFO'] == '/devices' and device_page is not None:
            return device_page(env, start)
        if env['PATH_INFO'] != '/':
            return fail('404 Not Found', 'not_found')
        if user not in readers:
            return fail('403 Forbidden', 'forbidden')
        if method not in ('GET', 'POST'):
            return fail('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST')])
        if query and not language:
            return fail('400 Bad Request', 'invalid_request')

        if method == 'POST':
            try:
                fields = read_form(env, {'language', 'revision', 'csrf'}, {'product_updates'})
            except ValueError:
                return fail('400 Bad Request', 'invalid_request')
            if not valid_token(user, fields['revision'], fields['csrf']):
                return fail('403 Forbidden', 'invalid_csrf')
            if fields['language'] not in MESSAGES or fields.get('product_updates', 'on') != 'on':
                return fail('400 Bad Request', 'invalid_request')
            row = {'language': fields['language'], 'product_updates': 'product_updates' in fields}
            try:
                with locked_directory(path.parent):
                    accounts, current = _read_current(path, user)
                    if fields['revision'] != _revision(current):
                        return fail('409 Conflict', 'preferences_changed')
                    if row != current:
                        accounts[user] = row
                        write_snapshot(path, accounts)
            except KeyError:
                return fail('404 Not Found', 'preferences_missing')
            except STORAGE_ERRORS:
                return fail('503 Service Unavailable', 'save_unavailable')
            lang = row['language']
        else:
            try:
                _, row = _read_current(path, user)
            except KeyError:
                return fail('404 Not Found', 'preferences_missing')
            except STORAGE_ERRORS:
                return fail('503 Service Unavailable', 'preferences_unavailable')
            lang = language or row['language']

        messages = MESSAGES[lang]
        other = 'en' if lang == 'nl' else 'nl'
        revision = _revision(row)
        form = _form(messages, lang, row, revision, token(user, revision), saved=method == 'POST')
        device_link = (f'<p><a href="/devices?lang={lang}">{messages["device_notifications_link"]}</a></p>'
                       if device_page is not None else '')
        page = template.substitute(messages, lang=lang, solution=solution, user=escape(user),
                                   form=form, device_link=device_link, other=other,
                                   other_label=messages[f'view_{other}'])
        return reply(start, '200 OK', page, 'text/html', headers=[('Content-Security-Policy', "form-action 'self'")])

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'ACCOUNT_PREFERENCES_LANG'))
