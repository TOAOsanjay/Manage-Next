"""Approve solution-scoped service bulletins without changing the incident source."""

import fcntl
import hmac
import json
import os
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON, load_solution, reply, serve_local, unique_keys
from snapshot import write_snapshot


MESSAGES = {lang: {**common, **json.loads((Path(__file__).with_name('locales') /
            f'status.{lang}.json').read_text(encoding='utf-8'))} for lang, common in COMMON.items()}
KEY = r'[a-z0-9][a-z0-9-]{0,63}'
DIGEST = r'[0-9a-f]{64}'
SOURCE_ERRORS = (ValueError, OSError, RuntimeError)


def _load(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('Expected a local regular file')
    raw = path.read_bytes()
    return json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys), raw


def _public(copy):
    if (not isinstance(copy, dict) or copy.keys() != {'kind', 'en', 'nl'}
            or copy['kind'] not in ('notice', 'maintenance')):
        raise ValueError('Invalid public copy')
    for lang in MESSAGES:
        text = copy[lang]
        if not isinstance(text, dict) or text.keys() != {'title', 'body'}:
            raise ValueError('Both translations are required')
        for field, limit in [('title', 120), ('body', 4000)]:
            value = text[field]
            if not isinstance(value, str) or not value.strip() or len(value) > limit:
                raise ValueError('Invalid public text')
            value.encode('utf-8')
    return copy


def _proposals(path):
    rows, _ = _load(path)
    if not isinstance(rows, dict):
        raise ValueError('Invalid proposals')
    result = {}
    for key, row in rows.items():
        if not fullmatch(KEY, key) or not isinstance(row, dict) or 'public' not in row:
            raise ValueError('Invalid proposal')
        # Never pass incident metadata into the renderer or journal.
        result[key] = _public(row['public'])
    return result


def _journal(path):
    events, raw = _load(path)
    if not isinstance(events, list):
        raise ValueError('Invalid journal')
    live, suppressed = {}, {}
    for event in events:
        if not isinstance(event, dict) or not all(isinstance(event.get(k), str) and event[k]
                for k in ('time', 'actor', 'action', 'outcome')) or event['outcome'] != 'success':
            raise ValueError('Invalid audit event')
        date = datetime.strptime(event['time'], '%Y-%m-%dT%H:%M:%SZ')
        if date.isoformat(timespec='seconds') + 'Z' != event['time']:
            raise ValueError('Invalid audit time')
        action, _, key = event['action'].partition(':')
        if not fullmatch(KEY, key):
            raise ValueError('Invalid publication key')
        if action == 'status.publish':
            live[key] = _public(event.get('public'))
            suppressed.pop(key, None)
        elif action == 'status.withdraw' and key in live:
            del live[key]
        elif action == 'status.suppress' and isinstance(event.get('proposal'), str) and fullmatch(DIGEST, event['proposal']):
            suppressed[key] = event['proposal']
        else:
            raise ValueError('Invalid publication decision')
    return events, sha256(raw).hexdigest(), live, suppressed


def _fingerprint(copy):
    return sha256(json.dumps(copy, sort_keys=True).encode('ascii')).hexdigest()


def _article(copy, lang, heading):
    return (f'<article lang="{lang}"><{heading}>{escape(copy[lang]["title"])}</{heading}>'
            f'<p>{MESSAGES[lang][copy["kind"]]}</p><p class="copy">{escape(copy[lang]["body"])}</p></article>')


def _form(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if (env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded'
            or not 0 < size <= 8192):
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=6)
    if (len(raw) != size or fields.keys() != {'action', 'key', 'revision', 'token', 'confirm', 'password'}
            or any(len(v) != 1 for v in fields.values())):
        raise ValueError('Incomplete decision')
    return {k: v[0] for k, v in fields.items()}


@contextmanager
def _locked(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def create_app(config_path):
    config = Path(config_path).resolve(strict=True)
    name, source, readers, publishers = load_solution(config, 'proposals', 'publishers')
    if not isinstance(publishers, list) or not all(isinstance(u, str) and u in readers for u in publishers):
        raise ValueError('Publishers must be readers of this solution')
    publishers = frozenset(publishers)
    journal = config.parent / 'status-journal.json'
    if journal in (config, source):
        raise ValueError('Journal must be separate from source and manifest')
    secret = token_bytes(32)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def application(env, start):
        route = env['PATH_INFO']
        query = env['QUERY_STRING']
        lang = 'nl' if query == 'lang=nl' else 'en'
        m = MESSAGES[lang]
        suffix = '?lang=nl' if lang == 'nl' else ''
        user = env.get('REMOTE_USER')
        review = route == '/review'
        method = env['REQUEST_METHOD']

        def error(status, key):
            return reply(start, status, m[key])

        if not review and route != '/':
            return error('404 Not Found', 'not_found')
        if user not in (publishers if review else readers):
            return error('403 Forbidden', 'forbidden')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        if method != 'GET' and not (method == 'POST' and review):
            return reply(start, '405 Method Not Allowed', m['invalid_method'],
                         headers=[('Allow', 'GET, POST' if review else 'GET')])

        def token(key, action, revision):
            return hmac.digest(secret, json.dumps([user, key, action, revision]).encode('ascii'), 'sha256').hex()

        def revision(head, action, copy):
            return _fingerprint([head, None if action == 'withdraw' else copy])

        if method == 'POST':
            try:
                form = _form(env)
            except ValueError:
                return error('400 Bad Request', 'invalid_form')
            key, action, seen = (form[k] for k in ('key', 'action', 'revision'))
            if (not fullmatch(KEY, key) or action not in ('publish', 'withdraw', 'suppress')
                    or not fullmatch(DIGEST, seen) or not fullmatch(DIGEST, form['token'])
                    or not hmac.compare_digest(form['token'], token(key, action, seen))):
                return error('403 Forbidden', 'invalid_form')
            if form['confirm'] != 'yes':
                return error('400 Bad Request', 'invalid_form')
            verify = env.get('manage_next.reauthenticate')
            if not callable(verify) or not form['password'] or not verify(form['password']):
                return error('403 Forbidden', 'auth_required')
            try:
                with _locked(journal.parent):
                    events, head, live, suppressed = _journal(journal)
                    copy = None if action == 'withdraw' else _proposals(source).get(key)
                    if seen != revision(head, action, copy):
                        return error('409 Conflict', 'changed')
                    event = {'actor': user, 'time': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                             'action': f'status.{action}:{key}', 'outcome': 'success'}
                    if action == 'withdraw' and key not in live:
                        return error('409 Conflict', 'changed')
                    if action != 'withdraw':
                        if copy is None or copy == live.get(key) or _fingerprint(copy) == suppressed.get(key):
                            return error('409 Conflict', 'changed')
                        if action == 'publish':
                            event['public'] = copy
                        else:
                            event['proposal'] = _fingerprint(copy)
                    events.append(event)
                    write_snapshot(journal, events)
            except SOURCE_ERRORS:
                return error('503 Service Unavailable', 'unavailable')
            return reply(start, '303 See Other', '', headers=[('Location', '/review' + suffix)])

        try:
            _, head, live, suppressed = _journal(journal)
        except SOURCE_ERRORS:
            return error('503 Service Unavailable', 'unavailable')

        def controls(key, action, copy):
            seen = revision(head, action, copy)
            return (f'<form method="post" action="/review{suffix}"><fieldset><legend>{m[action]}</legend>'
                    f'<input type="hidden" name="action" value="{action}"><input type="hidden" name="key" value="{key}">'
                    f'<input type="hidden" name="revision" value="{seen}">'
                    f'<input type="hidden" name="token" value="{token(key, action, seen)}">'
                    f'<label><input type="checkbox" name="confirm" value="yes" required> {m[action + "_confirm"]}</label>'
                    f'<label>{m["password"]} <input type="password" name="password" autocomplete="current-password" required></label>'
                    f'<button type="submit">{m[action]}</button></fieldset></form>')

        parts = []
        status = '200 OK'
        if review:
            parts.append(f'<p><a href="/{suffix}">{m["view"]}</a></p>')
            try:
                proposals = _proposals(source)
            except SOURCE_ERRORS:
                proposals = {}
                status = '503 Service Unavailable'
                parts.append(f'<p>{m["source_unavailable"]}</p>')
            for key in sorted(proposals.keys() | live.keys()):
                copy = proposals.get(key)
                parts.append(f'<section><h2>{key}</h2>')
                if key in live:
                    parts.append(f'<h3>{m["published"]}</h3>')
                    parts.extend(_article(live[key], locale, 'h4') for locale in MESSAGES)
                    parts.append(controls(key, 'withdraw', None))
                if copy is not None and copy != live.get(key):
                    parts.append(f'<h3>{m["preview"]}</h3>')
                    parts.extend(_article(copy, locale, 'h4') for locale in MESSAGES)
                    if suppressed.get(key) == _fingerprint(copy):
                        parts.append(f'<p>{m["suppressed"]}</p>')
                    else:
                        parts.extend(controls(key, action, copy) for action in ('publish', 'suppress'))
                parts.append('</section>')
            if not proposals and not live and status == '200 OK':
                parts.append(f'<p>{m["no_proposals"]}</p>')
        else:
            if not live:
                parts.append(f'<p>{m["empty"]}</p>')
            parts.extend(_article(live[key], lang, 'h2') for key in sorted(live))
            if user in publishers:
                parts.append(f'<p><a href="/review{suffix}">{m["review"]}</a></p>')
        other = 'en' if lang == 'nl' else 'nl'
        return reply(start, status, template.substitute(lang=lang, title=m['review' if review else 'view'],
                     name=escape(name), content=''.join(parts), other=other, route=route,
                     other_name=MESSAGES[other]['language_name']), 'text/html',
                     headers=[('Content-Security-Policy', "form-action 'self'")])

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'STATUS_LANG'))
