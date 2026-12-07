"""Account-owned opt-in and test delivery to synthetic Unix socket receivers."""

import json
from html import escape
from pathlib import Path
from re import fullmatch
from secrets import token_hex
from stat import S_IMODE, S_ISREG, S_ISSOCK
from string import Template

from account_forms import account_csrf, read_form
from auditlog import reply, unique_keys
from messaging import deliver_local
from snapshot import locked_directory, write_snapshot


MESSAGES = {
    lang: json.loads((Path(__file__).with_name('locales') / f'device-notifications.{lang}.json')
                     .read_text(encoding='utf-8'))
    for lang in ('en', 'nl')
}

OPTIONAL = ('info', 'warning', 'critical')
THRESHOLDS = (*OPTIONAL, 'mandatory-only')
TESTS = (*OPTIONAL, 'mandatory')
DEVICE = r'[a-z0-9][a-z0-9-]{0,23}'
FIELDS = {
    'register': {'device', 'consent'}, 'save': {'device', 'minimum'},
    'revoke': {'device'}, 'test': {'severity'},
}
EMPTY_REVISION = '0' * 64
FORM_POLICY = [('Content-Security-Policy', "form-action 'self'")]


def approved_devices(config, preferences, readers, options):
    """Return the private state path and the operator-approved account/device map."""
    if not isinstance(options, dict) or options.keys() != {'state', 'accounts'}:
        raise ValueError('Invalid synthetic device configuration')
    state, accounts = options['state'], options['accounts']
    if not isinstance(state, str) or not fullmatch(r'[a-zA-Z0-9_-]+\.json', state):
        raise ValueError('Expected a local device state filename')
    path = config.parent / state
    if path in (config, preferences) or path.resolve() != path:
        raise ValueError('Device state must be separate and solution-local')
    if not isinstance(accounts, dict) or accounts.keys() - readers:
        raise ValueError('Devices may only be assigned to granted accounts')
    seen = set()
    for devices in accounts.values():
        if not isinstance(devices, list) or len(devices) > 4:
            raise ValueError('Expected up to four synthetic devices per account')
        for device in devices:
            if not isinstance(device, str) or not fullmatch(DEVICE, device) or device in seen:
                raise ValueError('Expected a unique synthetic device ID')
            seen.add(device)
    return path, accounts


def _read_state(path, user):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return {}, {}
    if not S_ISREG(info.st_mode) or info.st_nlink != 1 or S_IMODE(info.st_mode) & 0o077:
        raise ValueError('Expected a private, unshared device state file')
    with path.open(encoding='utf-8') as file:
        accounts = json.load(file, object_pairs_hook=unique_keys)
    if not isinstance(accounts, dict):
        raise ValueError('Invalid device state')
    if user not in accounts:
        return accounts, {}
    row = accounts[user]
    if (not isinstance(row, dict) or row.keys() != {'revision', 'devices'}
            or not isinstance(row['revision'], str) or not fullmatch('[a-f0-9]{64}', row['revision'])
            or not isinstance(row['devices'], dict)
            or any(not fullmatch(DEVICE, device) or minimum not in THRESHOLDS
                   for device, minimum in row['devices'].items())):
        raise ValueError('Invalid account device state')
    return accounts, row


def socket_name(device):
    return f'device-{device}.sock'


def _deliver(config, devices, active, lang, severity):
    results = []
    for device in devices:
        if device not in active:
            continue
        minimum = active[device]
        if severity != 'mandatory' and (minimum == 'mandatory-only'
                                         or OPTIONAL.index(severity) < OPTIONAL.index(minimum)):
            results.append((device, 'test_filtered'))
            continue
        endpoint = socket_name(device)
        try:
            # Never follow a link to a different local receiver, even inside the solution.
            info = (config.parent / endpoint).lstat()
            if not S_ISSOCK(info.st_mode) or info.st_nlink != 1:
                raise ValueError('Expected an approved, unshared local socket')
            deliver_local(config, endpoint, {'version': 1, 'kind': 'device-notification-test',
                                              'device': device, 'language': lang, 'severity': severity})
        except (OSError, ValueError, RuntimeError):
            outcome = 'test_failed'
        else:
            outcome = 'test_acknowledged'
        results.append((device, outcome))
    return results


def _controls(devices, active, lang, messages, revision, csrf, notice, results):
    hidden = (f'<input type="hidden" name="revision" value="{revision}">'
              f'<input type="hidden" name="csrf" value="{csrf}">')

    def form(action, fields, label, name):
        return (f'<form method="post" action="/devices?lang={lang}" aria-label="{name}">'
                f'{hidden}{fields}<button type="submit" name="action" value="{action}">'
                f'{messages[label]}</button></form>')

    def radios(field, prefix, choices, legend, checked=None):
        options = ''.join(
            f'<label for="{prefix}-{choice}"><input type="radio" name="{field}" '
            f'id="{prefix}-{choice}" value="{choice}" required'
            f'{" checked" if checked == choice else ""}> {messages[choice]}</label>'
            for choice in choices)
        return f'<fieldset><legend>{messages[legend]}</legend>{options}</fieldset>'

    parts = []
    if notice:
        parts.append(f'<p role="status">{messages[notice]}</p>')
    if results:
        parts.append(f'<h2 id="results">{messages["test_results"]}</h2><ul aria-labelledby="results">')
        parts.extend(f'<li><bdi>{device}</bdi>: {messages[outcome]}</li>' for device, outcome in results)
        parts.append('</ul>')
    if not devices:
        return ''.join(parts) + f'<p>{messages["no_devices"]}</p>'
    for device in devices:
        is_active = device in active
        state = messages['registered' if is_active else 'not_registered']
        parts.append(f'<section><h2><bdi>{device}</bdi></h2><p>{state}</p>')
        target = f'<input type="hidden" name="device" value="{device}">'
        if is_active:
            minimum = radios('minimum', f'minimum-{device}', THRESHOLDS, 'minimum', active[device])
            parts.append(form('save', target + minimum, 'save', f'{messages["save"]}: {device}'))
            parts.append(form('revoke', target, 'revoke', f'{messages["revoke"]}: {device}'))
        else:
            consent = (f'<label for="consent-{device}"><input type="checkbox" id="consent-{device}" '
                       f'name="consent" value="yes" required> {messages["consent"]}</label>')
            parts.append(form('register', target + consent, 'register', f'{messages["register"]}: {device}'))
        parts.append('</section>')
    if any(device in active for device in devices):
        parts.append(f'<section><h2>{messages["test_heading"]}</h2><p>{messages["test_scope"]}</p>'
                     + form('test', radios('severity', 'severity', TESTS, 'severity'), 'test', messages['test_heading'])
                     + '</section>')
    return ''.join(parts)


def create_device_page(config, preferences, readers, options, name, common):
    """Use the account preferences gateway and manifest; no independent account authority."""
    config = Path(config).resolve(strict=True)
    path, approved = approved_devices(config, preferences, readers, options)
    catalogs = {lang: {**messages, **MESSAGES[lang]} for lang, messages in common.items()}
    token, valid_token = account_csrf()
    template = Template(Path(__file__).with_suffix('.html').read_text(encoding='utf-8'))
    solution = escape(name)

    def application(env, start):
        user = env.get('REMOTE_USER')
        query, method = env['QUERY_STRING'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        messages = catalogs[lang]
        devices = approved.get(user, ())

        def fail(status, key, headers=()):
            return reply(start, status, messages[key], headers=headers)

        if user not in readers:
            return fail('403 Forbidden', 'forbidden')
        if method not in ('GET', 'POST'):
            return fail('405 Method Not Allowed', 'invalid_method', [('Allow', 'GET, POST')])
        if query not in ('', 'lang=en', 'lang=nl'):
            return fail('400 Bad Request', 'invalid_device_request')
        action = None
        if method == 'POST':
            try:
                fields = read_form(env, {'action', 'revision', 'csrf'}, {'device', 'consent', 'minimum', 'severity'})
                action = fields['action']
                if fields.keys() - {'action', 'revision', 'csrf'} != FIELDS.get(action):
                    raise ValueError('Invalid action fields')
            except ValueError:
                return fail('400 Bad Request', 'invalid_device_request')
            if not valid_token(user, fields['revision'], fields['csrf']):
                return fail('403 Forbidden', 'invalid_csrf')
            if 'device' in fields and fields['device'] not in devices:
                return fail('404 Not Found', 'device_missing')
            if (action == 'register' and fields['consent'] != 'yes'
                    or action == 'save' and fields['minimum'] not in THRESHOLDS
                    or action == 'test' and fields['severity'] not in TESTS):
                return fail('400 Bad Request', 'invalid_device_request')

        notice, results = None, ()
        try:
            # Revocation and test handoff are serialized using the same solution lock.
            with locked_directory(path.parent):
                accounts, row = _read_state(path, user)
                active = row.get('devices', {})
                revision = row.get('revision', EMPTY_REVISION)
                if action and fields['revision'] != revision:
                    return fail('409 Conflict', 'device_state_changed')
                if action == 'test':
                    results = _deliver(config, devices, active, lang, fields['severity'])
                    if not results:
                        return fail('409 Conflict', 'no_active_devices')
                elif action:
                    device = fields['device']
                    if (device in active) == (action == 'register'):
                        return fail('409 Conflict', 'device_state_changed')
                    if action == 'register':
                        active[device] = 'mandatory-only'
                    elif action == 'save':
                        active[device] = fields['minimum']
                    else:
                        del active[device]
                    revision = token_hex(32)
                    accounts[user] = {'revision': revision, 'devices': active}
                    write_snapshot(path, accounts)
                    notice = f'{action}_done'
        except (OSError, ValueError, RuntimeError):
            return fail('503 Service Unavailable', 'device_state_unavailable')

        content = _controls(devices, active, lang, messages, revision, token(user, revision), notice, results)
        other = 'en' if lang == 'nl' else 'nl'
        page = template.substitute(messages, lang=lang, solution=solution, user=escape(user), content=content,
                                   other=other, other_label=catalogs[other]['language_name'])
        return reply(start, '200 OK', page, 'text/html', headers=FORM_POLICY)

    return application
