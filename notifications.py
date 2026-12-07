"""Solution-local notification inbox using the gateway's authenticated REMOTE_USER."""

import json
import sys
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from stat import S_ISREG
from string import Template
from urllib.parse import parse_qs, urlencode

from account_forms import account_csrf, read_form
from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, reply, serve_local, unique_keys
from snapshot import locked_directory, write_snapshot


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name('locales') / f'notifications.{lang}.json').read_text(encoding='utf-8'))}
    for lang, common in COMMON_MESSAGES.items()
}
PAGE_SIZE = 20
ID_PATTERN = r'[a-zA-Z0-9_-]{1,64}'
FORM_POLICY = [('Content-Security-Policy', "form-action 'self'")]


def _timestamp(value):
    if not isinstance(value, str):
        raise ValueError('Expected a UTC timestamp')
    parsed = datetime.strptime(value, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=timezone.utc)
    if parsed.isoformat(timespec='seconds').replace('+00:00', 'Z') != value:
        raise ValueError('Expected a canonical UTC timestamp')
    return parsed


def _read_current(path, user, now):
    info = path.stat()
    if not S_ISREG(info.st_mode) or info.st_nlink != 1 or path.resolve(strict=True) != path:
        raise ValueError('Expected an unshared, regular solution snapshot')
    with path.open(encoding='utf-8') as file:
        source = json.load(file, object_pairs_hook=unique_keys)
    if not isinstance(source, dict) or source.keys() != {'observed_at', 'accounts'}:
        raise ValueError('Invalid notification snapshot')
    observed = _timestamp(source['observed_at'])
    if observed > now or not isinstance(source['accounts'], dict):
        raise ValueError('Invalid notification observation')
    rows = source['accounts'].get(user)
    if not isinstance(rows, dict):
        raise ValueError('No observation for this account')
    for key, row in rows.items():
        if (not fullmatch(ID_PATTERN, key) or not isinstance(row, dict)
                or row.keys() != {'created_at', 'title', 'detail', 'read'}
                or type(row['read']) is not bool or _timestamp(row['created_at']) > observed):
            raise ValueError('Invalid notification')
        for field in ('title', 'detail'):
            copy = row[field]
            if not isinstance(copy, dict) or copy.keys() != MESSAGES.keys():
                raise ValueError('Expected bilingual notification copy')
            for text in copy.values():
                if not isinstance(text, str) or not text.strip():
                    raise ValueError('Expected non-empty notification text')
                text.encode('utf-8')
    return source, rows, observed


def _url(lang, page=1, notice=None):
    params = {} if lang == 'en' else {'lang': lang}
    if page != 1:
        params['page'] = page
    if notice is not None:
        params['notice'] = notice
    return '/?' + urlencode(params) if params else '/'


def _time(value):
    return f'<time datetime="{value}">{value.replace("T", " ")[:-1]} UTC</time>'


def _revision(source, rows):
    return sha256(json.dumps([source['observed_at'], rows], sort_keys=True).encode('ascii')).hexdigest()


def _form(action, label, revision, csrf):
    return (f'<form method="post" action="{escape(action)}">'
            f'<input type="hidden" name="revision" value="{revision}">'
            f'<input type="hidden" name="csrf" value="{csrf}">'
            f'<button type="submit">{label}</button></form>')


def _inbox(rows, messages, lang, page, pages, unread, form):
    summary = messages['summary'].format(total=len(rows), unread=unread)
    ordered = sorted(rows, key=lambda key: (rows[key]['created_at'], key), reverse=True)
    offset = (page - 1) * PAGE_SIZE
    items = []
    for key in ordered[offset:offset + PAGE_SIZE]:
        row = rows[key]
        state = messages['read' if row['read'] else 'unread']
        items.append(f'<li><a href="{escape(_url(lang, page, key))}">{escape(row["title"][lang])}</a>'
                     f'<p>{state} · {_time(row["created_at"])}</p></li>')
    pagination = []
    if page > 1:
        pagination.append(f'<a href="{escape(_url(lang, page - 1))}">{messages["previous_page"]}</a>')
    pagination.append(f'<span>{messages["page_position"].format(page=page, pages=pages)}</span>')
    if page < pages:
        pagination.append(f'<a href="{escape(_url(lang, page + 1))}">{messages["next_page"]}</a>')
    nav = f'<nav aria-label="{messages["pagination"]}">{"".join(pagination)}</nav>' if pages > 1 else ''
    return f'<p>{summary}</p>{form}<ul>{"".join(items)}</ul>{nav}'


def create_app(config_path, *, clock=partial(datetime.now, timezone.utc)):
    name, path, readers, max_age = load_solution(config_path, 'notifications', 'max_age_hours')
    if type(max_age) is not int or max_age <= 0:
        raise ValueError('Expected a positive whole-hour freshness limit')
    solution = escape(name)
    token, valid_token = account_csrf()
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def application(env, start):
        user = env.get('REMOTE_USER')
        method = env['REQUEST_METHOD']
        try:
            query = parse_qs(env['QUERY_STRING'], keep_blank_values=True, max_num_fields=3, errors='strict')
        except ValueError:
            query = None
        lang = 'nl' if query and query.get('lang') == ['nl'] else 'en'
        messages = MESSAGES[lang]

        def fail(status, key, headers=()):
            return reply(start, status, messages[key], headers=headers)

        if env['PATH_INFO'] != '/':
            return fail('404 Not Found', 'not_found')
        if user not in readers:
            return fail('403 Forbidden', 'forbidden')
        if method not in ('GET', 'POST'):
            return fail('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST')])
        if (query is None or query.keys() - {'lang', 'page', 'notice'}
                or any(len(values) != 1 for values in query.values())
                or query.get('lang', [lang])[0] not in MESSAGES
                or not fullmatch(r'[1-9][0-9]{0,8}', query.get('page', ['1'])[0])
                or ('notice' in query and not fullmatch(ID_PATTERN, query['notice'][0]))):
            return fail('400 Bad Request', 'invalid_selection')
        page = int(query.get('page', ['1'])[0])
        notice = query.get('notice', [None])[0]
        target = (user, notice)
        location = _url(lang, page, notice)

        def render(content, status='200 OK', *, heading=None, observed=None):
            other = 'en' if lang == 'nl' else 'nl'
            evidence = (f'<p>{messages["observed_at"].format(time=_time(observed))}</p>' if observed else '')
            html = template.substitute(messages, lang=lang, solution=solution, heading=heading or messages['title'],
                                       evidence=evidence, content=content, other=other,
                                       other_href=escape(_url(other, page, notice)),
                                       other_label=MESSAGES[other]['language_name'])
            return reply(start, status, html, 'text/html', headers=FORM_POLICY)

        def source_problem(key, status, observed=None):
            return render(f'<p><strong>{messages[key]}</strong></p>'
                          f'<p><a href="{escape(location)}">{messages["try_again"]}</a></p>', status,
                          observed=observed)

        def current():
            now = clock()
            source, rows, observed = _read_current(path, user, now)
            return source, rows, (now - observed).total_seconds() > max_age * 3600

        if method == 'POST':
            try:
                fields = read_form(env, {'revision', 'csrf'})
            except ValueError:
                return fail('400 Bad Request', 'invalid_selection')
            if not valid_token(target, fields['revision'], fields['csrf']):
                return fail('403 Forbidden', 'invalid_csrf')
            try:
                with locked_directory(path.parent):
                    source, rows, stale = current()
                    if stale:
                        return source_problem('stale', '409 Conflict', source['observed_at'])
                    if notice is not None and notice not in rows:
                        return fail('404 Not Found', 'notice_missing')
                    if fields['revision'] != _revision(source, rows):
                        return source_problem('changed', '409 Conflict')
                    if notice is None and page > max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE):
                        return fail('404 Not Found', 'page_not_found')
                    selected = rows.values() if notice is None else (rows[notice],)
                    changed = False
                    for row in selected:
                        if not row['read']:
                            row['read'] = True
                            changed = True
                    if changed:
                        write_snapshot(path, source)
            except (OSError, ValueError, RuntimeError):
                return source_problem('unavailable', '503 Service Unavailable')
            return reply(start, '303 See Other', '', headers=[('Location', location)])

        try:
            source, rows, stale = current()
        except (OSError, ValueError, RuntimeError):
            return source_problem('unavailable', '503 Service Unavailable')
        observed = source['observed_at']
        if stale:
            return source_problem('stale', '200 OK', observed)
        pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
        if notice is None and page > pages:
            return fail('404 Not Found', 'page_not_found')

        def mark(label):
            revision = _revision(source, rows)
            return _form(location, messages[label], revision, token(target, revision))

        if notice is not None:
            row = rows.get(notice)
            if row is None:
                return fail('404 Not Found', 'notice_missing')
            state = messages['read' if row['read'] else 'unread']
            back = _url(lang, min(page, pages))
            content = (f'<p><a href="{escape(back)}">{messages["back"]}</a></p>'
                       f'<p>{state} · {_time(row["created_at"])}</p>'
                       f'<p class="detail">{escape(row["detail"][lang])}</p>'
                       + ('' if row['read'] else mark('mark_one')))
            return render(content, heading=escape(row['title'][lang]), observed=observed)
        if not rows:
            return render(f'<p>{messages["empty"]}</p>', observed=observed)
        unread = sum(not row['read'] for row in rows.values())
        bulk = mark('mark_all') if unread else ''
        return render(_inbox(rows, messages, lang, page, pages, unread, bulk), observed=observed)

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'NOTIFICATIONS_LANG'))
