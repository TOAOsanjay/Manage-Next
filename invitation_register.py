"""Local invitation register and audited operator control."""

import hmac
import sys
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_bytes
from string import Template
from urllib.parse import parse_qs

from auditlog import reply, serve_local
from invitations import InvitationWorkflow, MESSAGES, SOURCE_ERRORS


def _decision(env):
    size = int(env.get('CONTENT_LENGTH') or 0)
    if (env.get('CONTENT_TYPE', '').split(';')[0] != 'application/x-www-form-urlencoded'
            or not 0 < size <= 8192):
        raise ValueError('Invalid form')
    raw = env['wsgi.input'].read(size)
    fields = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=5)
    if (len(raw) != size or fields.keys() != {'action', 'revision', 'token', 'confirm', 'password'}
            or any(len(values) != 1 for values in fields.values())):
        raise ValueError('Invalid form')
    return {key: values[0] for key, values in fields.items()}


def create_app(config_path):
    workflow = InvitationWorkflow(config_path)
    name = escape(workflow.name)
    secret = token_bytes(32)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def application(env, start):
        query = env['QUERY_STRING']
        lang = 'nl' if query == 'lang=nl' else 'en'
        other = 'en' if lang == 'nl' else 'nl'
        url = '/?lang=nl' if lang == 'nl' else '/'
        m = MESSAGES[lang]
        user = env.get('REMOTE_USER')
        operator = user in workflow.operators
        method = env['REQUEST_METHOD']

        def render(status, content, headers=()):
            return reply(start, status, template.substitute(lang=lang, title=m['register'], name=name,
                         content=content, other=other, other_name=MESSAGES[other]['language_name']), 'text/html',
                         [('Content-Security-Policy', "form-action 'self'"), *headers])

        def error(status, key, headers=()):
            link = f'<p><a href="{url}">{m["back"]}</a></p>' if user in workflow.readers else ''
            return render(status, f'<p>{m[key]}</p>{link}', headers)

        if env['PATH_INFO'] != '/':
            return error('404 Not Found', 'not_found')
        if user not in workflow.readers or (method == 'POST' and not operator):
            return error('403 Forbidden', 'forbidden')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        if method not in ('GET', 'POST'):
            return error('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST' if operator else 'GET')])

        def token(action, revision):
            return hmac.digest(secret, f'{action}:{revision}:{user}'.encode('utf-8'), 'sha256').hex()

        if method == 'POST':
            try:
                form = _decision(env)
            except ValueError:
                return error('400 Bad Request', 'invalid_form')
            action, revision = form['action'], form['revision']
            if (action not in ('pause', 'resume') or not fullmatch(r'[0-9]{1,20}', revision)
                    or not fullmatch(r'[0-9a-f]{64}', form['token'])
                    or not hmac.compare_digest(token(action, revision), form['token'])):
                return error('403 Forbidden', 'invalid_form')
            if form['confirm'] != 'yes':
                return error('400 Bad Request', 'invalid_form')
            verify = env.get('manage_next.reauthenticate')
            if not callable(verify) or not form['password'] or not verify(form['password']):
                return error('403 Forbidden', 'auth_required')
            try:
                with workflow.locked():
                    events, paused, seen, _, _ = workflow.state()
                    if revision != str(seen) or action != ('resume' if paused else 'pause'):
                        return error('409 Conflict', 'changed')
                    workflow.record(events, user, f'reminders.{action}', 'success')
            except SOURCE_ERRORS:
                return error('503 Service Unavailable', 'journal_unavailable')
            return reply(start, '303 See Other', '', headers=[('Location', url)])

        parts = ['<section aria-labelledby="reminders"><h2 id="reminders">' + m['reminders'] + '</h2>']
        status = '200 OK'
        accepted = None
        try:
            _, paused, revision, accepted, delivery = workflow.state()
        except SOURCE_ERRORS:
            status = '503 Service Unavailable'
            parts.append(f'<p>{m["journal_unavailable"]}</p>')
        else:
            if workflow.endpoint is None:
                delivery = 'delivery_unconfigured'
            parts.append(f'<p><strong>{m["paused" if paused else "active"]}</strong></p><p>{m[delivery]}</p>')
            if operator:
                action = 'resume' if paused else 'pause'
                parts.append(f'<form method="post" action="{url}"><fieldset><legend>{m[action]}</legend>'
                             f'<input type="hidden" name="action" value="{action}">'
                             f'<input type="hidden" name="revision" value="{revision}">'
                             f'<input type="hidden" name="token" value="{token(action, revision)}">'
                             f'<p>{m[action + "_effect"]}</p>'
                             f'<label><input type="checkbox" name="confirm" value="yes" required> {m["confirm"]}</label>'
                             f'<label for="password">{m["password"]}</label>'
                             '<input type="password" id="password" name="password" autocomplete="current-password" required> '
                             f'<button type="submit">{m[action]}</button></fieldset></form>')
        parts.append(f'</section><section aria-labelledby="entries"><h2 id="entries">{m["entries"]}</h2>')
        try:
            rows = workflow.register()
        except SOURCE_ERRORS:
            status = '503 Service Unavailable'
            parts.append(f'<p>{m["source_unavailable"]}</p>')
        else:
            if rows is None:
                parts.append(f'<p>{m["source_unmeasured"]}</p>')
            elif not rows:
                parts.append(f'<p>{m["empty"]}</p>')
            else:
                parts.append('<div class="scroll" tabindex="0" role="region" aria-labelledby="entries"><table><thead><tr>')
                parts.extend(f'<th scope="col">{m[key]}</th>' for key in ('invitation', 'status', 'next_due'))
                parts.append('</tr></thead><tbody>')
                for _, labels, state, schedule in rows:
                    if accepted is None:
                        due = m['unknown']
                    elif not schedule:
                        due = m['not_eligible']
                    else:
                        pending = min((due for key, due in schedule.items() if key not in accepted), default=None)
                        due = (f'<time datetime="{pending}">{pending}</time>' if pending else m['all_accepted'])
                    parts.append(f'<tr><th scope="row">{escape(labels[lang])}</th>'
                                 f'<td>{escape(workflow.statuses[state][lang])}</td><td>{due}</td></tr>')
                parts.append('</tbody></table></div>')
        parts.append('</section>')
        return render(status, ''.join(parts))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'INVITATIONS_LANG'))
