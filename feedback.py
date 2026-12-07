"""Loopback feedback intake and human review. No execution or delivery backend."""

import hmac
import json
from html import escape
from pathlib import Path
from secrets import token_bytes, token_hex
from string import Template
import sys
import time
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON, load_solution, local_login, reply, serve_local
import feedback_store as store
from snapshot import locked_directory, write_snapshot

ROOT = Path(__file__).resolve().parent
MESSAGES = {lang: {**common, **json.loads((ROOT / 'locales' / f'feedback.{lang}.json').read_text('utf-8'))}
            for lang, common in COMMON.items()}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
PUBLIC_LIMIT = 3
WINDOW = 60
MAX_FORM = 32768


def read_form(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if not 0 < size <= MAX_FORM or env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded':
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), strict_parsing=True, errors='strict', keep_blank_values=True, max_num_fields=8)
    if len(raw) != size or any(len(values) != 1 for values in fields.values()):
        raise ValueError('Invalid fields')
    return {key: values[0] for key, values in fields.items()}


def hidden(name, value):
    return f'<input type="hidden" name="{name}" value="{escape(str(value))}">'


def intake_form(route, m, token):
    return (f'<p>{m["intake_help"]}</p><form action="{route}" method="post">{hidden("token", token)}'
            f'<label class="field" for="message">{m["message"]}</label>'
            '<textarea id="message" name="message" maxlength="2000" rows="4" required></textarea>'
            f'<label class="field" for="proposal">{m["proposal"]}</label>'
            '<textarea id="proposal" name="proposal" maxlength="1000" rows="2"></textarea>'
            f'<label class="field" for="attachment">{m["attachment"]}</label>'
            f'<input type="file" name="attachment" id="attachment" aria-describedby="redaction">'
            f'<p id="redaction">{m["redaction"]}</p><button type="submit">{m["submit"]}</button></form>')


def choices(name, options, m):
    return (f'<fieldset><legend>{m[name]}</legend>' + ''.join(
        f'<label class="option"><input type="radio" name="{name}" value="{v}" required> {m[v]}</label>'
        for v in options) + '</fieldset>')


def review_form(action, route, ticket, m, fields=''):
    return (f'<form method="post" action="{route}" aria-label="{m[action]}">{ticket}{hidden("action", action)}'
            f'{fields}<p><label><input type="checkbox" required name="confirm" value="yes"> {m[action + "_confirm"]}</label></p>'
            f'<label>{m["password"]} <input required type="password" name="password" autocomplete="current-password"></label>'
            f'<p><button type="submit">{m[action]}</button></p></form>')


def create_app(config_path, *, clock=time.time):
    config = Path(config_path).resolve(strict=True)
    name, journal, members, reviewers, erasers, public = load_solution(config, 'journal', 'reviewers', 'erasers', 'public_intake')
    for group in (reviewers, erasers):
        if not isinstance(group, list) or not all(isinstance(u, str) and u in members for u in group):
            raise ValueError('Invalid feedback grants')
    reviewers, erasers = frozenset(reviewers), frozenset(erasers)
    evidence = config.parent / 'feedback-evidence.json'
    policy = config.parent / 'feedback-policy.json'
    if not erasers <= reviewers or type(public) is not bool or len({journal, config, evidence, policy}) != 4:
        raise ValueError('Invalid feedback solution')
    secret = token_bytes(32)
    template = Template((ROOT / 'knowledge.html').read_text('utf-8'))

    def application(env, start):
        path = env['PATH_INFO']
        query = env.get('QUERY_STRING', '')
        lang = 'nl' if query == 'lang=nl' else 'en'
        m = MESSAGES[lang]
        suffix = '?lang=nl' if lang == 'nl' else ''
        other = 'en' if lang == 'nl' else 'nl'
        anonymous = path == '/public'
        user = None if anonymous else env.get('REMOTE_USER')
        intake = anonymous or path == '/'
        rid = path.removeprefix('/inbox/') if path.startswith('/inbox/') else ''
        method = env['REQUEST_METHOD']

        def error(status, msg, headers=()):
            return reply(start, status, m[msg], headers=headers)

        if not intake and path != '/inbox' and not store.key(rid):
            return error('404 Not Found', 'not_found')
        if (anonymous and not public) or (not anonymous and user not in (members if intake else reviewers)):
            return error('403 Forbidden', 'forbidden')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_form')
        if method != 'GET' and not (method == 'POST' and (intake or rid)):
            return error('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST' if intake or rid else 'GET')])

        def page(title, content, status='200 OK'):
            return reply(start, status, template.substitute(lang=lang, title=m[title], name=escape(name), content=content,
                         back='', other=other, other_label=MESSAGES[other]['language_name'], other_url=path+'?lang='+other),
                         'text/html', headers=[('Content-Security-Policy', "form-action 'self'")])

        def token(action, version='', proof=''):
            return hmac.digest(secret, json.dumps([user, path, action, version, proof]).encode('ascii'), 'sha256').hex()

        def valid_token(fields, expected):
            return hmac.compare_digest(fields.get('token', '').encode(), expected.encode())

        route = path + suffix
        inbox = f'<p><a href="/inbox{suffix}">{m["inbox"]}</a></p>' if user in reviewers else ''
        if intake and method == 'GET':
            return page('public' if anonymous else 'member', intake_form(route, m, token('submit')) + inbox)
        if method == 'POST':
            try:
                fields = read_form(env)
            except ValueError:
                return error('400 Bad Request', 'invalid_form')
            if intake:
                if not valid_token(fields, token('submit')):
                    return error('403 Forbidden', 'invalid_form')
                if (fields.keys() - {'message', 'proposal', 'attachment', 'token'} or not store.text(fields.get('message'), 2000)
                        or (fields.get('proposal') and not store.text(fields['proposal'], 1000))):
                    return error('400 Bad Request', 'invalid_form')
            else:
                action = fields.get('action')
                expected = {'action', 'confirm', 'password', 'version', 'token'}
                if action == 'decide':
                    expected.update(('classification', 'decision'))
                elif action == 'link':
                    expected.add('proof')
                elif action != 'erase' or user not in erasers:
                    return error('403 Forbidden', 'forbidden')
                if (fields.keys() != expected or fields['confirm'] != 'yes' or
                    (action == 'decide' and (fields['decision'] not in store.DECISIONS or fields['classification'] not in store.CLASSES))):
                    return error('400 Bad Request', 'invalid_form')
                if not valid_token(fields, token(action, fields['version'], fields.get('proof', ''))):
                    return error('403 Forbidden', 'invalid_form')
                verify = env.get('manage_next.reauthenticate')
                if not fields['password'] or not callable(verify) or not verify(fields['password']):
                    return error('403 Forbidden', 'auth_required')
            try:
                with locked_directory(config.parent):
                    events, records = store.journal(journal)
                    now = clock()
                    if intake:
                        if anonymous:
                            cutoff = store.timestamp(now - WINDOW)
                            if sum(e['time'] > cutoff and e['action'].startswith('feedback.public:') for e in events) >= PUBLIC_LIMIT:
                                return error('429 Too Many Requests', 'limited', [('Retry-After', str(WINDOW))])
                        events.append(store.event(user or 'public', 'public' if anonymous else 'member', token_hex(16), now,
                                      message=fields['message'], proposal=fields.get('proposal', ''),
                                      attachment_redacted=bool(fields.get('attachment'))))
                    else:
                        record = records.get(rid)
                        if not record or store.digest(record) != fields['version']:
                            return error('409 Conflict', 'changed')
                        metadata = {}
                        if action == 'decide':
                            metadata = {'decision': fields['decision'], 'classification': fields['classification'], 'version': record['version'] + 1}
                        elif action == 'link':
                            proof = store.proof(evidence, rid, record)
                            if not proof or store.digest(proof) != fields['proof'] or record['link'] == fields['proof']:
                                return error('409 Conflict', 'changed')
                            metadata = {'proof': fields['proof']}
                        else:
                            if not store.is_fixture(record) or not store.erasure_allowed(policy, rid):
                                return error('403 Forbidden', 'forbidden')
                            for field in ('message', 'proposal', 'attachment_redacted'):
                                del record['submission'][field]
                        events.append(store.event(user, action, rid, now, **metadata))
                    write_snapshot(journal, events)
            except SOURCE_ERRORS:
                return error('503 Service Unavailable', 'unavailable')
            if intake:
                return page('received', f'<p>{m["receipt"]}</p><a href="{route}">{m["another"]}</a>{inbox}', '201 Created')
            return reply(start, '303 See Other', '', headers=[('Location', ('/inbox'+suffix) if action == 'erase' else route)])

        try:
            _, records = store.journal(journal)
        except SOURCE_ERRORS:
            return error('503 Service Unavailable', 'unavailable')
        if not rid:
            rows = ''.join(f'<li><a href="/inbox/{k}{suffix}">{escape(r["submission"]["message"][:100])}</a>'
                           f' · {m[r["decision"]["decision"] if r["decision"] else "pending"]}</li>'
                           for k, r in reversed(records.items()))
            return page('inbox', (f'<ul>{rows}</ul>' if rows else f'<p>{m["empty"]}</p>') + f'<a href="/{suffix}">{m["member"]}</a>')
        if rid not in records:
            return error('404 Not Found', 'not_found')
        record = records[rid]
        submission, decision, version = record['submission'], record['decision'], store.digest(record)

        def form(action, fields='', proof=''):
            ticket = hidden('version', version) + hidden('token', token(action, version, proof))
            return review_form(action, route, ticket + (hidden('proof', proof) if proof else ''), m, fields)

        parts = [inbox, f'<section><h2>{m["submission"]}</h2><p class="entry-text">{escape(submission["message"])}</p>']
        if submission['proposal']:
            parts.append(f'<h3>{m["suggestion"]}</h3><p class="entry-text">{escape(submission["proposal"])}</p>')
        if submission['attachment_redacted']:
            parts.append(f'<p>{m["redacted"]}</p>')
        parts.append(f'</section><section><h2>{m["decision"]}</h2>')
        parts.append(f'<p>{m[decision["classification"]]} · {m[decision["decision"]]} · {escape(decision["actor"])}</p>' if decision else f'<p>{m["pending"]}</p>')
        parts.extend([form('decide', choices('classification', store.CLASSES, m) + choices('decision', store.DECISIONS, m)),
                      f'</section><section><h2>{m["delivery"]}</h2>'])
        status = '200 OK'
        try:
            proof = store.proof(evidence, rid, record)
            if proof:
                linked = record['link'] == store.digest(proof)
                parts.append(f'<p>{m["linked" if linked else "available"]}: {escape(proof["reference"])} · {escape(proof["verifier"])}</p>')
                if not linked:
                    parts.append(form('link', proof=store.digest(proof)))
            else:
                parts.append(f'<p>{m["unverified"]}</p>')
        except SOURCE_ERRORS:
            status = '503 Service Unavailable'
            parts.append(f'<p>{m["evidence_unavailable"]}</p>')
        parts.append('</section>')
        if user in erasers and store.is_fixture(record):
            try:
                if store.erasure_allowed(policy, rid):
                    parts.append(f'<section><h2>{m["erase"]}</h2>{form("erase")}</section>')
            except SOURCE_ERRORS:
                status = '503 Service Unavailable'
                parts.append(f'<p>{m["policy_unavailable"]}</p>')
        return page('detail', ''.join(parts), status)
    return application


def feedback_gateway(app, user, password, *, catalog):
    protected = local_login(app, user, password, catalog=catalog)
    return lambda env, start: (app if env['PATH_INFO'] == '/public' else protected)(env, start)


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'FEEDBACK_LANG', gateway=feedback_gateway))
