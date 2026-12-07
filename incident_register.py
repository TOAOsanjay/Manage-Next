"""Private WSGI incident register; only explicit, authorized POSTs change state."""

import hmac
import json
import sys
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON, reply, serve_local
from incidents import FIELDS, KEY, LANGUAGES, LIMITS, SOURCE_ERRORS, TRANSITIONS, IncidentWorkflow, utc_now, valid_text

MESSAGES = {lang: {**common, **json.loads((Path(__file__).with_name('locales') /
            f'incidents.{lang}.json').read_text(encoding='utf-8'))} for lang, common in COMMON.items()}
DIGEST = '[a-f0-9]{64}'


def _url(lang, incident=''):
    return (f'/incidents/{incident}' if incident else '/') + ('?lang=nl' if lang == 'nl' else '')


def _form_data(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded' or not 0 < size <= 16384:
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=6)
    if len(raw) != size or any(len(values) != 1 for values in fields.values()):
        raise ValueError('Invalid form')
    return {key: values[0] for key, values in fields.items()}


def _token(secret, actor, key, action, revision, source=''):
    payload = json.dumps([actor, key, action, revision, source]).encode('ascii')
    return hmac.digest(secret, payload, 'sha256').hex()


def _control(field, action, m, *, value=''):
    ident = f'{action}-{field}'
    label = f'<label for="{ident}">{m["field_" + field]}</label>'
    if field in ('note', *LANGUAGES):
        language = f' lang="{field}"' if field in LANGUAGES else ''
        return (f'{label}<textarea id="{ident}" name="{field}" maxlength="{LIMITS[field]}"'
                f' rows="3" required{language}>{escape(value)}</textarea>')
    attrs = {'id': 'maxlength="64" pattern="[a-z0-9][a-z0-9\\-]{0,63}" autocapitalize="none" spellcheck="false"',
             'title': f'maxlength="{LIMITS["title"]}"',
             'password': 'type="password" autocomplete="current-password" maxlength="256"'}[field]
    return f'{label}<input id="{ident}" name="{field}" {attrs} required>'


def _form(url, m, action, revision, token, *, source='', draft=None):
    hidden = {'action': action, 'revision': revision, 'token': token}
    controls = []
    for field in FIELDS[action]:
        if field == 'source':
            hidden[field] = source
        else:
            controls.append(_control(field, action, m, value=draft.get(field, '') if draft else ''))
    inputs = ''.join(f'<input type="hidden" name="{key}" value="{value}">' for key, value in hidden.items())
    help_text = f'<p>{m[action + "_help"]}</p>' if action + '_help' in m else ''
    return (f'<form method="post" action="{url}"><fieldset><legend>{m[action]}</legend>{help_text}'
            f'{inputs}{"".join(controls)}<button type="submit">{m["submit_" + action]}</button></fieldset></form>')


def _detail(workflow, record, key, user, lang, form, clock):
    m = MESSAGES[lang]
    parts = [f'<p><strong>{m[record["state"]]}</strong> · {m["flagged" if record["flagged"] else "not_flagged"]}</p>',
             f'<p>{m["incident_id"]}: <code>{key}</code></p>']
    for action, (before, _) in TRANSITIONS.items():
        if record['state'] == before and workflow.allowed(user, action):
            parts.append(form(action))
    if workflow.allowed(user, 'note'):
        parts.append(form('note'))
        if not record['flagged']:
            parts.append(form('flag'))

    state, observed, parties = workflow.audience(key, clock())
    parts.append(f'<section><h2>{m["notices"]}</h2><p>{m[state]}</p>')
    if observed:
        parts.append(f'<p>{m["observed"]}: <time datetime="{observed}">{observed}</time></p>')
    if parties:
        parts.append(f'<p>{m["current_parties"]}:</p><ul>')
        for party in parties:
            language, _ = workflow.parties[party]
            parts.append(f'<li><code>{party}</code> · {MESSAGES[language]["language_name"]}</li>')
        parts.append('</ul>')
    draft, review, outcomes = record['draft'], record['review'], record['outcomes']
    if draft:
        parts.append(f'<h3>{m["reviewed_copy" if review else "draft_copy"]}</h3>')
        for language in LANGUAGES:
            parts.append(f'<h4 lang="{language}">{MESSAGES[language]["language_name"]}</h4>'
                         f'<p class="prose" lang="{language}">{escape(draft[language])}</p>')
        current = workflow.audience_revision(parties) if parties else None
        if review:
            accepted = sum(outcome == 'accepted' for outcome in outcomes.values())
            total = len(review['parties'])
            if outcomes:
                summary = 'delivery_complete' if accepted == total else 'delivery_partial' if accepted else 'delivery_none'
                parts.append(f'<p><strong>{m[summary].format(accepted=accepted, total=total)}</strong></p>')
            parts.append(f'<h3>{m["reviewed_parties"]}</h3><ul>')
            for party in review['parties']:
                parts.append(f'<li><code>{party}</code> · {m[outcomes.get(party, "pending")]}</li>')
            parts.append('</ul>')
            if current is not None and current != review['source']:
                parts.append(f'<p>{m["audience_changed"]}</p>')
            if current == review['source'] and accepted < total and workflow.allowed(user, 'send'):
                parts.append(form('send'))
        elif current and workflow.allowed(user, 'review'):
            parts.append(form('review', source=current))
    if record['flagged'] and not outcomes and workflow.allowed(user, 'draft'):
        parts.append(form('draft', draft=draft))
    parts.append(f'</section><section><h2>{m["history"]}</h2><ol>')
    for action, event in record['history']:
        data = event['data']
        label = m['event_' + (action if action != 'delivery' else event['outcome'])]
        if 'party' in data:
            label += f' · <code>{data["party"]}</code>'
        time = event['time']
        parts.append(f'<li><strong>{label}</strong> · {escape(event["actor"])} · <time datetime="{time}">{time}</time>')
        if 'note' in data:
            parts.append(f'<p class="prose">{escape(data["note"])}</p>')
        parts.append('</li>')
    parts.append('</ol></section>')
    return ''.join(parts)


def create_app(config_path, *, clock=utc_now):
    workflow = IncidentWorkflow(config_path)
    secret = token_bytes(32)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))
    name = escape(workflow.name)

    def application(env, start):
        query, path, method = env['QUERY_STRING'], env['PATH_INFO'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        other = 'en' if lang == 'nl' else 'nl'
        m = MESSAGES[lang]
        user = env.get('REMOTE_USER')
        detail = fullmatch(f'/incidents/({KEY})', path)
        key = detail[1] if detail else ''
        url = _url(lang, key)

        def render(status, content, *, title=m['register'], headers=()):
            back = f'<p><a href="{_url(lang)}">{m["back"]}</a></p>' if key and user in workflow.readers else ''
            body = template.substitute(lang=lang, title=escape(title), name=name, content=back + content,
                                       boundary=m['boundary'], other=other, other_href=_url(other, key),
                                       other_name=MESSAGES[other]['language_name'])
            result = reply(start, status, body, 'text/html',
                           [('Content-Security-Policy', "form-action 'self'"), *headers])
            return [] if method == 'HEAD' else result

        def error(status, code, headers=()):
            retry = (f'<p><a href="{url}">{m["reload"]}</a></p>' if user in workflow.readers
                     and status.startswith(('409', '503')) else '')
            return render(status, f'<p>{m[code]}</p>{retry}', headers=headers)

        if user not in workflow.readers:
            return error('403 Forbidden', 'forbidden')
        if path != '/' and not detail:
            return error('404 Not Found', 'not_found')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        if method not in ('GET', 'HEAD', 'POST'):
            return error('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, HEAD, POST')])

        if method == 'POST':
            try:
                fields = _form_data(env)
            except ValueError:
                return error('400 Bad Request', 'invalid_form')
            action = fields.pop('action', '')
            revision = fields.pop('revision', '')
            token = fields.pop('token', '')
            source = fields.get('source', '')
            if action not in FIELDS or (action == 'create') != (not key) or fields.keys() != set(FIELDS[action]):
                return error('400 Bad Request', 'invalid_form')
            if (not workflow.allowed(user, action) or not fullmatch('[0-9]{1,20}', revision)
                    or not fullmatch(DIGEST, token) or (action == 'review' and not fullmatch(DIGEST, source))
                    or not hmac.compare_digest(token, _token(secret, user, key, action, revision, source))):
                return error('403 Forbidden', 'forbidden')
            if any(not valid_text(value, LIMITS[field]) for field, value in fields.items() if field in LIMITS):
                return error('400 Bad Request', 'invalid_form')
            if action == 'create':
                key = fields['id']
                if not fullmatch(KEY, key):
                    return error('400 Bad Request', 'invalid_form')
            if action == 'send':
                verify = env.get('manage_next.reauthenticate')
                password = fields['password']
                if not callable(verify) or not 0 < len(password) <= 256 or not verify(password):
                    return error('403 Forbidden', 'auth_required')
            try:
                failure = workflow.mutate(user, key, action, revision, fields, clock)
            except SOURCE_ERRORS:
                return error('503 Service Unavailable', 'journal_unavailable')
            if failure:
                status = '503 Service Unavailable' if failure == 'source_unavailable' else '409 Conflict'
                return error(status, failure)
            return reply(start, '303 See Other', '', headers=[('Location', _url(lang, key))])

        try:
            _, records = workflow.load()
        except SOURCE_ERRORS:
            return error('503 Service Unavailable', 'journal_unavailable')
        if key and key not in records:
            return error('404 Not Found', 'not_found')

        def form(action, *, source='', draft=None):
            revision = records[key]['revision'] if key else '0'
            return _form(url, m, action, revision, _token(secret, user, key, action, revision, source),
                         source=source, draft=draft)

        if key:
            record = records[key]
            return render('200 OK', _detail(workflow, record, key, user, lang, form, clock), title=record['title'])
        parts = []
        if records:
            parts.append('<ul>')
            for ident, record in records.items():
                flag = f' · {m["flagged"]}' if record['flagged'] else ''
                parts.append(f'<li><a href="{_url(lang, ident)}">{escape(record["title"])}</a>'
                             f' · <code>{ident}</code> · {m[record["state"]]}{flag}</li>')
            parts.append('</ul>')
        else:
            parts.append(f'<p>{m["empty"]}</p>')
        if workflow.allowed(user, 'create'):
            parts.append(form('create'))
        return render('200 OK', ''.join(parts))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'INCIDENTS_LANG'))
