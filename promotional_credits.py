"""Manage promotional credits against a solution's synthetic finance transactions."""

import json
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from string import Template

from account_forms import account_csrf, read_form
from auditlog import MESSAGES as COMMON, load_solution, reply, serve_local
from finance import TEST_MODE, _grant, _json, _ledger, _load_finance_solution, _matches, _object, _policy
from reporting import _instant, report_date, solution_path
from snapshot import locked_directory, write_snapshot

MESSAGES = {lang: {**common, **_json(Path(__file__).with_name('locales') / f'promotional-credits.{lang}.json')}
            for lang, common in COMMON.items()}
TEMPLATE = Template(Path(__file__).with_name('service_view.html').read_text(encoding='utf-8'))
CODE = r'[a-z][a-z0-9\-]{0,63}'
TRANSACTION = r'[a-zA-Z0-9_\-]{1,128}'
ACTIONS = {'create': 'finance.promotional-credit.created', 'deactivate': 'finance.promotional-credit.deactivated',
           'redeem': 'finance.promotional-credit.redeemed'}
OPERATIONS = {action: kind for kind, action in ACTIONS.items()}
INPUTS = {'create': {'credit', 'amount_minor', 'max_uses', 'expires_on'}, 'deactivate': set(),
          'redeem': {'transaction'}}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)


@dataclass(frozen=True)
class _Solution:
    scope: dict
    readers: frozenset
    managers: frozenset
    redeemers: frozenset
    finance: Path
    ledger: Path
    journal: Path
    categories: dict
    eligible: frozenset
    limits: dict


def _positive(value, ceiling):
    return type(value) is int and 0 < value <= ceiling


def _solution(config):
    name, journal, readers, mode, key, finance, managers, redeemers, eligible, limits = load_solution(
        config, 'journal', 'mode', 'scope', 'finance', 'managers', 'redeemers', 'eligible_categories', 'limits')
    managers, redeemers = _grant(managers, readers), _grant(redeemers, readers)
    _object(limits, 'amount_minor', 'max_uses', 'valid_days')
    if (mode != TEST_MODE or not name.isprintable() or not _matches(key, CODE)
            or journal.parent != config.parent or not _matches(finance, r'[a-zA-Z0-9_-]+\.json')
            or not _positive(limits['amount_minor'], 10**9) or not _positive(limits['max_uses'], 10**9)
            or not _positive(limits['valid_days'], 3660)):
        raise ValueError('Invalid synthetic credit configuration')
    finance = solution_path(config.parent / finance, config)
    if finance.parent != config.parent or finance == journal:
        raise ValueError('Expected a separate finance configuration in the same directory')
    finance_name, ledger, finance_readers, _, _, categories, policy, _, _, reviews, _ = _load_finance_solution(finance)
    if (name != finance_name or not redeemers <= finance_readers or not isinstance(categories, dict)
            or any(not _matches(category, CODE) or kind not in ('income', 'expense')
                   for category, kind in categories.items())
            or not isinstance(eligible, list) or not eligible
            or not all(isinstance(category, str) and category in categories for category in eligible)
            or not isinstance(reviews, str)
            or journal in (ledger, solution_path(finance.parent / reviews, finance))):
        raise ValueError('Invalid finance scope or eligible categories')
    policy = _policy(policy, categories)
    scope = {'solution': name, 'key': key, 'policy_id': policy['id'], 'mode': TEST_MODE,
             'jurisdiction': policy['jurisdiction'], 'currency': policy['currency']}
    return _Solution(scope, readers, managers, redeemers, finance, ledger, journal, categories,
                     frozenset(eligible), limits)


@dataclass
class _Credit:
    terms: dict
    expires: date
    used: int = 0
    deactivated: bool = False

    def status(self, now):
        if self.deactivated:
            return 'inactive'
        if now.date() >= self.expires:
            return 'expired'
        return 'exhausted' if self.used >= self.terms['max_uses'] else 'active'


class _Rejected(ValueError):
    """A proposed (not persisted) transition was refused."""


class _Journal:
    def __init__(self, solution):
        self.events = _json(solution.journal)
        self.credits = {}
        self.transactions = set()
        self.scope = solution.scope
        self.latest = None
        if not isinstance(self.events, list):
            raise ValueError('Expected an audit event list')
        for event in self.events:
            try:
                self.apply(event)
            except _Rejected as error:
                raise ValueError('Invalid stored credit transition') from error

    def apply(self, event):
        _object(event, 'scope', 'time', 'actor', 'action', 'outcome', 'credit', 'data')
        now = _instant(event['time'])
        code, data = event['credit'], event['data']
        actor, action = event['actor'], event['action']
        if (event['scope'] != self.scope or event['outcome'] != 'success' or not _matches(code, CODE)
                or not isinstance(actor, str) or not actor.isprintable()
                or not isinstance(action, str) or action not in OPERATIONS):
            raise ValueError('Invalid credit audit event')
        if self.latest is not None and now < self.latest:
            raise _Rejected('clock_changed')
        kind = OPERATIONS[action]
        if kind == 'create':
            _object(data, 'amount_minor', 'max_uses', 'expires_on')
            expires = report_date(data['expires_on'])
            if not _positive(data['amount_minor'], 10**9) or not _positive(data['max_uses'], 10**9):
                raise ValueError('Invalid credit terms')
            if code in self.credits:
                raise _Rejected('duplicate_credit')
            if expires <= now.date():
                raise _Rejected('invalid_terms')
            self.credits[code] = _Credit(data, expires)
        else:
            credit = self.credits.get(code)
            if credit is None:
                raise _Rejected('missing_credit')
            if kind == 'deactivate':
                _object(data)
                if credit.deactivated:
                    raise _Rejected('inactive_credit')
                credit.deactivated = True
            else:
                _object(data, 'transaction', 'amount_minor')
                transaction = data['transaction']
                if (not _matches(transaction, TRANSACTION) or type(data['amount_minor']) is not int
                        or data['amount_minor'] != credit.terms['amount_minor']):
                    raise ValueError('Invalid redemption')
                if transaction in self.transactions:
                    raise _Rejected('duplicate_transaction')
                state = credit.status(now)
                if state != 'active':
                    raise _Rejected(state + '_credit')
                self.transactions.add(transaction)
                credit.used += 1
        self.latest = now


def _revision(solution, journal):
    context = [solution.scope, str(solution.journal), str(solution.ledger), sorted(solution.eligible),
               solution.limits, journal.events]
    return sha256(json.dumps(context, sort_keys=True).encode('ascii')).hexdigest()


def _change(solution, journal, kind, code, form, user, now):
    data = {}
    if kind == 'create':
        code = form['credit']
        if not _matches(code, CODE):
            raise _Rejected('invalid_terms')
        for key in ('amount_minor', 'max_uses'):
            value = form[key]
            if not fullmatch(r'[0-9]{1,10}', value) or not _positive(int(value), solution.limits[key]):
                raise _Rejected('invalid_terms')
            data[key] = int(value)
        try:
            expires = report_date(form['expires_on'])
        except ValueError as error:
            raise _Rejected('invalid_terms') from error
        if not 0 < (expires - now.date()).days <= solution.limits['valid_days']:
            raise _Rejected('invalid_terms')
        data['expires_on'] = expires.isoformat()
    elif kind == 'redeem':
        transaction = form['transaction']
        if not _matches(transaction, TRANSACTION):
            raise _Rejected('invalid_transaction')
        if code not in journal.credits:
            raise _Rejected('missing_credit')
        amount = journal.credits[code].terms['amount_minor']
        data = {'transaction': transaction, 'amount_minor': amount}
    event = {'scope': solution.scope, 'time': now.strftime('%Y-%m-%dT%H:%M:%SZ'), 'actor': user,
             'action': ACTIONS[kind], 'outcome': 'success', 'credit': code, 'data': data}
    journal.apply(event)
    if kind == 'redeem':
        scope = {key: solution.scope[key] for key in ('solution', 'jurisdiction', 'currency')}
        _, _, entries = _ledger(solution.finance, solution.ledger, scope, solution.categories)
        # Consume the full iterator; the finance reader validates some sources lazily.
        eligible = False
        for key, observed, (_, category, total) in entries:
            if key == transaction:
                eligible = observed <= now and category in solution.eligible and amount <= total
        if not eligible:
            raise _Rejected('invalid_transaction')
    journal.events.append(event)
    write_snapshot(solution.journal, journal.events)
    return code


def _overview(journal, now, m, suffix, *, manage, redeem):
    items = []
    for code, credit in sorted(journal.credits.items()):
        state = credit.status(now)
        links = []
        if redeem and state == 'active':
            links.append(f'<a href="/redeem/{code}{suffix}">{m["redeem_credit"].format(code=code)}</a>')
        if manage and not credit.deactivated:
            links.append(f'<a href="/deactivate/{code}{suffix}">{m["deactivate_credit"].format(code=code)}</a>')
        terms = m['terms'].format(currency=journal.scope['currency'], used=credit.used, **credit.terms)
        choices = f'<p>{" · ".join(links)}</p>' if links else ''
        items.append(f'<section id="{code}"><h2>{code}</h2><p><strong>{m[state]}</strong> · {terms}</p>{choices}</section>')
    return ''.join(items) or f'<p>{m["empty_credits"]}</p>'


def _redemptions(journal, m):
    rows = (f'<li>{m["receipt"].format(transaction=event["data"]["transaction"], credit=event["credit"],
                                       amount_minor=event["data"]["amount_minor"], currency=journal.scope["currency"],
                                       actor=escape(event["actor"]), time=event["time"])}</li>'
            for event in reversed(journal.events) if event['action'] == ACTIONS['redeem'])
    return f'<ol>{items}</ol>' if (items := ''.join(rows)) else f'<p>{m["empty_history"]}</p>'


def _form(m, action, kind, code, solution, journal, now, revision, token):
    def field(name, attrs, *, label=None):
        return f'<label for="{name}">{label or m[name]}</label><input id="{name}" name="{name}" {attrs} required>'

    content = ''
    if kind == 'create':
        days = now.date() + timedelta(days=solution.limits['valid_days'])
        first = now.date() + timedelta(days=1)
        content = (f'<p>{m["create_help"].format(currency=solution.scope["currency"], **solution.limits)}</p>'
                   + field('credit', f'pattern="{CODE}" maxlength="64" autocapitalize="none" spellcheck="false"')
                   + field('amount_minor', f'type="number" min="1" max="{solution.limits["amount_minor"]}"')
                   + field('max_uses', f'type="number" min="1" max="{solution.limits["max_uses"]}"')
                   + field('expires_on', f'type="date" min="{first}" max="{days}"'))
    else:
        credit = journal.credits[code]
        terms = m['terms'].format(currency=solution.scope['currency'], used=credit.used, **credit.terms)
        content = f'<p><strong>{code}</strong> · {terms}</p>'
        if kind == 'redeem':
            content += field('transaction', f'pattern="{TRANSACTION}" maxlength="128" autocapitalize="none" spellcheck="false"')
    return (f'<form method="post" action="{action}"><fieldset><legend>{m[kind + "_legend"]}</legend>{content}'
            f'<input type="hidden" name="revision" value="{revision}">'
            f'<input type="hidden" name="csrf" value="{token}">'
            f'<label><input type="checkbox" name="confirm" value="yes" required> {m[kind + "_confirm"]}</label>'
            + field('password', 'type="password" autocomplete="current-password"')
            + f'<p><button type="submit">{m[kind]}</button></p></fieldset></form>')


def create_app(config_path):
    """Use the authenticated gateway's identity and fresh authentication callback."""
    config = Path(config_path).resolve(strict=True)
    _solution(config)
    token, valid_token = account_csrf()

    def application(env, start):
        route, query, method = env['PATH_INFO'], env['QUERY_STRING'], env['REQUEST_METHOD']
        lang = 'nl' if query == 'lang=nl' else 'en'
        m = MESSAGES[lang]
        suffix = '?lang=nl' if lang == 'nl' else ''
        other = 'en' if lang == 'nl' else 'nl'
        user = env.get('REMOTE_USER')
        kind, _, code = route[1:].partition('/')
        view = {'/': 'overview', '/history': 'history', '/create': 'create'}.get(route)
        if view is None and kind in ('deactivate', 'redeem') and _matches(code, CODE):
            view = kind

        def error(status, key):
            return reply(start, status, m[key])

        if view is None:
            return error('404 Not Found', 'not_found')
        mutable = view in ACTIONS
        try:
            solution = _solution(config)
        except SOURCE_ERRORS:
            return error('503 Service Unavailable', 'config_unavailable')

        def granted(s):
            return user in (s.redeemers if view == 'redeem' else s.managers if mutable else s.readers)

        if not granted(solution):
            return error('403 Forbidden', 'forbidden')
        if query not in ('', 'lang=en', 'lang=nl'):
            return error('400 Bad Request', 'invalid_selection')
        if method != 'GET' and not (method == 'POST' and mutable):
            return reply(start, '405 Method Not Allowed', m['invalid_method'],
                         headers=[('Allow', 'GET, POST' if mutable else 'GET')])

        def render(content, status='200 OK', title=None):
            links = []
            for target, label in (('/', 'overview'), ('/history', 'history'), ('/create', 'create')):
                if label == 'create' and user not in solution.managers:
                    continue
                if target == route:
                    links.append(f'<span aria-current="page">{m[label]}</span>')
                else:
                    links.append(f'<a href="{target}{suffix}">{m[label]}</a>')
            nav = f'<nav aria-label="{m["navigation"]}">{" · ".join(links)}</nav>'
            body = TEMPLATE.substitute(lang=lang, title=title or m[view], name=escape(solution.scope['solution']),
                                       route=route, other=other, other_name=MESSAGES[other]['language_name'],
                                       content=f'{nav}<p>{m["synthetic"]}</p>{content}')
            return reply(start, status, body, 'text/html', headers=[('Content-Security-Policy', "form-action 'self'")])

        def problem(status, key):
            return render(f'<p>{m[key]}</p>', status, m['not_saved'] if method == 'POST' else None)

        identity = (user, route)
        if method == 'POST':
            try:
                form = read_form(env, {'revision', 'csrf', 'password'}, INPUTS[kind] | {'confirm'})
                if not INPUTS[kind] <= form.keys():
                    raise ValueError('Missing credit details')
            except ValueError:
                return problem('400 Bad Request', 'invalid_form')
            if not valid_token(identity, form['revision'], form['csrf']):
                return problem('403 Forbidden', 'invalid_csrf')
            if form.get('confirm') != 'yes':
                return problem('400 Bad Request', 'confirmation_required')
            authenticate = env.get('manage_next.reauthenticate')
            if not callable(authenticate) or not form['password'] or not authenticate(form['password']):
                return problem('403 Forbidden', 'auth_required')

        try:
            if method == 'POST':
                with locked_directory(config.parent):
                    solution = _solution(config)
                    if not granted(solution):
                        return error('403 Forbidden', 'forbidden')
                    journal = _Journal(solution)
                    if form['revision'] != _revision(solution, journal):
                        return problem('409 Conflict', 'changed')
                    code = _change(solution, journal, kind, code, form, user, datetime.now(timezone.utc))
                destination = '/history' + suffix if kind == 'redeem' else '/' + suffix + '#' + code
                return reply(start, '303 See Other', '', headers=[('Location', destination)])
            journal = _Journal(solution)
        except _Rejected as rejected:
            key = rejected.args[0]
            status = '400 Bad Request' if key in ('invalid_terms', 'invalid_transaction') else '409 Conflict'
            return problem(status, key)
        except SOURCE_ERRORS:
            return problem('503 Service Unavailable', 'unavailable')

        now = datetime.now(timezone.utc)
        if view == 'overview':
            return render(_overview(journal, now, m, suffix, manage=user in solution.managers,
                                    redeem=user in solution.redeemers))
        if view == 'history':
            return render(_redemptions(journal, m))
        if kind != 'create':
            credit = journal.credits.get(code)
            if credit is None:
                return problem('404 Not Found', 'missing_credit')
            state = credit.status(now)
            if credit.deactivated or (kind == 'redeem' and state != 'active'):
                return problem('409 Conflict', state + '_credit')
        revision = _revision(solution, journal)
        return render(_form(m, route + suffix, kind, code, solution, journal, now, revision, token(identity, revision)))

    return application


if __name__ == '__main__':
    sys.exit(serve_local(create_app, MESSAGES, 'PROMOTIONAL_CREDITS_LANG'))
