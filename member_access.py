"""Solution-scoped member invitations, access restriction and session revocation.

Authentication stays with the local gateway: this block trusts REMOTE_USER and the
gateway's reauthentication hook, and stores no credentials, cookies or password material.
"""

import json
import sys
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_hex
from string import Template
from time import time
from urllib.parse import parse_qs, urlencode

from account_forms import account_csrf, read_form
from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, reply, serve_local, unique_keys
from reporting import solution_path
from snapshot import locked_directory, write_snapshot


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name('locales') / f'member-access.{lang}.json').read_text(encoding='utf-8'))}
    for lang, common in COMMON_MESSAGES.items()
}
KEY = r'[a-z0-9][a-z0-9-]{0,63}'
DIGEST = r'[0-9a-f]{64}'
STATUSES = ('active', 'blocked')
GRANTS = ('invite', 'restrict', 'revoke')
INVITATION_STATES = ('pending', 'accepted', 'revoked')
DONE = ('redeemed', 'restricted', 'revoked', 'ended')
FORM_FIELDS = {'confirm', 'password', 'identity', 'role', 'status', 'target', 'account'}
STORAGE_ERRORS = (OSError, ValueError, RuntimeError)


def _key(value):
    return isinstance(value, str) and fullmatch(KEY, value) is not None


def _instant(value):
    if not isinstance(value, str) or not value.endswith('Z'):
        raise ValueError('Expected a UTC timestamp')
    parsed = datetime.fromisoformat(value[:-1] + '+00:00')
    if parsed.isoformat(timespec='seconds') != value[:-1] + '+00:00':
        raise ValueError('Expected YYYY-MM-DDTHH:MM:SSZ')
    return parsed


def _stamp(moment):
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def _read(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('Expected a regular solution snapshot')
    with path.open(encoding='utf-8') as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _event(actor, action, target, now, outcome='success', **data):
    return {'time': _stamp(now), 'actor': actor, 'action': f'member_access.{action}',
            'outcome': outcome, 'target': target, 'data': data}


def _revision(members, invitations, sessions):
    return sha256(json.dumps([members, invitations, sessions], sort_keys=True).encode('utf-8')).hexdigest()


def _live_session(row, now):
    return not row['revoked'] and _instant(row['expires']) > now


def _pending(row, now):
    return row['state'] == 'pending' and _instant(row['expires']) > now


def _identifier(existing):
    while True:
        value = token_hex(8)
        if value not in existing:
            return value


class AccessSolution:
    """One solution's grants, roles and separate access snapshots."""

    def __init__(self, config_path):
        self.config = Path(config_path).resolve(strict=True)
        (self.name, self.members_path, self.readers, invitations, sessions, journal,
         operators, roles, owner_role, invitation_hours, session_hours) = load_solution(
            self.config, 'members', 'invitations', 'sessions', 'journal', 'operators',
            'roles', 'owner_role', 'invitation_hours', 'session_hours')
        if (not isinstance(roles, list) or not 2 <= len(roles) <= 8 or not all(map(_key, roles))
                or len(set(roles)) != len(roles) or owner_role not in roles):
            raise ValueError('Invalid solution roles')
        self.roles, self.owner_role = tuple(roles), owner_role
        if (not isinstance(operators, dict) or not operators
                or not all(user in self.readers and isinstance(grants, list) and grants
                           and all(grant in GRANTS for grant in grants)
                           for user, grants in operators.items())):
            raise ValueError('Invalid solution operators')
        self.operators = {user: frozenset(grants) for user, grants in operators.items()}
        for hours in (invitation_hours, session_hours):
            if type(hours) is not int or not 1 <= hours <= 720:
                raise ValueError('Invalid expiry hours')
        self.invitation_hours, self.session_hours = invitation_hours, session_hours
        self.invitations_path = self._path(invitations)
        self.sessions_path = self._path(sessions)
        self.journal_path = self._path(journal)
        if len({self.members_path, self.invitations_path, self.sessions_path, self.journal_path}) != 4:
            raise ValueError('Access snapshots must be separate files')

    def _path(self, value):
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError('Expected a relative snapshot path')
        relative = Path(value)
        if relative.is_absolute() or '..' in relative.parts:
            raise ValueError('Snapshot path must stay in the solution directory')
        return solution_path(self.config.parent / relative, self.config)

    def grants(self, user):
        return self.operators.get(user, frozenset())

    def load(self):
        members, invitations, sessions, journal = (
            _read(path) for path in (self.members_path, self.invitations_path, self.sessions_path, self.journal_path))
        if not isinstance(members, dict) or not all(
                _key(user) and user in self.readers and isinstance(row, dict)
                and row.keys() == {'role', 'status'} and row['role'] in self.roles
                and row['status'] in STATUSES for user, row in members.items()):
            raise ValueError('Invalid member snapshot')
        if not isinstance(invitations, dict) or not all(
                _key(key) and isinstance(row, dict)
                and row.keys() == {'identity', 'role', 'digest', 'expires', 'state'}
                and _key(row['identity']) and row['identity'] in self.readers
                and row['role'] in self.roles and fullmatch(DIGEST, row['digest'] or '') is not None
                and row['state'] in INVITATION_STATES and _instant(row['expires'])
                for key, row in invitations.items()):
            raise ValueError('Invalid invitation snapshot')
        if not isinstance(sessions, dict) or not all(
                _key(key) and isinstance(row, dict)
                and row.keys() == {'identity', 'created', 'expires', 'revoked'}
                and _key(row['identity']) and row['identity'] in self.readers
                and type(row['revoked']) is bool and _instant(row['created']) and _instant(row['expires'])
                for key, row in sessions.items()):
            raise ValueError('Invalid session snapshot')
        if not isinstance(journal, list) or not all(
                isinstance(row, dict)
                and row.keys() == {'time', 'actor', 'action', 'outcome', 'target', 'data'}
                and isinstance(row['actor'], str) and row['actor'].strip() and row['actor'].isprintable()
                and isinstance(row['action'], str) and row['action'].startswith('member_access.')
                and row['outcome'] in ('success', 'failed') and (row['target'] == '' or _key(row['target']))
                and isinstance(row['data'], dict) and all(isinstance(value, str) for value in row['data'].values())
                and _instant(row['time']) for row in journal):
            raise ValueError('Invalid access journal')
        return members, invitations, sessions, journal


def create_app(config_path, *, clock=time):
    """Use the solution grant and the authenticated gateway's REMOTE_USER."""
    solution = AccessSolution(config_path)
    token, valid_token = account_csrf()
    name = escape(solution.name)
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))

    def application(env, start):
        now = datetime.fromtimestamp(clock(), timezone.utc)
        user = env.get('REMOTE_USER')
        method = env['REQUEST_METHOD']
        route = env['PATH_INFO']
        try:
            params = parse_qs(env['QUERY_STRING'], keep_blank_values=True, strict_parsing=True, max_num_fields=3)
            language = params.pop('lang', ['en'])
            session_id = params.pop('session', [''])
            done = params.pop('done', [''])
            valid_query = (language in (['en'], ['nl']) and len(session_id) == 1 and len(done) == 1
                           and (session_id[0] == '' or _key(session_id[0]))
                           and (done[0] == '' or done[0] in DONE) and not params)
        except ValueError:
            language, session_id, done, valid_query = ['en'], [''], [''], False
        lang = 'nl' if language == ['nl'] else 'en'
        other = 'en' if lang == 'nl' else 'nl'
        m = MESSAGES[lang]
        sid = session_id[0]
        identifiers = iter(range(1, 100000))

        def fail(status, key, headers=()):
            return reply(start, status, m[key], headers=headers)

        if route not in ('/', '/redeem'):
            return fail('404 Not Found', 'not_found')
        if user not in solution.readers:
            return fail('403 Forbidden', 'forbidden')
        if method not in ('GET', 'POST'):
            return fail('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST')])
        if not valid_query:
            return fail('400 Bad Request', 'invalid_request')

        def link(language, session='', done=''):
            params = {} if language == 'en' else {'lang': language}
            if session:
                params['session'] = session
            if done:
                params['done'] = done
            query = urlencode(params)
            return route + ('?' + query if query else '')

        try:
            members, invitations, sessions, journal = solution.load()
        except STORAGE_ERRORS:
            return fail('503 Service Unavailable', 'unavailable')
        revision = _revision(members, invitations, sessions)
        grants = solution.grants(user)
        member = members.get(user)
        acting = sessions.get(sid)
        signed_in = (acting is not None and acting['identity'] == user and _live_session(acting, now)
                     and member is not None and member['status'] == 'active')
        current = link(lang, sid if signed_in else '')

        def form(action, fields=(), *, confirm=True, password=True):
            hidden = (f'<input type="hidden" name="action" value="{action}">'
                      f'<input type="hidden" name="revision" value="{revision}">'
                      f'<input type="hidden" name="csrf" value="{token(user, revision)}">')
            box = (f'<p><label><input type="checkbox" name="confirm" value="yes" required>'
                   f' {m["confirm"]}</label></p>' if confirm else '')
            secret = ''
            if password:
                ident = f'password-{next(identifiers)}'
                secret = (f'<p><label for="{ident}">{m["password"]}</label>'
                          f'<input id="{ident}" type="password" name="password"'
                          f' autocomplete="current-password" required></p>')
            return (f'<form method="post" action="{current}">{hidden}{"".join(fields)}{box}{secret}'
                    f'<button type="submit">{m[action]}</button></form>')

        def select(label, field, choices, selected):
            ident = f'{field}-{next(identifiers)}'
            options = ''.join(f'<option value="{escape(value)}"{" selected" if value == selected else ""}>'
                              f'{escape(text)}</option>' for value, text in choices)
            return (f'<p><label for="{ident}">{label}</label>'
                    f'<select id="{ident}" name="{field}" required>{options}</select></p>')

        def table(label, headings, rows):
            head = ''.join(f'<th scope="col">{escape(text)}</th>' for text in headings)
            body = ''.join('<tr>' + ''.join(f'<td>{cell}</td>' for cell in row) + '</tr>' for row in rows)
            return (f'<div class="scroll" tabindex="0" role="region" aria-label="{escape(label)}">'
                    f'<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')

        def page(content, status='200 OK', heading=None):
            return reply(start, status, template.substitute(
                lang=lang, title=m['heading'] if heading is None else heading, name=name, content=content,
                other=other, other_url=link(other, sid if signed_in else ''),
                other_label=MESSAGES[other]['language_name']), 'text/html',
                headers=[('Content-Security-Policy', "form-action 'self'")])

        def redirect(location):
            return reply(start, '303 See Other', '', headers=[('Location', location)])

        if route == '/redeem':
            if method == 'POST':
                try:
                    fields = read_form(env, {'action', 'token', 'confirm', 'csrf', 'revision'})
                except ValueError:
                    return fail('400 Bad Request', 'invalid_request')
                if not valid_token(user, fields['revision'], fields['csrf']):
                    return fail('403 Forbidden', 'invalid_csrf')
                if (fields['action'] != 'redeem' or fields['confirm'] != 'yes'
                        or fullmatch(DIGEST, fields['token']) is None):
                    return fail('400 Bad Request', 'invalid_request')
                digest = sha256(fields['token'].encode('ascii')).hexdigest()
                try:
                    with locked_directory(solution.config.parent):
                        members, invitations, sessions, journal = solution.load()
                        if fields['revision'] != _revision(members, invitations, sessions):
                            return fail('409 Conflict', 'changed')
                        match = next((key for key, row in invitations.items()
                                      if row['digest'] == digest and _pending(row, now)), None)
                        if match is None or invitations[match]['identity'] != user:
                            journal.append(_event(user, 'redeem', match or '', now, outcome='failed'))
                            write_snapshot(solution.journal_path, journal)
                            return fail('403 Forbidden', 'invalid_invitation')
                        if user in members:
                            return fail('409 Conflict', 'already_member')
                        invitation = invitations[match]
                        members[user] = {'role': invitation['role'], 'status': 'active'}
                        invitation['state'] = 'accepted'
                        journal.append(_event(user, 'redeem', match, now, role=invitation['role']))
                        write_snapshot(solution.members_path, members)
                        write_snapshot(solution.invitations_path, invitations)
                        write_snapshot(solution.journal_path, journal)
                except STORAGE_ERRORS:
                    return fail('503 Service Unavailable', 'save_unavailable')
                query = {'done': 'redeemed'} if lang == 'en' else {'lang': lang, 'done': 'redeemed'}
                return redirect('/?' + urlencode(query))
            if user in members:
                return page(f'<p>{m["already_member"]}</p><p><a href="{link(lang)}">{m["back"]}</a></p>')
            fields = (f'<p><label for="token">{m["token"]}</label>'
                      f'<input id="token" type="text" name="token" required maxlength="64"'
                      f' autocomplete="off" spellcheck="false"></p>')
            return page(f'<p>{m["redeem_help"]}</p>' + form('redeem', (fields,), password=False),
                        heading=m['redeem_heading'])

        if method == 'POST':
            try:
                fields = read_form(env, {'action', 'csrf', 'revision'}, FORM_FIELDS)
            except ValueError:
                return fail('400 Bad Request', 'invalid_request')
            action = fields['action']
            expected = {
                'start': {'action', 'csrf', 'revision'},
                'invite': {'action', 'csrf', 'revision', 'confirm', 'password', 'identity', 'role'},
                'revoke-invitation': {'action', 'csrf', 'revision', 'confirm', 'password', 'target'},
                'restrict': {'action', 'csrf', 'revision', 'confirm', 'password', 'identity', 'role', 'status'},
                'end': {'action', 'csrf', 'revision', 'confirm', 'password', 'target'},
                'end-account': {'action', 'csrf', 'revision', 'confirm', 'password', 'account'},
                'sign-out': {'action', 'csrf', 'revision', 'confirm'},
            }
            if action not in expected or fields.keys() != expected[action]:
                return fail('400 Bad Request', 'invalid_request')
            if not valid_token(user, fields['revision'], fields['csrf']):
                return fail('403 Forbidden', 'invalid_csrf')
            if action != 'start' and fields['confirm'] != 'yes':
                return fail('400 Bad Request', 'invalid_request')
            if action not in ('start', 'sign-out'):
                verify = env.get('manage_next.reauthenticate')
                if not fields['password'] or not callable(verify) or not verify(fields['password']):
                    return fail('403 Forbidden', 'auth_required')
            if action != 'start' and not signed_in:
                return fail('403 Forbidden', 'session_required')
            if action in ('invite', 'revoke-invitation') and 'invite' not in grants:
                return fail('403 Forbidden', 'forbidden')
            if action == 'restrict' and 'restrict' not in grants:
                return fail('403 Forbidden', 'forbidden')
            try:
                with locked_directory(solution.config.parent):
                    members, invitations, sessions, journal = solution.load()
                    if fields['revision'] != _revision(members, invitations, sessions):
                        return fail('409 Conflict', 'changed')
                    member = members.get(user)
                    if action == 'start':
                        if member is None or member['status'] != 'active':
                            return fail('403 Forbidden', 'not_member')
                        new = _identifier(sessions)
                        sessions[new] = {'identity': user, 'created': _stamp(now),
                                         'expires': _stamp(now + timedelta(hours=solution.session_hours)),
                                         'revoked': False}
                        journal.append(_event(user, 'start', new, now))
                        write_snapshot(solution.sessions_path, sessions)
                        write_snapshot(solution.journal_path, journal)
                        return redirect(link(lang, new))
                    if action == 'invite':
                        identity, role = fields['identity'], fields['role']
                        if not _key(identity) or identity not in solution.readers or role not in solution.roles:
                            return fail('400 Bad Request', 'invalid_request')
                        if identity in members:
                            return fail('409 Conflict', 'already_member')
                        if any(row['identity'] == identity and _pending(row, now) for row in invitations.values()):
                            return fail('409 Conflict', 'already_invited')
                        new = _identifier(invitations)
                        secret = token_hex(32)
                        invitations[new] = {
                            'identity': identity, 'role': role,
                            'digest': sha256(secret.encode('ascii')).hexdigest(),
                            'expires': _stamp(now + timedelta(hours=solution.invitation_hours)),
                            'state': 'pending'}
                        journal.append(_event(user, 'invite', new, now, role=role))
                        write_snapshot(solution.invitations_path, invitations)
                        write_snapshot(solution.journal_path, journal)
                        return page(f'<p>{m["invited"]}</p><p><code>{secret}</code></p>'
                                    f'<p>{m["token_once"]}</p><p><a href="{current}">{m["back"]}</a></p>')
                    if action == 'revoke-invitation':
                        target = fields['target']
                        row = invitations.get(target)
                        if row is None or not _pending(row, now):
                            return fail('404 Not Found', 'invitation_missing')
                        row['state'] = 'revoked'
                        journal.append(_event(user, 'revoke-invitation', target, now))
                        write_snapshot(solution.invitations_path, invitations)
                        write_snapshot(solution.journal_path, journal)
                        return redirect(link(lang, sid, 'revoked'))
                    if action == 'restrict':
                        identity, role, status = fields['identity'], fields['role'], fields['status']
                        if identity not in members or role not in solution.roles or status not in STATUSES:
                            return fail('400 Bad Request', 'invalid_request')
                        if identity == user:
                            return fail('403 Forbidden', 'self_restriction')
                        row = members[identity]
                        if row == {'role': role, 'status': status}:
                            return fail('409 Conflict', 'unchanged')
                        if (row['role'] == solution.owner_role and row['status'] == 'active'
                                and not any(other != identity and entry['role'] == solution.owner_role
                                            and entry['status'] == 'active' for other, entry in members.items())):
                            return fail('409 Conflict', 'last_owner')
                        members[identity] = {'role': role, 'status': status}
                        journal.append(_event(user, 'restrict', identity, now, role=role, status=status))
                        write_snapshot(solution.members_path, members)
                        if status == 'blocked':
                            ended = [key for key, entry in sessions.items()
                                     if entry['identity'] == identity and _live_session(entry, now)]
                            for key in ended:
                                sessions[key]['revoked'] = True
                                journal.append(_event(user, 'end', key, now))
                            write_snapshot(solution.sessions_path, sessions)
                        write_snapshot(solution.journal_path, journal)
                        return redirect(link(lang, sid, 'restricted'))
                    if action in ('end', 'end-account'):
                        if action == 'end':
                            target = fields['target']
                            row = sessions.get(target)
                            if row is None or not _live_session(row, now):
                                return fail('404 Not Found', 'session_missing')
                            if target == sid:
                                return fail('409 Conflict', 'acting_session')
                            owner, targets = row['identity'], [target]
                        else:
                            owner = fields['account']
                            if not _key(owner) or owner not in solution.readers:
                                return fail('400 Bad Request', 'invalid_request')
                            targets = [key for key, entry in sessions.items()
                                       if entry['identity'] == owner and _live_session(entry, now) and key != sid]
                            if not targets:
                                return fail('404 Not Found', 'session_missing')
                        if owner != user and 'revoke' not in grants:
                            return fail('403 Forbidden', 'forbidden')
                        for key in targets:
                            sessions[key]['revoked'] = True
                            journal.append(_event(user, 'end', key, now))
                        write_snapshot(solution.sessions_path, sessions)
                        write_snapshot(solution.journal_path, journal)
                        return redirect(link(lang, sid, 'ended'))
                    sessions[sid]['revoked'] = True
                    journal.append(_event(user, 'sign-out', sid, now))
                    write_snapshot(solution.sessions_path, sessions)
                    write_snapshot(solution.journal_path, journal)
            except STORAGE_ERRORS:
                return fail('503 Service Unavailable', 'save_unavailable')
            return redirect(link(lang, done='ended'))

        notice = f'<p role="status">{m["done_" + done[0]]}</p>' if done[0] else ''
        if not signed_in:
            if sid:
                notice += f'<p>{m["session_invalid"]}</p>'
            if member is None:
                redeem = '/redeem' + ('' if lang == 'en' else '?lang=nl')
                body = (f'<p>{m["not_member"]}</p>'
                        f'<p><a href="{redeem}">{m["redeem_heading"]}</a></p>')
            elif member['status'] == 'blocked':
                body = f'<p>{m["access_blocked"]}</p>'
            else:
                body = f'<p>{m["start_help"]}</p>' + form('start', confirm=False, password=False)
            return page(notice + body)

        parts = [notice, f'<section aria-labelledby="own"><h2 id="own">{m["own_heading"]}</h2>'
                 f'<p>{m["role"]}: <bdi>{escape(member["role"])}</bdi> · {m[member["status"]]}</p>'
                 f'<p>{m["acting_session"]}: <code>{escape(sid)}</code></p>']
        own = sorted(((key, row) for key, row in sessions.items()
                      if row['identity'] == user and _live_session(row, now)),
                     key=lambda item: item[1]['created'])
        rows = [(f'<code>{escape(key)}</code>', f'<time datetime="{row["created"]}">{row["created"]}</time>',
                 f'<time datetime="{row["expires"]}">{row["expires"]}</time>',
                 f'<p>{m["acting_session"]}</p>' if key == sid else
                 form('end', (f'<input type="hidden" name="target" value="{key}">',)))
                for key, row in own]
        parts.append(table(m['own_sessions'], (m['session'], m['created'], m['expires'], m['action']), rows)
                     if rows else f'<p>{m["no_sessions"]}</p>')
        parts.append(form('end-account', (f'<input type="hidden" name="account" value="{escape(user)}">',))
                     + form('sign-out', password=False) + '</section>')

        if 'invite' in grants:
            parts.append(f'<section aria-labelledby="invitations"><h2 id="invitations">{m["invitations"]}</h2>')
            pending = sorted(((key, row) for key, row in invitations.items() if _pending(row, now)),
                             key=lambda item: item[1]['expires'])
            rows = [(f'<code>{escape(key)}</code>', f'<bdi>{escape(row["identity"])}</bdi>', escape(row['role']),
                     f'<time datetime="{row["expires"]}">{row["expires"]}</time>',
                     form('revoke-invitation', (f'<input type="hidden" name="target" value="{key}">',)))
                    for key, row in pending]
            parts.append(table(m['invitations'], (m['invitation'], m['identity'], m['role'], m['expires'], m['action']),
                               rows) if rows else f'<p>{m["no_invitations"]}</p>')
            candidates = [(identity, identity) for identity in sorted(solution.readers) if identity not in members]
            if candidates:
                parts.append(form('invite', (
                    select(m['identity'], 'identity', candidates, candidates[0][0]),
                    select(m['role'], 'role', [(role, role) for role in solution.roles], solution.roles[0]))))
            else:
                parts.append(f'<p>{m["no_candidates"]}</p>')
            parts.append('</section>')

        if 'restrict' in grants:
            parts.append(f'<section aria-labelledby="members"><h2 id="members">{m["members"]}</h2>'
                         f'<p>{m["restrict_help"]}</p>')
            rows = [(f'<bdi>{escape(identity)}</bdi>', escape(row['role']), m[row['status']],
                     form('restrict', (
                         select(m['identity'], 'identity',
                                [(identity, identity) for identity in sorted(members)], identity),
                         select(m['role'], 'role', [(role, role) for role in solution.roles], row['role']),
                         select(m['status'], 'status', [(status, m[status]) for status in STATUSES], row['status']))))
                    for identity, row in sorted(members.items())]
            parts.append(table(m['members'], (m['identity'], m['role'], m['status'], m['action']), rows)
                         if rows else f'<p>{m["no_members"]}</p>')
            parts.append('</section>')

        if 'revoke' in grants:
            parts.append(f'<section aria-labelledby="sessions"><h2 id="sessions">{m["sessions"]}</h2>'
                         f'<p>{m["sessions_help"]}</p>')
            live = sorted(((key, row) for key, row in sessions.items() if _live_session(row, now)),
                          key=lambda item: item[1]['created'])
            rows = [(f'<code>{escape(key)}</code>', f'<bdi>{escape(row["identity"])}</bdi>',
                     f'<time datetime="{row["created"]}">{row["created"]}</time>',
                     f'<time datetime="{row["expires"]}">{row["expires"]}</time>',
                     f'<p>{m["acting_session"]}</p>' if key == sid else
                     form('end', (f'<input type="hidden" name="target" value="{key}">',)))
                    for key, row in live]
            parts.append(table(m['sessions'], (m['session'], m['identity'], m['created'], m['expires'], m['action']),
                               rows) if rows else f'<p>{m["no_sessions"]}</p>')
            accounts = [(identity, identity) for identity in sorted({row['identity'] for _, row in live})]
            if accounts:
                parts.append(form('end-account', (select(m['account'], 'account', accounts, accounts[0][0]),)))
            parts.append('</section>')
        return page(''.join(parts))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'MEMBER_ACCESS_LANG'))
