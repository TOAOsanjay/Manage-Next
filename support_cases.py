"""Synthetic support cases backed by a solution-local audit journal."""

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from re import fullmatch
from uuid import uuid4

from auditlog import load_solution, unique_keys
from messaging import deliver_local
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot

MODE = 'synthetic-test-only'
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
CASE_ID = r'[a-f0-9]{32}'
SCOPE_ID = r'[a-z][a-z0-9-]{0,47}'
DESTINATION_ID = r'synthetic-[a-z0-9][a-z0-9-]{0,37}'
MESSAGE_ID = r'[1-9][0-9]{0,19}'
NEXT = {'open': ('in-progress',), 'in-progress': ('resolved',), 'resolved': ('in-progress',)}
LIMITS = {'subject': 120, 'description': 1000, 'note': 1000, 'text': 1000}
FIELDS = {'create': ('subject', 'description'), 'assign': ('assignee',), 'status': ('state',),
          'link': ('related',), 'note': ('note',), 'compose': ('text',), 'send': ('message', 'password')}
GRANTS = {action: 'message' if action in ('compose', 'send') else 'manage' for action in FIELDS}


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
class Case:
    subject: str
    description: str
    state: str = 'open'
    assignee: str = ''
    revision: str = ''
    related: set = field(default_factory=set)
    messages: dict = field(default_factory=dict)
    history: list = field(default_factory=list)


class SupportCases:
    def __init__(self, path):
        self.config = Path(path).resolve(strict=True)
        (self.name, self.journal, self.readers, mode, self.scope, self.operators,
         self.destination) = load_solution(self.config, 'events', 'mode', 'scope', 'operators', 'destination')
        _require(mode == MODE and matches(SCOPE_ID, self.scope) and matches(DESTINATION_ID, self.destination))
        _require(all(_identity(user) for user in self.readers) and isinstance(self.operators, dict) and all(
            user in self.readers and isinstance(grants, list)
            and all(grant in ('manage', 'message') for grant in grants)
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
        for index, event in enumerate(events, 1):
            _require(isinstance(event, dict) and event.keys() == {'scope', 'time', 'actor', 'action', 'outcome', 'data'}
                     and event['scope'] == self.scope and _identity(event['actor'])
                     and isinstance(event['action'], str) and event['action'].startswith('support.')
                     and isinstance(event['data'], dict))
            _instant(event['time'])
            action, _, key = event['action'].removeprefix('support.').partition(':')
            _require(matches(CASE_ID, key))
            self._apply(cases, key, action, event, str(index))
        return events, cases

    @staticmethod
    def _apply(cases, key, action, event, revision):
        data, outcome = event['data'], event['outcome']
        _require(outcome == 'success' or (action == 'delivery' and outcome == 'failed'))
        expected = {'compose': ('text', 'destination'), 'attempt': ('message',), 'delivery': ('message',)}
        fields = expected.get(action, FIELDS.get(action))
        _require(action != 'send' and fields is not None and data.keys() == set(fields)
                 and all(valid_text(value, LIMITS[name]) for name, value in data.items() if name in LIMITS))
        if action == 'create':
            _require(key not in cases and data['subject'].isprintable())
            cases[key] = Case(**data)
        _require(key in cases)
        case = cases[key]
        if action == 'assign':
            _require(_identity(data['assignee']) and data['assignee'] != case.assignee)
            case.assignee = data['assignee']
        elif action == 'status':
            _require(data['state'] in NEXT[case.state])
            case.state = data['state']
        elif action == 'link':
            related = data['related']
            _require(matches(CASE_ID, related) and related in cases and related != key and related not in case.related)
            case.related.add(related)
        elif action == 'compose':
            _require(matches(DESTINATION_ID, data['destination']))
            case.messages[revision] = {**data, 'state': 'draft'}
        elif action in ('attempt', 'delivery'):
            ident = data['message']
            _require(matches(MESSAGE_ID, ident) and ident in case.messages)
            message = case.messages[ident]
            _require(message['state'] != 'accepted')
            if action == 'delivery':
                previous, attempt = case.history[-1]
                _require(previous == 'attempt' and attempt['data'] == data and attempt['actor'] == event['actor'])
            message['state'] = 'accepted' if action == 'delivery' and outcome == 'success' else 'unconfirmed'
        case.history.append((action, event))
        case.revision = revision

    def mutate(self, actor, key, action, revision, data):
        with locked_directory(self.journal.parent):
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
            if action == 'status' and data['state'] not in NEXT[case.state]:
                return 'invalid_transition', key
            if action == 'link' and (data['related'] == key or data['related'] not in cases
                                     or data['related'] in case.related):
                return 'invalid_link', key
            if action == 'compose':
                data = {**data, 'destination': self.destination}

            def record(action, data, outcome='success'):
                event = dict(scope=self.scope, actor=actor, time=datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                             action=f'support.{action}:{key}', data=data, outcome=outcome)
                self._apply(cases, key, action, event, str(len(events) + 1))
                events.append(event)
                write_snapshot(self.journal, events)

            if action == 'send':
                ident = data['message']
                message = case.messages.get(ident)
                if (message is None or message['state'] == 'accepted'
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
