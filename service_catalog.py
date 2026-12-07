"""Inspect synthetic service health and authorize exact, solution-owned loopback handoffs."""

import hmac
import json
import re
import sys
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON, FIELDS, OUTCOMES, load_solution, reply, serve_local, unique_keys
from resources import HEALTH, RESOURCE_ID, SyntheticJsonAdapter
from snapshot import locked_directory, write_snapshot


MESSAGES = {lang: {**common, **json.loads((Path(__file__).with_name('locales') /
            f'catalog.{lang}.json').read_text(encoding='utf-8'))} for lang, common in COMMON.items()}
# A literal loopback authority and plain path segments only. No DNS, URL decoding or normalization.
DESTINATION = re.compile(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})/(?:[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)*/?)?')
SOURCE_ERRORS = (ValueError, OSError, RuntimeError)


def _services(entries, readers):
    if not isinstance(entries, dict):
        raise ValueError('Expected services keyed by ID')
    for key, entry in entries.items():
        if (not RESOURCE_ID.fullmatch(key) or not isinstance(entry, dict)
                or entry.keys() != {'en', 'nl', 'destination', 'openers'}):
            raise ValueError('Invalid service entry')
        for lang in MESSAGES:
            if not isinstance(entry[lang], str) or not entry[lang].strip():
                raise ValueError('Both service names are required')
            entry[lang].encode('utf-8')
        url = entry['destination']
        match = DESTINATION.fullmatch(url) if isinstance(url, str) else None
        if not match or not 1024 <= int(match[1]) <= 65535:
            raise ValueError('Expected an approved loopback destination')
        users = entry['openers']
        if not isinstance(users, list) or not all(isinstance(u, str) and u in readers for u in users):
            raise ValueError('Service openers must be readers of this solution')
        entry['openers'] = frozenset(users)
    return entries


def _decision(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded' or not 0 < size <= 8192:
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), strict_parsing=True, errors='strict', keep_blank_values=True, max_num_fields=3)
    if len(raw) != size or fields.keys() != {'token', 'confirm', 'password'} or any(len(v) != 1 for v in fields.values()):
        raise ValueError('Invalid fields')
    return {k: v[0] for k, v in fields.items()}


def _record(path, actor, key, outcome):
    with locked_directory(path.parent):
        if path.resolve(strict=True) != path or not path.is_file():
            raise ValueError('Expected a local journal')
        events = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_keys)
        if not isinstance(events, list):
            raise ValueError('Expected a catalog journal')
        for event in events:
            if (not isinstance(event, dict) or event.keys() != set(FIELDS)
                    or not all(isinstance(v, str) and v for v in event.values())
                    or event['outcome'] not in OUTCOMES or not event['action'].startswith('catalog.open:')
                    or not RESOURCE_ID.fullmatch(event['action'].removeprefix('catalog.open:'))):
                raise ValueError('Invalid catalog event')
            datetime.strptime(event['time'], '%Y-%m-%dT%H:%M:%SZ')
        events.append({'time': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                       'actor': actor, 'action': 'catalog.open:' + key, 'outcome': outcome})
        write_snapshot(path, events)


def create_app(config_path):
    config = Path(config_path).resolve(strict=True)
    name, source, readers, entries = load_solution(config, 'health', 'services')
    services = _services(entries, readers)
    health = SyntheticJsonAdapter(source, config)
    journal = config.parent / 'catalog-openings.json'
    if journal in (config, source):
        raise ValueError('Journal must be separate from configuration and observations')
    template = Template(Path(__file__).with_name('service_view.html').read_text(encoding='utf-8'))
    secret = token_bytes(32)

    def application(env, start):
        route, query, method = env['PATH_INFO'], env['QUERY_STRING'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        m = MESSAGES[lang]
        suffix = '?lang=nl' if lang == 'nl' else ''
        user = env.get('REMOTE_USER')

        def error(status, message):
            return reply(start, status, m[message])

        if user not in readers:
            return error('403 Forbidden', 'forbidden')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        key = route.removeprefix('/open/')
        if route != '/' and (not route.startswith('/open/') or key not in services):
            return error('404 Not Found', 'not_found')
        if method != 'GET' and not (route != '/' and method == 'POST'):
            return reply(start, '405 Method Not Allowed', m['invalid_method'], headers=[('Allow', 'GET' if route == '/' else 'GET, POST')])

        policy = "form-action 'none'"
        title = m['title']
        if route == '/':
            try:
                rows = health.read()
            except SOURCE_ERRORS:
                rows = {}
            parts = []
            for service, entry in services.items():
                row = rows.get(service)
                state = row.get('health') if isinstance(row, dict) and row.get('kind') == 'service' else None
                label = escape(entry[lang])
                review = (f'<p><a href="/open/{service}{suffix}">{m["review"].format(service=label)}</a></p>'
                          if user in entry['openers'] else '')
                parts.append(f'<section><h2>{label}</h2><p>{m["reported"]}: {m[state if state in HEALTH else "unknown"]}</p>{review}</section>')
            content = ''.join(parts) or f'<p>{m["empty"]}</p>'
        else:
            entry = services[key]
            destination = entry['destination']
            allowed = user in entry['openers']
            token = hmac.digest(secret, json.dumps([user, key, destination]).encode('ascii'), 'sha256').hex()
            if method == 'POST':
                status, reason = '403 Forbidden', 'forbidden'
                if allowed:
                    try:
                        form = _decision(env)
                    except ValueError:
                        status, reason = '400 Bad Request', 'invalid_form'
                    else:
                        verify = env.get('manage_next.reauthenticate')
                        if not hmac.compare_digest(token.encode(), form['token'].encode()):
                            reason = 'invalid_form'
                        elif form['confirm'] != 'yes':
                            status, reason = '400 Bad Request', 'invalid_form'
                        elif not callable(verify) or not form['password'] or not verify(form['password']):
                            reason = 'auth_required'
                        else:
                            status = '303 See Other'
                opened = status == '303 See Other'
                try:
                    _record(journal, user, key, 'success' if opened else 'failed')
                except SOURCE_ERRORS:
                    return error('503 Service Unavailable', 'audit_unavailable')
                if not opened:
                    return error(status, reason)
                return reply(start, status, '', headers=[('Location', destination), ('Referrer-Policy', 'no-referrer')])
            if not allowed:
                return error('403 Forbidden', 'forbidden')
            title = m['review'].format(service=escape(entry[lang]))
            # Chromium applies form-action to the 303 as well as the original same-origin POST.
            policy = f"form-action 'self' {destination}"
            content = (f'<p><a href="/{suffix}">{m["back"]}</a></p><p>{m["destination"]}: <code>{destination}</code></p>'
                       f'<form method="post" action="{route}{suffix}"><fieldset><legend>{m["before_open"]}</legend>'
                       f'<input type="hidden" name="token" value="{token}"><label><input type="checkbox" required name="confirm" value="yes"> {m["confirm"]}</label>'
                       f'<label>{m["password"]} <input type="password" name="password" autocomplete="current-password" required></label>'
                       f'<button type="submit">{m["open"]}</button></fieldset></form>')
        other = 'en' if lang == 'nl' else 'nl'
        return reply(start, '200 OK', template.substitute(lang=lang, title=title, name=escape(name), content=content,
                     route=route, other=other, other_name=MESSAGES[other]['language_name']), 'text/html',
                     headers=[('Content-Security-Policy', policy), ('Referrer-Policy', 'no-referrer')])

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'CATALOG_LANG'))
