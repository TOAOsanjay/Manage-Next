"""Review and approve synthetic plan assignments without changing the shared catalog."""

import hmac
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON, load_solution, reply, serve_local, unique_keys
from snapshot import locked_directory, write_snapshot

MESSAGES = {lang: {**common, **json.loads((Path(__file__).with_name('locales') /
            f'plans.{lang}.json').read_text(encoding='utf-8'))} for lang, common in COMMON.items()}
MODE = 'synthetic-test-only'
KEY = r'[a-z][a-z0-9-]{0,63}'
DIGEST = r'[0-9a-f]{64}'
METRICS = ('seats', 'projects')
SOURCE_ERRORS = (ValueError, OSError, RuntimeError)
TEMPLATE = Template(Path(__file__).with_name('service_view.html').read_text(encoding='utf-8'))


@dataclass(frozen=True)
class _Solution:
    name: str
    scope: str
    readers: frozenset
    approvers: frozenset
    catalog: Path
    journal: Path
    allowed: tuple
    initial: dict
    usage: dict


def _valid_key(value):
    return isinstance(value, str) and fullmatch(KEY, value) is not None


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 120 and value.isprintable() and value == value.strip()


def _counts(value):
    return (isinstance(value, dict) and value.keys() == set(METRICS)
            and all(type(n) is int and 0 <= n <= 10**9 for n in value.values()))


def _assignment(value):
    return (isinstance(value, dict) and value.keys() == {'plan', 'limits'}
            and _valid_key(value['plan']) and _counts(value['limits']))


def _solution(config):
    name, journal, readers, mode, scope, approvers, catalog, allowed, initial, usage = load_solution(
        config, 'journal', 'mode', 'scope', 'approvers', 'catalog', 'plans', 'initial', 'usage')
    if (mode != MODE or not _valid_key(scope) or not _valid_key(catalog)
            or journal.parent != config.parent or not _text(name) or not all(map(_text, readers))
            or not isinstance(approvers, list) or not all(_text(u) and u in readers for u in approvers)
            or not isinstance(allowed, list) or not allowed or not all(map(_valid_key, allowed))
            or len(allowed) != len(set(allowed)) or not _assignment(initial) or not _counts(usage)):
        raise ValueError('Invalid synthetic plan configuration')
    return _Solution(name, scope, readers, frozenset(approvers), config.parent.parent / f'{catalog}.json',
                     journal, tuple(allowed), initial, usage)


def _load(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('Expected a local regular file')
    with path.open(encoding='utf-8') as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _catalog(solution):
    source = _load(solution.catalog)
    if not isinstance(source, dict) or source.keys() != {'version', 'mode', 'plans'} or (
            type(source['version']) is not int or source['version'] != 1 or source['mode'] != MODE):
        raise ValueError('Invalid synthetic catalog')
    plans = source['plans']
    if not isinstance(plans, dict) or not all(key in plans for key in solution.allowed):
        raise ValueError('Catalog is missing configured plans')
    for key, plan in plans.items():
        if (not _valid_key(key) or not isinstance(plan, dict) or plan.keys() != {'titles', 'limits'}
                or not _counts(plan['limits']) or not isinstance(plan['titles'], dict)
                or plan['titles'].keys() != MESSAGES.keys() or not all(map(_text, plan['titles'].values()))):
            raise ValueError('Invalid catalog plan')
    return plans


def _history(solution):
    events = _load(solution.journal)
    if not isinstance(events, list):
        raise ValueError('Invalid plan history')
    current = solution.initial
    for event in events:
        if (not isinstance(event, dict) or event.keys() != {'time', 'actor', 'action', 'outcome', 'before', 'after', 'usage'}
                or event['action'] != f'plans.approve:{solution.scope}' or event['outcome'] != 'success'
                or not _text(event['actor']) or not isinstance(event['time'], str)
                or not _assignment(event['before']) or event['before'] != current or not _assignment(event['after'])
                or event['after'] == current or not _counts(event['usage'])):
            raise ValueError('Invalid plan event')
        time = datetime.strptime(event['time'], '%Y-%m-%dT%H:%M:%SZ')
        if time.isoformat(timespec='seconds') + 'Z' != event['time']:
            raise ValueError('Invalid audit time')
        current = event['after']
    return events, current


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode('ascii')


def _revision(solution, events, current, target):
    return sha256(_json([solution.scope, solution.name, solution.journal.name, solution.catalog.name,
                         len(events), events[-1] if events else None, current, solution.usage, target])).hexdigest()


def _form(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if (env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded'
            or not 0 < size <= 8192):
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=4)
    if (len(raw) != size or fields.keys() != {'revision', 'token', 'confirm', 'password'}
            or any(len(values) != 1 for values in fields.values())):
        raise ValueError('Incomplete approval')
    return {key: values[0] for key, values in fields.items()}


def _target(plan, entry):
    return {'plan': plan, 'limits': entry['limits']}


def _describe(messages, assignment, usage=None):
    summary = messages['limits'].format(**assignment['limits'])
    if usage is not None:
        summary += ' · ' + messages['usage'].format(**usage)
    return f'<p><strong>{assignment["plan"]}</strong> · {summary}</p>'


def _impact(messages, before, after, usage):
    rows = []
    for metric in METRICS:
        old, new, used = before['limits'][metric], after['limits'][metric], usage[metric]
        detail = messages['impact'].format(metric=messages[metric], old=old, new=new, used=used,
                                           delta=new - old, excess=max(0, used - new))
        rows.append(f'<li>{detail}</li>')
    return '<ul>' + ''.join(rows) + '</ul>'


def create_app(config_path):
    """Use the gateway identity and fresh authentication callback for local synthetic approvals."""
    config = Path(config_path).resolve(strict=True)
    _solution(config)
    secret = token_bytes(32)

    def application(env, start):
        route, query, method = env['PATH_INFO'], env['QUERY_STRING'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        m = MESSAGES[lang]
        suffix = '?lang=nl' if lang == 'nl' else ''
        other = 'en' if lang == 'nl' else 'nl'
        user = env.get('REMOTE_USER')
        plan = route.removeprefix('/change/') if route.startswith('/change/') else ''
        preview = _valid_key(plan)
        views = {'/': 'overview', '/catalog': 'catalog', '/history': 'history', '/change': 'change'}
        change = route == '/change' or preview

        def error(status, key):
            return reply(start, status, m[key])

        if route not in views and not preview:
            return error('404 Not Found', 'not_found')
        try:
            solution = _solution(config)
        except SOURCE_ERRORS:
            return error('503 Service Unavailable', 'config_unavailable')
        if user not in (solution.approvers if change else solution.readers):
            return error('403 Forbidden', 'forbidden')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        if method != 'GET' and not (method == 'POST' and preview):
            return reply(start, '405 Method Not Allowed', m['invalid_method'],
                         headers=[('Allow', 'GET, POST' if preview else 'GET')])

        def render(content, status='200 OK', title=None):
            links = []
            for path, key in views.items():
                if path == '/change' and user not in solution.approvers:
                    continue
                if path == route:
                    links.append(f'<span aria-current="page">{m[key]}</span>')
                else:
                    links.append(f'<a href="{path}{suffix}">{m[key]}</a>')
            nav = f'<nav aria-label="{m["navigation"]}">' + ' · '.join(links) + '</nav>'
            body = TEMPLATE.substitute(lang=lang, title=title or m['preview' if preview else views[route]],
                                       name=escape(solution.name), route=route, other=other,
                                       other_name=MESSAGES[other]['language_name'], content=nav + content)
            return reply(start, status, body, 'text/html', headers=[('Content-Security-Policy', "form-action 'self'")])

        def problem(status, key):
            return render(f'<p>{m[key]}</p>', status, m['not_approved'] if method == 'POST' else None)

        def token(revision):
            return hmac.digest(secret, _json([user, plan, revision]), 'sha256').hex()

        if method == 'POST':
            try:
                form = _form(env)
            except ValueError:
                return problem('400 Bad Request', 'invalid_form')
            seen = form['revision']
            if (not fullmatch(DIGEST, seen) or not fullmatch(DIGEST, form['token'])
                    or not hmac.compare_digest(token(seen), form['token'])):
                return problem('403 Forbidden', 'invalid_form')
            if form['confirm'] != 'yes':
                return problem('400 Bad Request', 'confirm_required')
            verify = env.get('manage_next.reauthenticate')
            if not callable(verify) or not form['password'] or not verify(form['password']):
                return problem('403 Forbidden', 'auth_required')

        try:
            if method == 'POST':
                with locked_directory(config.parent):
                    solution = _solution(config)
                    if user not in solution.approvers:
                        return error('403 Forbidden', 'forbidden')
                    if plan not in solution.allowed:
                        return problem('409 Conflict', 'changed')
                    events, current = _history(solution)
                    entry = _catalog(solution)[plan]
                    target = _target(plan, entry)
                    if target == current or seen != _revision(solution, events, current, entry):
                        return problem('409 Conflict', 'changed')
                    events.append({'time': datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z'),
                                   'actor': user, 'action': f'plans.approve:{solution.scope}', 'outcome': 'success',
                                   'before': current, 'after': target, 'usage': solution.usage})
                    write_snapshot(solution.journal, events)
                return reply(start, '303 See Other', '', headers=[('Location', '/history' + suffix)])

            if preview and plan not in solution.allowed:
                return error('404 Not Found', 'not_found')
            if route == '/catalog':
                catalog = _catalog(solution)
                return render(''.join(f'<section><h2>{escape(catalog[key]["titles"][lang])}</h2>'
                                      f'{_describe(m, _target(key, catalog[key]))}</section>' for key in solution.allowed))
            events, current = _history(solution)
            if route == '/':
                return render(f'<p>{m["synthetic"]}</p><section><h2>{m["current"]}</h2>'
                              f'{_describe(m, current, solution.usage)}</section>')
            if route == '/history':
                items = (f'<section><h2>{m["transition"].format(old=event["before"]["plan"], new=event["after"]["plan"])}</h2>'
                         f'<p>{escape(event["actor"])} · <time datetime="{event["time"]}">{event["time"]}</time></p>'
                         f'{_impact(m, event["before"], event["after"], event["usage"])}</section>'
                         for event in reversed(events))
                return render(''.join(items) if events else f'<p>{m["empty_history"]}</p>')
            catalog = _catalog(solution)
        except SOURCE_ERRORS:
            return problem('503 Service Unavailable', 'unavailable')

        if not preview:
            choices = [f'<li><a href="/change/{key}{suffix}">{escape(catalog[key]["titles"][lang])} ({key})</a></li>'
                       for key in solution.allowed if _target(key, catalog[key]) != current]
            return render(f'<p>{m["choose"]}</p><ul>{"".join(choices)}</ul>' if choices else f'<p>{m["no_change"]}</p>')

        entry = catalog[plan]
        target = _target(plan, entry)
        if target == current:
            return problem('409 Conflict', 'changed')
        revision = _revision(solution, events, current, entry)
        return render(f'<section><h2>{m["transition"].format(old=current["plan"], new=plan)}</h2>'
                      f'<p>{m["candidate"].format(title=escape(entry["titles"][lang]))}</p>'
                      f'{_impact(m, current, target, solution.usage)}<p>{m["synthetic"]}</p>'
                      f'<form method="post" action="{route}{suffix}"><fieldset><legend>{m["approve"]}</legend>'
                      f'<input type="hidden" name="revision" value="{revision}">'
                      f'<input type="hidden" name="token" value="{token(revision)}">'
                      f'<label for="confirm"><input id="confirm" type="checkbox" name="confirm" value="yes" required> {m["confirm"]}</label>'
                      f'<label for="password">{m["password"]}</label>'
                      '<p><input id="password" type="password" name="password" autocomplete="current-password" required></p>'
                      f'<button type="submit">{m["approve"]}</button></fieldset></form></section>')

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'PLANS_LANG'))
