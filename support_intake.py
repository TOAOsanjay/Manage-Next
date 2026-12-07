"""Unmounted synthetic WSGI adapter. No listener, external provider or case-admin routes."""

import hmac
import json
import time
from hashlib import sha256
from re import fullmatch

from auditlog import reply, unique_keys
from reporting import solution_path
from snapshot import locked_directory, write_snapshot
from support_case_register import MESSAGES
from support_cases import CASE_ID, DIGEST, LIMITS, SOURCE_ERRORS, SupportCases, matches, valid_text

MAX_BODY = 16384
CONTACT_LIMIT = 3
WINDOW = 60
LIFETIME = 86400


def _admit(path, config, now):
    """Called under the journal lock; one bounded rolling window per solution, not per claimed identity."""
    if solution_path(path, config) != path:
        raise ValueError('Invalid rate window path')
    try:
        with path.open(encoding='ascii') as source:
            times = json.load(source)
    except FileNotFoundError:
        times = []
    if not isinstance(times, list) or len(times) > CONTACT_LIMIT or not all(type(t) is int for t in times):
        raise ValueError('Invalid rate window')
    times = [t for t in times if t > now - WINDOW]
    if len(times) == CONTACT_LIMIT:
        return False
    write_snapshot(path, [*times, now])
    return True


def _conversation(case, m):
    messages = []
    for action, event in case.history:
        data = event['data']
        if action == 'post':
            messages.append({'sender': 'requester', 'text': data['text']})
        elif action == 'delivery' and event['outcome'] == 'success':
            message = case.messages[data['message']]
            if message['requester']:
                messages.append({'sender': 'support', 'text': message['text']})
    return dict(subject=case.subject, description=case.description, state=m[case.state],
                read_only=case.state == 'resolved', messages=messages)


def create_app(config_path, signing_key, *, clock=time.time):
    """Inject a private test integration key, independent of operator login credentials."""
    workflow = SupportCases(config_path)
    if not isinstance(signing_key, bytes) or len(signing_key) < 32:
        raise ValueError('Expected at least 32 bytes of integration key material')
    rate_file = workflow.journal.with_name(workflow.journal.name + '.contact-window')

    def application(env, start):
        path, method, query = env['PATH_INFO'], env['REQUEST_METHOD'], env['QUERY_STRING']
        lang = 'nl' if query == 'lang=nl' else 'en'
        m = MESSAGES[lang]

        def respond(status, code=None, *, headers=(), **fields):
            if code:
                fields['message'] = m[code]
            return reply(start, status, json.dumps(fields, ensure_ascii=False), 'application/json',
                         [('Content-Language', lang), *headers])

        conversation = fullmatch(f'/conversation/({CASE_ID})', path)
        if not conversation and path not in ('/intake', '/contact'):
            return respond('404 Not Found', 'not_found')
        if query not in ('', 'lang=en', 'lang=nl'):
            return respond('400 Bad Request', 'invalid_selection')
        if method != 'POST' and not (conversation and method == 'GET'):
            allow = 'GET, POST' if conversation else 'POST'
            return respond('405 Method Not Allowed', 'invalid_method', headers=[('Allow', allow)])

        try:
            if path == '/contact':
                with locked_directory(workflow.journal.parent):
                    if not _admit(rate_file, workflow.config, int(clock())):
                        return respond('429 Too Many Requests', 'rate_limited', headers=[('Retry-After', str(WINDOW))])
            if method == 'POST':
                length = env.get('CONTENT_LENGTH', '')
                if (env.get('CONTENT_TYPE') != 'application/json' or not matches(r'[0-9]{1,5}', length)
                        or not 0 < int(length) <= MAX_BODY):
                    return respond('400 Bad Request', 'invalid_form')
                raw = env['wsgi.input'].read(int(length))
                if len(raw) != int(length):
                    return respond('400 Bad Request', 'invalid_form')
                if path == '/intake':
                    signature = env.get('HTTP_X_INTAKE_SIGNATURE', '')
                    expected = hmac.new(signing_key, b'intake:' + workflow.scope.encode() + b':' + raw, sha256)
                    if not matches(DIGEST, signature) or not hmac.compare_digest(expected.hexdigest(), signature):
                        return respond('403 Forbidden', 'access_denied')
                try:
                    data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys)
                except (ValueError, RecursionError):
                    return respond('400 Bad Request', 'invalid_form')
                fields = ('text',) if conversation else ('subject', 'description')
                if (not isinstance(data, dict) or data.keys() != {'request', *fields}
                        or not matches(CASE_ID if conversation else DIGEST, data['request'])
                        or not all(valid_text(data[k], LIMITS[k]) for k in fields)
                        or (not conversation and not data['subject'].isprintable())):
                    return respond('400 Bad Request', 'invalid_form')

            with locked_directory(workflow.journal.parent):
                now = int(clock())
                events, cases = workflow.load()
                if not conversation:
                    action = path[1:]
                    # A private 256-bit retry nonce lets the caller recover a lost receipt. Neither
                    # the journal nor the public case ID contains enough information to mint access.
                    nonce = bytes.fromhex(data['request'])
                    context = f'{workflow.scope}:{action}'.encode()
                    key = hmac.new(nonce, b'case:' + context, sha256).hexdigest()[:32]
                    token = hmac.new(signing_key, b'access:' + context + b':' + nonce, sha256).hexdigest()
                    digest = sha256(token.encode()).hexdigest()
                    case = cases.get(key)
                    if case is None:
                        if any(e['action'] == f'support.retired:{key}' for e in events):
                            return respond('403 Forbidden', 'access_denied')
                        record = dict(subject=data['subject'], description=data['description'], expires=now + LIFETIME,
                                      capability_hash=digest)
                        workflow._record(events, cases, key, action, action, record, now=now)
                    elif not case.accessible(now) or not hmac.compare_digest(case.capability_hash, digest):
                        return respond('403 Forbidden', 'access_denied')
                    elif (case.subject, case.description) != (data['subject'], data['description']):
                        return respond('409 Conflict', 'retry_conflict')
                    return respond('200 OK' if case else '201 Created', 'request_received', case=key, token=token,
                                   expires=cases[key].expires)

                key = conversation[1]
                case = cases.get(key)
                bearer = fullmatch(r'Bearer ([0-9a-f]{64})', env.get('HTTP_AUTHORIZATION', ''))
                if (not bearer or not case or not case.accessible(now) or not hmac.compare_digest(
                        case.capability_hash, sha256(bearer[1].encode()).hexdigest())):
                    return respond('403 Forbidden', 'access_denied')
                if method == 'GET':
                    return respond('200 OK', **_conversation(case, m))
                previous = case.posts.get(data['request'])
                if previous is not None:
                    if previous != data['text']:
                        return respond('409 Conflict', 'retry_conflict')
                    return respond('200 OK', 'post_received')
                if case.state == 'resolved':
                    return respond('409 Conflict', 'conversation_closed')
                workflow._record(events, cases, key, 'requester', 'post', data, now=now)
                return respond('201 Created', 'post_received')
        except SOURCE_ERRORS:
            return respond('503 Service Unavailable', 'unavailable')

    return application
