"""Synthetic support cases backed by a solution-local audit journal."""

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from re import fullmatch
from uuid import uuid4

from auditlog import load_solution, unique_keys
from messaging import deliver_local
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot

MODE = 'synthetic-test-only'
SOURCE_ERRORS = (OSError, ValueError, RuntimeError, OverflowError)
CASE_ID = r'[a-f0-9]{32}'
SCOPE_ID = r'[a-z][a-z0-9-]{0,47}'
DESTINATION_ID = r'synthetic-[a-z0-9][a-z0-9-]{0,37}'
MESSAGE_ID = r'[1-9][0-9]{0,19}'
DIGEST = r'[0-9a-f]{64}'
RETENTION_LIMIT = 100
NEXT = {'open': ('in-progress',), 'in-progress': ('waiting-for-customer', 'resolved'),
        'waiting-for-customer': ('in-progress',), 'resolved': ('in-progress',)}
# Versioned fixtures are replayed from the creation event, not from mutable project settings.
DEADLINE_PROFILES = ('pausable-v1', 'fixed-v1')
DEADLINE_ACTIONS = ('acknowledge-deadline', 'pause-clock', 'resume-clock')
LIMITS = {'subject': 120, 'description': 1000, 'note': 1000, 'text': 1000, 'reason': 240}
FIELDS = {'create': ('subject', 'description'), 'assign': ('assignee',), 'status': ('state',),
          'link': ('related',), 'note': ('note',), 'compose': ('text',), 'reply': ('text',),
          'revoke': (), 'send': ('message', 'password')}
GRANTS = {action: 'message' if action in ('compose', 'reply', 'send') else 'manage' for action in FIELDS}
FIELDS.update(dict.fromkeys(DEADLINE_ACTIONS, ('reason', 'password')))
GRANTS.update(dict.fromkeys(DEADLINE_ACTIONS, 'deadline'))


def matches(pattern, value):
    return isinstance(value, str) and fullmatch(pattern, value) is not None


def valid_text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and bool(value.strip())
            and all(c.isprintable() or c in '\n\r\t' for c in value))


def _identity(value):
    return valid_text(value, 128) and value.isprintable()


def _require(condition):
    if not condition:
        raise ValueError('Invalid support case data')


@dataclass
class Deadline:
    operational_due: datetime
    legal_due: datetime
    pausable: bool
    last_action: datetime
    acknowledged: bool = False
    paused_at: datetime | None = None

    def refusal(self, action, now, state):
        if state == 'resolved':
            return 'deadline_closed'
        if now < self.last_action:
            return 'deadline_clock_changed'
        if action == 'acknowledge-deadline':
            return 'deadline_duplicate' if self.acknowledged else None
        if action == 'resume-clock':
            return 'deadline_duplicate' if self.paused_at is None else None
        if not self.pausable:
            return 'deadline_fixed'
        if self.paused_at is not None:
            return 'deadline_duplicate'
        if now >= self.operational_due:
            return 'deadline_elapsed'
        return None


@dataclass
class Case:
    subject: str
    description: str
    state: str = 'open'
    assignee: str = ''
    revision: str = ''
    related: set = field(default_factory=set)
    messages: dict = field(default_factory=dict)
    history: list = field(default_factory=list)
    capability_hash: str = ''
    expires: int = 0
    posts: dict = field(default_factory=dict)
    deadline: Deadline | None = None

    def status_options(self):
        if self.state == 'in-progress' and self.deadline and self.deadline.paused_at is not None:
            return ('waiting-for-customer',)
        return NEXT[self.state]

    def accessible(self, now):
        return bool(self.capability_hash) and now < self.expires


class SupportCases:
    def __init__(self, path):
        self.config = Path(path).resolve(strict=True)
        (self.name, self.journal, self.readers, mode, self.scope, self.operators,
         self.destination, self.retention) = load_solution(
             self.config, 'events', 'mode', 'scope', 'operators', 'destination', optional=('retention',))
        _require(mode == MODE and matches(SCOPE_ID, self.scope) and matches(DESTINATION_ID, self.destination))
        _require(all(_identity(user) for user in self.readers) and isinstance(self.operators, dict) and all(
            user in self.readers and isinstance(grants, list)
            and all(grant in ('manage', 'message', 'retention', 'deadline') for grant in grants)
            for user, grants in self.operators.items()))
        self.assignees = sorted(user for user, grants in self.operators.items() if 'manage' in grants)
        self.endpoint = self.config.parent / (self.destination + '.sock')
        self.outbox = self.endpoint.with_suffix('.sqlite3')
        _require(self.journal not in (self.endpoint, self.outbox))

    def allowed(self, actor, action):
        return GRANTS[action] in self.operators.get(actor, ())

    def load(self):
        _require(solution_path(self.journal, self.config) == self.journal and self.journal.is_file())
        with self.journal.open(encoding='utf-8') as file:
            events = json.load(file, object_pairs_hook=unique_keys)
        _require(isinstance(events, list))
        cases = {}
        retired = set()
        for index, event in enumerate(events, 1):
            _require(isinstance(event, dict) and event.keys() == {'scope', 'time', 'actor', 'action', 'outcome', 'data'}
                     and event['scope'] == self.scope and _identity(event['actor'])
                     and isinstance(event['action'], str) and event['action'].startswith('support.')
                     and isinstance(event['data'], dict))
            _instant(event['time'])
            action, _, key = event['action'].removeprefix('support.').partition(':')
            _require(matches(CASE_ID, key))
            if action == 'retired':
                _require(not event['data'] and event['outcome'] == 'success' and key not in cases)
                retired.add(key)
            elif action in ('preview', 'purge', 'purged'):
                data = event['data']
                _require(event['outcome'] == 'success' and isinstance(data.get('cases'), list)
                         and len(data['cases']) <= RETENTION_LIMIT
                         and all(matches(CASE_ID, item) for item in data['cases'])
                         and len(set(data['cases'])) == len(data['cases']))
                if action == 'preview':
                    _require(data.keys() == {'cases', 'limit', 'policy', 'days'} and matches(DIGEST, data['policy'])
                             and type(data['days']) is int and data['days'] > 0
                             and type(data['limit']) is int and len(data['cases']) <= data['limit']
                             and 1 <= data['limit'] <= RETENTION_LIMIT)
                elif action == 'purge':
                    _require(data.keys() == {'cases', 'destinations'} and isinstance(data['destinations'], list)
                             and all(matches(DESTINATION_ID, dest) for dest in data['destinations']))
                else:
                    _require(data.keys() == {'cases'})
            else:
                _require(key not in retired)
                self._apply(cases, key, action, event, str(index), retired)
        return events, cases

    @staticmethod
    def _apply(cases, key, action, event, revision, retired=()):
        data, outcome = event['data'], event['outcome']
        instant = _instant(event['time'])
        _require(outcome == 'success' or (action == 'delivery' and outcome == 'failed'))
        intake = ('subject', 'description', 'capability_hash', 'expires')
        expected = {'compose': ('text', 'destination'), 'reply': ('text', 'destination'),
                    'intake': intake, 'contact': intake, 'post': ('request', 'text'),
                    'attempt': ('message',), 'delivery': ('message',)}
        fields = expected.get(action, FIELDS.get(action))
        if action == 'create' and 'deadline_profile' in data:
            fields = (*fields, 'deadline_profile')
            _require(data['deadline_profile'] in DEADLINE_PROFILES)
        if action in DEADLINE_ACTIONS:
            fields = ('reason',)
        _require(action != 'send' and fields is not None and data.keys() == set(fields)
                 and all(valid_text(value, LIMITS[name]) for name, value in data.items() if name in LIMITS))
        if action in ('create', 'contact', 'intake'):
            if action != 'create':
                _require(matches(DIGEST, data['capability_hash']) and type(data['expires']) is int
                         and data['expires'] > int(instant.timestamp()))
            _require(key not in cases and data['subject'].isprintable())
            if action == 'create':
                case = Case(data['subject'], data['description'])
                if 'deadline_profile' in data:
                    case.deadline = Deadline(instant + timedelta(hours=24), instant + timedelta(hours=72),
                                             data['deadline_profile'] == 'pausable-v1', instant)
                cases[key] = case
            else:
                cases[key] = Case(**data)
        _require(key in cases)
        case = cases[key]
        if action == 'assign':
            _require(_identity(data['assignee']) and data['assignee'] != case.assignee)
            case.assignee = data['assignee']
        elif action == 'status':
            _require(data['state'] in case.status_options())
            case.state = data['state']
        elif action == 'link':
            related = data['related']
            _require(matches(CASE_ID, related) and (related in cases or related in retired)
                     and related != key and related not in case.related)
            if related not in retired:
                case.related.add(related)
        elif action == 'revoke':
            _require(bool(case.capability_hash))
            case.capability_hash = ''
        elif action == 'post':
            _require(matches(CASE_ID, data['request']) and data['request'] not in case.posts
                     and case.state != 'resolved' and case.accessible(instant.timestamp()))
            case.posts[data['request']] = data['text']
        elif action in ('compose', 'reply'):
            _require(matches(DESTINATION_ID, data['destination']))
            case.messages[revision] = {**data, 'state': 'draft', 'requester': action == 'reply'}
        elif action in ('attempt', 'delivery'):
            ident = data['message']
            _require(matches(MESSAGE_ID, ident) and ident in case.messages)
            message = case.messages[ident]
            _require(message['state'] != 'accepted')
            if action == 'delivery':
                previous, attempt = case.history[-1]
                _require(previous == 'attempt' and attempt['data'] == data and attempt['actor'] == event['actor'])
            message['state'] = 'accepted' if action == 'delivery' and outcome == 'success' else 'unconfirmed'
        elif action in DEADLINE_ACTIONS:
            deadline = case.deadline
            _require(deadline is not None and not deadline.refusal(action, instant, case.state))
            if action == 'acknowledge-deadline':
                deadline.acknowledged = True
            elif action == 'pause-clock':
                deadline.paused_at = instant
            else:
                deadline.operational_due += instant - deadline.paused_at
                deadline.paused_at = None
            deadline.last_action = instant
        case.history.append((action, event))
        case.revision = revision

    def _record(self, events, cases, key, actor, action, data, *, outcome='success', now=None):
        instant = datetime.now(timezone.utc) if now is None else datetime.fromtimestamp(now, timezone.utc)
        event = dict(scope=self.scope, actor=actor, time=instant.isoformat(timespec='seconds').replace('+00:00', 'Z'),
                     action=f'support.{action}:{key}', data=data, outcome=outcome)
        self._apply(cases, key, action, event, str(len(events) + 1))
        events.append(event)
        write_snapshot(self.journal, events)

    def mutate(self, actor, key, action, revision, data, *, clock=time.time):
        with locked_directory(self.journal.parent):
            if action in DEADLINE_ACTIONS:
                current = SupportCases(self.config)
                if (current.scope != self.scope or current.journal != self.journal
                        or actor not in current.readers or not current.allowed(actor, action)):
                    return 'forbidden', key
            events, cases = self.load()
            case = cases.get(key)
            if action == 'create':
                if revision != str(len(events)):
                    return 'changed', key
                key = uuid4().hex
            elif case is None or case.revision != revision:
                return 'changed', key

            if action == 'assign' and (data['assignee'] not in self.assignees or data['assignee'] == case.assignee):
                return 'invalid_assignee', key
            if action == 'status' and data['state'] not in case.status_options():
                if data['state'] == 'resolved' and case.state == 'in-progress':
                    return 'deadline_resume_first', key
                return 'invalid_transition', key
            if action == 'link' and (data['related'] == key or data['related'] not in cases
                                     or data['related'] in case.related):
                return 'invalid_link', key
            if action == 'revoke' and not case.capability_hash:
                return 'changed', key
            if action == 'reply' and (not case.accessible(time.time()) or case.state == 'resolved'):
                return 'conversation_closed', key
            if action in ('compose', 'reply'):
                data = {**data, 'destination': self.destination}

            now = int(clock()) if action in DEADLINE_ACTIONS or action == 'create' else None

            def record(action, data, outcome='success'):
                self._record(events, cases, key, actor, action, data, outcome=outcome, now=now)

            if action in DEADLINE_ACTIONS:
                failure = (case.deadline.refusal(action, datetime.fromtimestamp(now, timezone.utc), case.state)
                           if case.deadline is not None else 'deadline_missing')
                if failure:
                    return failure, key
            if action == 'send':
                ident = data['message']
                message = case.messages.get(ident)
                if (message is None or message['state'] == 'accepted'
                        or (message['requester'] and (case.state == 'resolved' or not case.accessible(time.time())))
                        or message['destination'] != self.destination):
                    return 'invalid_message', key
                record('attempt', data)
                payload = dict(version=1, kind='support-message', scope=self.scope, case=key,
                               destination=self.destination, text=message['text'],
                               idempotency_key=sha256(f'{self.scope}:{self.destination}:{key}:{ident}'.encode()).hexdigest())
                try:
                    _require(solution_path(self.endpoint, self.config) == self.endpoint)
                    deliver_local(self.config, self.endpoint.name, payload)
                except SOURCE_ERRORS:
                    record('delivery', data, 'failed')
                else:
                    record('delivery', data)
            else:
                record(action, data)
        return None, key
