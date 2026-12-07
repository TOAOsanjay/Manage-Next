"""Acknowledge synthetic operational signals in a solution-local audit journal."""

import hmac
import json
import sys
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON, load_solution, page_link, reply, serve_local, unique_keys
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name('locales') / f'signals.{lang}.json').read_text(encoding='utf-8'))}
    for lang, common in COMMON.items()
}
MODE = 'synthetic-test-only'
KEY = r'[a-z0-9][a-z0-9-]{0,63}'
DIGEST = r'[a-f0-9]{64}'
ACTION = 'signals.acknowledge:'
STORAGE_ERRORS = (OSError, ValueError, RuntimeError)
FAILURES = {'source_unknown': '409 Conflict', 'source_stale': '409 Conflict',
            'source_unavailable': '503 Service Unavailable', 'journal_unavailable': '503 Service Unavailable',
            'expired': '409 Conflict', 'acknowledged': '409 Conflict', 'signal_changed': '409 Conflict'}


def _text(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value.strip()


def _read(path, config):
    if solution_path(path, config) != path or not path.is_file():
        raise ValueError('Expected a separate solution-local file')
    with path.open(encoding='utf-8') as file:
        return json.load(file, object_pairs_hook=unique_keys)


class SignalRegister:
    def __init__(self, path):
        self.config = Path(path).resolve(strict=True)
        (self.name, self.journal, self.readers, mode, self.scope, operators, source,
         self.max_age) = load_solution(self.config, 'events', 'mode', 'scope', 'operators',
                                       'source', 'max_age_hours')
        if (mode != MODE or not isinstance(self.scope, str) or not fullmatch(KEY, self.scope)
                or type(self.max_age) is not int or self.max_age <= 0
                or not all(_text(user, 128) for user in self.readers)
                or not isinstance(operators, dict)
                or any(user not in self.readers or grants != ['acknowledge'] for user, grants in operators.items())
                or not _text(source, 256)):
            raise ValueError('Invalid signal configuration')
        relative = Path(source)
        self.source = self.config.parent / relative
        if (relative.is_absolute() or '..' in relative.parts or self.source == self.journal
                or solution_path(self.source, self.config) != self.source):
            raise ValueError('Expected a separate solution-local source')
        self.operators = frozenset(operators)

    def observation(self, clock):
        try:
            data = _read(self.source, self.config)
            if not isinstance(data, dict) or data.get('mode') != MODE or data.get('scope') != self.scope:
                raise ValueError('Invalid signal source identity')
            if data.keys() == {'mode', 'scope', 'status'} and data['status'] == 'unknown':
                return 'source_unknown', None, {}, None
            if (data.keys() != {'mode', 'scope', 'status', 'observed_at', 'signals'}
                    or data['status'] != 'available' or not isinstance(data['signals'], list)):
                raise ValueError('Invalid signal snapshot')
            timestamp = data['observed_at']
            observed = _instant(timestamp)
            rows = {}
            for row in data['signals']:
                if not isinstance(row, dict) or row.keys() != {'id', 'en', 'nl', 'expires_at'}:
                    raise ValueError('Invalid signal')
                ident = row['id']
                if (not isinstance(ident, str) or not fullmatch(KEY, ident) or ident in rows
                        or not all(_text(row[lang], 160) for lang in MESSAGES)):
                    raise ValueError('Invalid signal')
                expiry = _instant(row['expires_at'])
                rows[ident] = (row, expiry)
            now = clock()
            if observed > now:
                raise ValueError('Future observation')
        except STORAGE_ERRORS:
            return 'source_unavailable', None, {}, None
        state = 'source_stale' if (now - observed).total_seconds() > self.max_age * 3600 else 'source_fresh'
        return state, timestamp, rows, now

    def audit(self):
        events = _read(self.journal, self.config)
        if not isinstance(events, list):
            raise ValueError('Invalid acknowledgment journal')
        by_id = {}
        for event in events:
            if (not isinstance(event, dict) or event.keys() != {'scope', 'actor', 'time', 'action', 'outcome'}
                    or event['scope'] != self.scope or event['outcome'] != 'success'
                    or not _text(event['actor'], 128) or not isinstance(event['action'], str)):
                raise ValueError('Invalid acknowledgment')
            ident = event['action'].removeprefix(ACTION)
            if ident == event['action'] or not fullmatch(KEY, ident) or ident in by_id:
                raise ValueError('Invalid or duplicate acknowledgment')
            _instant(event['time'])
            by_id[ident] = event
        return events, by_id

    def acknowledge(self, ident, revision, actor, clock):
        with locked_directory(self.journal.parent):
            events, acknowledgments = self.audit()
            if ident in acknowledgments:
                return 'acknowledged'
            state, _, rows, now = self.observation(clock)
            if state != 'source_fresh':
                return state
            if ident not in rows:
                return 'signal_changed'
            row, expiry = rows[ident]
            if now >= expiry:
                return 'expired'
            if revision != _revision(row):
                return 'signal_changed'
            events.append(dict(scope=self.scope, actor=actor, time=now.strftime('%Y-%m-%dT%H:%M:%SZ'),
                               action=ACTION + ident, outcome='success'))
            write_snapshot(self.journal, events)
        return None


def _revision(row):
    return sha256(json.dumps(row, sort_keys=True).encode('ascii')).hexdigest()


def _token(secret, actor, ident, revision):
    payload = json.dumps([actor, ident, revision]).encode('ascii')
    return hmac.digest(secret, payload, 'sha256').hex()


def _form_data(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded' or not 0 < size <= 512:
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), strict_parsing=True, errors='strict', max_num_fields=2)
    if (len(raw) != size or fields.keys() != {'revision', 'token'}
            or any(len(values) != 1 or not fullmatch(DIGEST, values[0]) for values in fields.values())):
        raise ValueError('Invalid form')
    return fields['revision'][0], fields['token'][0]


def _time(value):
    return f'<time datetime="{value}">{value.replace("T", " ")[:-1]} UTC</time>'


def _signal_rows(rows, acknowledgments, m, lang, now, form):
    parts = []
    for ident, (row, expiry) in rows.items():
        heading = f'signal-{ident}'
        parts.append(f'<section aria-labelledby="{heading}"><h2 id="{heading}">{escape(row[lang])}</h2>'
                     f'<p>{m["expires_at"].format(time=_time(row["expires_at"]))}</p>')
        event = acknowledgments.get(ident)
        if now >= expiry:
            parts.append(f'<p>{m["expired"]}</p>')
        if event:
            parts.append(f'<p>{m["receipt"].format(actor=escape(event["actor"]), time=_time(event["time"]))}</p>')
        else:
            parts.append(f'<p>{m["pending"]}</p>')
            if now < expiry and form is not None:
                parts.append(form(heading, ident, row))
        parts.append('</section>')
    return ''.join(parts)


def create_app(config_path, *, clock=partial(datetime.now, timezone.utc)):
    register = SignalRegister(config_path)
    secret = token_bytes(32)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))
    name = escape(register.name)

    def application(env, start):
        query, path, method = env['QUERY_STRING'], env['PATH_INFO'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        other = 'en' if lang == 'nl' else 'nl'
        m = MESSAGES[lang]
        user = env.get('REMOTE_USER')
        url = page_link(lang)
        target = fullmatch(f'/signals/({KEY})/acknowledge', path)

        def render(status, content, headers=()):
            body = template.substitute(lang=lang, title=m['title'], name=name, boundary=m['boundary'],
                                       content=content, other=other, other_href=page_link(other),
                                       other_name=MESSAGES[other]['language_name'])
            result = reply(start, status, body, 'text/html',
                           [('Content-Security-Policy', "form-action 'self'"), *headers])
            return [] if method == 'HEAD' else result

        def error(status, code, headers=()):
            back = f'<p><a href="{url}">{m["reload"]}</a></p>' if code in FAILURES or code == 'invalid_form' else ''
            return render(status, f'<p><strong>{m[code]}</strong></p>{back}', headers)

        if user not in register.readers:
            return error('403 Forbidden', 'forbidden')
        if path != '/' and target is None:
            return error('404 Not Found', 'not_found')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        if target:
            if method != 'POST':
                return error('405 Method Not Allowed', 'invalid_method', [('Allow', 'POST')])
            if user not in register.operators:
                return error('403 Forbidden', 'forbidden')
            ident = target[1]
            try:
                revision, token = _form_data(env)
            except ValueError:
                return error('400 Bad Request', 'invalid_form')
            if not hmac.compare_digest(token, _token(secret, user, ident, revision)):
                return error('403 Forbidden', 'forbidden')
            try:
                failure = register.acknowledge(ident, revision, user, clock)
            except STORAGE_ERRORS:
                failure = 'journal_unavailable'
            if failure:
                return error(FAILURES[failure], failure)
            return reply(start, '303 See Other', '', headers=[('Location', f'{url}#signal-{ident}')])

        if method not in ('GET', 'HEAD'):
            return error('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, HEAD')])
        state, observed, rows, now = register.observation(clock)
        if state == 'source_unavailable':
            return error(FAILURES[state], state)
        content = f'<p><strong>{m[state]}</strong></p>'
        if observed is not None:
            content += f'<p>{m["observed_at"].format(time=_time(observed))}</p>'
        if not rows:
            if state == 'source_fresh':
                content += f'<p>{m["empty"]}</p>'
            return render('200 OK', content)
        try:
            _, acknowledgments = register.audit()
        except STORAGE_ERRORS:
            return error(FAILURES['journal_unavailable'], 'journal_unavailable')

        def form(heading, ident, row):
            revision = _revision(row)
            token = _token(secret, user, ident, revision)
            suffix = '?lang=nl' if lang == 'nl' else ''
            return (f'<form method="post" action="/signals/{ident}/acknowledge{suffix}" aria-labelledby="{heading}">'
                    f'<input type="hidden" name="revision" value="{revision}">'
                    f'<input type="hidden" name="token" value="{token}">'
                    f'<button type="submit">{m["submit"]}</button></form>')

        action = form if state == 'source_fresh' and user in register.operators else None
        return render('200 OK', content + _signal_rows(rows, acknowledgments, m, lang, now, action))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'SIGNALS_LANG'))
