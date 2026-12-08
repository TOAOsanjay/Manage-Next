"""Private WSGI queue and case detail for synthetic support operations."""

import json
import sys
import time
from datetime import datetime, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from string import Template

from account_forms import account_csrf, read_form
from auditlog import MESSAGES as COMMON, reply, serve_local
from support_cases import (CASE_ID, DEADLINE_ACTIONS, DEADLINE_PROFILES, FIELDS, LIMITS, MESSAGE_ID,
                           SOURCE_ERRORS, SupportCases, matches, valid_text)

MESSAGES = {lang: {**common, **json.loads((Path(__file__).with_name('locales') /
            f'support-cases.{lang}.json').read_text(encoding='utf-8'))} for lang, common in COMMON.items()}
REQUIRED = {'action', 'revision', 'token'}
OPTIONAL = {'deadline_profile'} | {field for fields in FIELDS.values() for field in fields}


def _url(lang, key=''):
    return (f'/cases/{key}' if key else '/') + ('?lang=nl' if lang == 'nl' else '')


def _context(key, action, revision):
    return sha256(f'{key}:{action}:{revision}'.encode()).hexdigest()


def _form(url, m, action, revision, token, *, options=(), message=''):
    ident = f'{action}-{message}' if message else action
    hidden = {'action': action, 'revision': revision, 'token': token}
    if message:
        hidden['message'] = message
    controls = [f'<input type="hidden" name="{key}" value="{value}">' for key, value in hidden.items()]
    fields = (*FIELDS[action], 'deadline_profile') if action == 'create' else FIELDS[action]
    for key in fields:
        if key == 'message':
            continue
        label = f'<label for="{ident}-{key}">{m[key]}</label>'
        attr = f'id="{ident}-{key}" name="{key}" required'
        if key in ('assignee', 'state', 'related'):
            choices = ''.join(f'<option value="{escape(value)}">{escape(text)}</option>' for value, text in options)
            item = f'<select {attr}><option value="">{m["choose"]}</option>{choices}</select>'
        elif key == 'deadline_profile':
            choices = ''.join(f'<option value="{profile}">{m[profile]}</option>' for profile in DEADLINE_PROFILES)
            item = (f'<select id="{ident}-{key}" name="{key}">'
                    f'<option value="">{m["deadline_missing"]}</option>{choices}</select>')
        elif key == 'password':
            item = f'<input {attr} type="password" maxlength="256" autocomplete="current-password">'
        elif key == 'subject':
            item = f'<input {attr} maxlength="{LIMITS[key]}">'
        else:
            item = f'<textarea {attr} rows="3" maxlength="{LIMITS[key]}"></textarea>'
        controls.extend((label, item))
    heading = m['form_' + action].format(message=message)
    return (f'<form method="post" action="{url}" aria-labelledby="form-{ident}"><fieldset>'
            f'<legend id="form-{ident}">{heading}</legend>{"".join(controls)}'
            f'<button type="submit">{m["submit_" + action]}</button></fieldset></form>')


def _queue(cases, lang, m):
    if not cases:
        return f'<p>{m["empty"]}</p>'
    rows = ''.join(f'<tr><th scope="row"><a href="{_url(lang, key)}">{key}</a></th>'
                   f'<td>{m[case.state]}</td></tr>' for key, case in reversed(cases.items()))
    return (f'<table><caption>{m["queue_caption"]}</caption><thead><tr><th scope="col">{m["case_id"]}</th>'
            f'<th scope="col">{m["state"]}</th></tr></thead><tbody>{rows}</tbody></table>')


def _deadlines(case, workflow, m, user, form, clock):
    head = f'<section><h2>{m["deadlines"]}</h2>'
    deadline = case.deadline
    if deadline is None:
        return head + f'<p>{m["deadline_missing"]}</p></section>'
    now = datetime.fromtimestamp(int(clock()), timezone.utc)

    def timestamp(value):
        return f'<time datetime="{value.isoformat()}">{value:%Y-%m-%d %H:%M:%S} UTC</time>'

    if case.state == 'resolved':
        state = 'clock_closed'
    elif deadline.paused_at is not None:
        state = 'clock_paused'
    else:
        state = 'clock_overdue' if now >= deadline.operational_due else 'clock_running'
    parts = [head, f'<p>{m["deadline_boundary"]}</p><dl>',
             f'<dt>{m["operational_clock"]}</dt><dd>{m[state]}</dd>']
    if deadline.paused_at is not None:
        seconds = int((deadline.operational_due - deadline.paused_at).total_seconds())
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        parts.append(f'<dt>{m["time_left"]}</dt><dd>{hours:02d}:{minutes:02d}:{seconds:02d}</dd>')
    else:
        parts.append(f'<dt>{m["operational_due"]}</dt><dd>{timestamp(deadline.operational_due)}</dd>')
    legal_status = f' · {m["legal_due_passed"]}' if now >= deadline.legal_due else ''
    parts.extend((f'<dt>{m["legal_due"]}</dt><dd>{timestamp(deadline.legal_due)}{legal_status}</dd>',
                  f'<dt>{m["acknowledgment"]}</dt><dd>{m["acknowledged" if deadline.acknowledged else "unacknowledged"]}</dd>',
                  '</dl>'))
    if not deadline.pausable:
        parts.append(f'<p>{m["deadline_fixed"]}</p>')
    if case.state == 'waiting-for-customer':
        parts.append(f'<p>{m["wait_boundary"]}</p>')
    if workflow.allowed(user, DEADLINE_ACTIONS[0]):
        for action in DEADLINE_ACTIONS:
            if not deadline.refusal(action, now, case.state):
                parts.append(form(action))
    parts.append('</section>')
    return ''.join(parts)


def _details(workflow, cases, key, lang, m, user, form, clock):
    case = cases[key]
    assignment = escape(case.assignee) if case.assignee else m['unassigned']
    parts = [f'<dl><dt>{m["case_id"]}</dt><dd>{key}</dd><dt>{m["state"]}</dt><dd>{m[case.state]}</dd>'
             f'<dt>{m["assignee"]}</dt><dd>{assignment}</dd></dl>',
             f'<h2>{m["description_heading"]}</h2><p class="prose">{escape(case.description)}</p>']
    if workflow.allowed(user, 'assign'):
        assignees = [(ident, ident) for ident in workflow.assignees if ident != case.assignee]
        if assignees:
            parts.append(form('assign', options=assignees))
        parts.append(form('status', options=[(state, m[state]) for state in case.status_options()]))
        if case.state == 'in-progress' and 'resolved' not in case.status_options():
            parts.append(f'<p>{m["deadline_resume_first"]}</p>')
        if case.capability_hash:
            parts.append(form('revoke'))
    parts.append(_deadlines(case, workflow, m, user, form, clock))

    parts.append(f'<section><h2>{m["related_heading"]}</h2>')
    if case.related:
        links = ''.join(f'<li><a href="{_url(lang, ident)}">{escape(cases[ident].subject)} · {ident}</a></li>'
                        for ident in sorted(case.related))
        parts.append(f'<ul>{links}</ul>')
    else:
        parts.append(f'<p>{m["no_links"]}</p>')
    if workflow.allowed(user, 'link'):
        options = [(ident, f'{other.subject} · {ident}') for ident, other in cases.items()
                   if ident != key and ident not in case.related]
        if options:
            parts.append(form('link', options=options))
    parts.append('</section>')

    parts.append(f'<section><h2>{m["messages_heading"]}</h2>')
    for ident, message in case.messages.items():
        destination = message['destination']
        audience = m['requester_reply'] if message['requester'] else m['receiver_only']
        parts.append(f'<h3>{m["message_number"].format(message=ident)}</h3>'
                     f'<p>{audience} · {m[message["state"]]} · <code>{destination}</code></p>'
                     f'<p class="prose">{escape(message["text"])}</p>')
        if message['state'] != 'accepted' and workflow.allowed(user, 'send'):
            if (destination == workflow.destination and (not message['requester']
                    or (case.state != 'resolved' and case.accessible(time.time())))):
                parts.append(form('send', message=ident))
            else:
                parts.append(f'<p>{m["invalid_message"]}</p>')
    if not case.messages:
        parts.append(f'<p>{m["no_messages"]}</p>')
    if workflow.allowed(user, 'compose'):
        parts.append(f'<p>{m["delivery_boundary"]} <code>{workflow.destination}</code>.</p>')
        parts.append(form('compose'))
        if case.state != 'resolved' and case.accessible(time.time()):
            parts.append(form('reply'))
    parts.append('</section>')

    parts.append(f'<section><h2>{m["history"]}</h2>')
    if workflow.allowed(user, 'note'):
        parts.append(form('note'))
    parts.append('<ol>')
    for action, event in reversed(case.history):
        data = event['data']
        extra = ''
        if action in ('assign', 'link', 'note'):
            extra = escape(next(iter(data.values())))
        elif action in DEADLINE_ACTIONS:
            extra = escape(data['reason'])
        elif action == 'post':
            extra = escape(data['text'])
        elif action == 'status':
            extra = m[data['state']]
        elif action in ('attempt', 'delivery'):
            extra = m['message_number'].format(message=data['message'])
            if action == 'delivery':
                extra += ' · ' + m['accepted' if event['outcome'] == 'success' else 'unconfirmed']
        if extra:
            extra = f'<p class="prose">{extra}</p>'
        parts.append(f'<li><time datetime="{event["time"]}">{event["time"]}</time> · {escape(event["actor"])}'
                     f' · {m["audit_" + action]}{extra}</li>')
    parts.append('</ol></section>')
    return ''.join(parts)


def create_app(config_path, *, clock=time.time):
    workflow = SupportCases(config_path)
    token_for, valid_token = account_csrf()
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))
    name = escape(workflow.name)

    def application(env, start):
        query, path, method = env['QUERY_STRING'], env['PATH_INFO'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        other = 'en' if lang == 'nl' else 'nl'
        m = MESSAGES[lang]
        user = env.get('REMOTE_USER')
        detail = fullmatch(f'/cases/({CASE_ID})', path)
        key = detail[1] if detail else ''
        url = _url(lang, key)

        def render(status, content, *, title=m['queue'], headers=()):
            back = f'<p><a href="{_url(lang)}">{m["back"]}</a></p>' if key and user in workflow.readers else ''
            body = template.substitute(lang=lang, title=escape(title), name=name, content=back + content,
                                       boundary=m['boundary'], other=other, other_href=_url(other, key),
                                       other_name=MESSAGES[other]['language_name'])
            response = reply(start, status, body, 'text/html', [('Content-Security-Policy', "form-action 'self'"), *headers])
            return [] if method == 'HEAD' else response

        def error(status, code, headers=()):
            retry = (f'<p><a href="{url}">{m["reload"]}</a></p>'
                     if user in workflow.readers and method == 'POST' and status.startswith(('400', '409', '503')) else '')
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
                data = read_form(env, REQUIRED, OPTIONAL, max_bytes=16384)
            except ValueError:
                return error('400 Bad Request', 'invalid_form')
            action, revision, token = (data.pop(field) for field in ('action', 'revision', 'token'))
            profile = data.pop('deadline_profile', '') if action == 'create' else ''
            if action not in FIELDS or (action == 'create') != (not key) or data.keys() != set(FIELDS[action]):
                return error('400 Bad Request', 'invalid_form')
            if (not workflow.allowed(user, action) or not fullmatch('[0-9]{1,20}', revision)
                    or not valid_token(user, _context(key, action, revision), token)):
                return error('403 Forbidden', 'forbidden')
            if profile and profile not in DEADLINE_PROFILES:
                return error('400 Bad Request', 'invalid_form')
            if action in DEADLINE_ACTIONS and not valid_text(data['reason'], LIMITS['reason']):
                return error('400 Bad Request', 'deadline_reason')
            if (any(not valid_text(value, LIMITS[field]) for field, value in data.items()
                    if field in LIMITS and field != 'reason')
                    or (action == 'create' and not data['subject'].isprintable())
                    or (action == 'link' and not matches(CASE_ID, data['related']))
                    or (action == 'send' and not matches(MESSAGE_ID, data['message']))):
                return error('400 Bad Request', 'invalid_form')
            if action == 'send' or action in DEADLINE_ACTIONS:
                password = data.pop('password')
                verify = env.get('manage_next.reauthenticate')
                if not 0 < len(password) <= 256 or not callable(verify) or not verify(password):
                    return error('403 Forbidden', 'auth_required' if action == 'send' else 'deadline_auth')
            if action in DEADLINE_ACTIONS:
                data['reason'] = data['reason'].strip()
            if profile:
                data['deadline_profile'] = profile
            try:
                failure, result = workflow.mutate(user, key, action, revision, data, clock=clock)
            except SOURCE_ERRORS:
                return error('503 Service Unavailable', 'unavailable')
            if failure == 'forbidden':
                return error('403 Forbidden', failure)
            if failure:
                return error('409 Conflict', failure)
            return reply(start, '303 See Other', '', headers=[('Location', _url(lang, result))])

        try:
            events, cases = workflow.load()
        except SOURCE_ERRORS:
            return error('503 Service Unavailable', 'unavailable')
        if key and key not in cases:
            return error('404 Not Found', 'not_found')
        revision = cases[key].revision if key else str(len(events))

        def form(action, **options):
            token = token_for(user, _context(key, action, revision))
            return _form(url, m, action, revision, token, **options)

        if key:
            body = _details(workflow, cases, key, lang, m, user, form, clock)
            return render('200 OK', body, title=cases[key].subject)
        body = _queue(cases, lang, m)
        observation = m['not_measured']
        for event in reversed(events):
            operation, ident = event['action'].split(':')
            if operation not in ('support.delivery', 'support.attempt'):
                continue
            message = cases[ident].messages[event['data']['message']]
            if message['destination'] == workflow.destination:
                accepted = operation == 'support.delivery' and event['outcome'] == 'success'
                observation = f'{event["time"]} · {m["accepted" if accepted else "unconfirmed"]}'
                break
        body += (f'<p>{m["configured"]}: <code>{workflow.destination}</code>. '
                 f'{m["last_observation"]}: {observation}.</p>')
        if workflow.allowed(user, 'create'):
            body += form('create')
        return render('200 OK', body)

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'SUPPORT_CASES_LANG'))
