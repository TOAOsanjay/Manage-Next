"""Synthetic incident response, backed by a solution-local audit journal."""

import json
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from re import fullmatch

from auditlog import load_solution, unique_keys
from messaging import deliver_local
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot

MODE = 'synthetic-test-only'
KEY = r'[a-z0-9][a-z0-9-]{0,63}'
LANGUAGES = ('en', 'nl')
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
TRANSITIONS = {'acknowledge': ('open', 'acknowledged'),
               'investigate': ('acknowledged', 'investigating'),
               'resolve': ('investigating', 'resolved')}
GRANTS = dict.fromkeys(('create', 'note', 'flag', 'draft', *TRANSITIONS), 'respond')
GRANTS.update(review='review', send='send')
LIMITS = {'title': 120, 'note': 1000, 'en': 500, 'nl': 500}
FIELDS = {'create': ('id', 'title', 'note'), 'note': ('note',), 'flag': ('note',),
          **dict.fromkeys(TRANSITIONS, ('note',)), 'draft': LANGUAGES,
          'review': ('source',), 'send': ('password',)}


def _key(value):
    return isinstance(value, str) and fullmatch(KEY, value) is not None


def valid_text(value, limit):
    return (isinstance(value, str) and 0 < len(value) <= limit and value.strip()
            and all(c.isprintable() or c in '\n\r\t' for c in value))


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode('ascii')).hexdigest()


def _require(condition):
    if not condition:
        raise ValueError('Invalid incident data')


def _read(path, config):
    _require(solution_path(path, config) == path and path.is_file())
    with path.open(encoding='utf-8') as file:
        return json.load(file, object_pairs_hook=unique_keys)


class IncidentWorkflow:
    def __init__(self, path):
        self.config = Path(path).resolve(strict=True)
        (self.name, self.journal, self.readers, mode, self.scope, self.operators,
         source, self.max_age, parties) = load_solution(
            self.config, 'events', 'mode', 'scope', 'operators', 'audience', 'max_age_hours', 'parties')
        _require(mode == MODE and _key(self.scope) and type(self.max_age) is int and self.max_age > 0)
        _require(all(valid_text(user, 128) and user.isprintable() for user in self.readers))
        _require(isinstance(self.operators, dict) and all(
            user in self.readers and isinstance(grants, list)
            and all(grant in ('respond', 'review', 'send') for grant in grants)
            for user, grants in self.operators.items()))
        self.source = self._path(source)
        _require(isinstance(parties, dict) and all(
            _key(key) and key.startswith('synthetic-') and isinstance(row, dict)
            and row.keys() == {'lang', 'socket'} and row['lang'] in LANGUAGES
            for key, row in parties.items()))
        self.parties = {key: (row['lang'], self._path(row['socket'])) for key, row in parties.items()}
        sockets = {path for _, path in self.parties.values()}
        _require(self.source != self.journal and len(sockets) == len(self.parties)
                 and not sockets.intersection({self.source, self.journal}))

    def _path(self, value):
        _require(valid_text(value, 256) and value.isprintable())
        relative = Path(value)
        _require(not relative.is_absolute() and '..' not in relative.parts)
        path = self.config.parent / relative
        _require(solution_path(path, self.config) == path)
        return path

    def audience(self, incident, now):
        try:
            data = _read(self.source, self.config)
            _require(isinstance(data, dict) and data.keys() == {'mode', 'scope', 'observed_at', 'incidents'}
                     and data['mode'] == MODE and data['scope'] == self.scope
                     and isinstance(data['incidents'], dict))
            observed = _instant(data['observed_at'])
            _require(observed <= now)
            parties = data['incidents'].get(incident)
            _require(isinstance(parties, list) and 0 < len(parties) <= 20
                     and all(_key(key) and key in self.parties for key in parties)
                     and len(set(parties)) == len(parties))
        except SOURCE_ERRORS:
            return 'source_unavailable', None, None
        if (now - observed).total_seconds() > self.max_age * 3600:
            return 'source_stale', data['observed_at'], None
        return 'source_fresh', data['observed_at'], sorted(parties)

    def audience_revision(self, parties):
        return _digest({key: (lang, str(path.relative_to(self.config.parent)))
                        for key in parties for lang, path in (self.parties[key],)})

    def allowed(self, actor, action):
        return GRANTS[action] in self.operators.get(actor, ())

    def load(self):
        events = _read(self.journal, self.config)
        _require(isinstance(events, list))
        records = {}
        for index, event in enumerate(events, 1):
            _require(isinstance(event, dict) and event.keys() == {'scope', 'time', 'actor', 'action', 'outcome', 'data'}
                     and event['scope'] == self.scope and valid_text(event['actor'], 128) and event['actor'].isprintable()
                     and isinstance(event['action'], str) and event['action'].startswith('incidents.')
                     and isinstance(event['data'], dict))
            _instant(event['time'])
            action, _, key = event['action'].removeprefix('incidents.').partition(':')
            _require(_key(key))
            self._apply(records, key, action, event, index)
        return events, records

    def _apply(self, records, key, action, event, index):
        data, outcome = event['data'], event['outcome']
        record = records.get(key)
        _require(outcome == 'success' or (action == 'delivery' and outcome == 'failed'))
        if action == 'create':
            _require(record is None and data.keys() == {'title', 'note'}
                     and all(valid_text(data[field], LIMITS[field]) for field in data))
            record = records[key] = {'title': data['title'], 'state': 'open', 'flagged': False,
                                     'draft': None, 'review': None, 'outcomes': {}, 'history': []}
        else:
            _require(record is not None)
            if action in TRANSITIONS or action in ('note', 'flag'):
                _require(data.keys() == {'note'} and valid_text(data['note'], LIMITS['note']))
                if action in TRANSITIONS:
                    before, after = TRANSITIONS[action]
                    _require(record['state'] == before)
                    record['state'] = after
                elif action == 'flag':
                    _require(not record['flagged'])
                    record['flagged'] = True
            elif action == 'draft':
                _require(record['flagged'] and not record['outcomes'] and data.keys() == set(LANGUAGES)
                         and all(valid_text(data[lang], LIMITS[lang]) for lang in LANGUAGES))
                record.update(draft=data, draft_id=index, review=None)
            elif action == 'review':
                _require(record['draft'] is not None and record['review'] is None
                         and data.keys() == {'source', 'parties'} and isinstance(data['source'], str)
                         and fullmatch('[a-f0-9]{64}', data['source'])
                         and isinstance(data['parties'], list) and 0 < len(data['parties']) <= 20
                         and all(_key(party) and party.startswith('synthetic-') for party in data['parties'])
                         and sorted(set(data['parties'])) == data['parties'])
                record['review'] = data
            elif action in ('attempt', 'delivery'):
                _require(record['review'] is not None and data.keys() == {'party'}
                         and data['party'] in record['review']['parties'])
                party = data['party']
                previous = record['outcomes'].get(party)
                if action == 'attempt':
                    _require(previous != 'accepted')
                    record['outcomes'][party] = 'unconfirmed'
                else:
                    _require(previous == 'unconfirmed' and record['history'][-1][0] == 'attempt'
                             and record['history'][-1][1]['data'] == data)
                    record['outcomes'][party] = 'accepted' if outcome == 'success' else 'unconfirmed'
            else:
                raise ValueError('Unknown incident action')
        record['history'].append((action, event))
        record['revision'] = str(index)

    def _record(self, events, records, actor, key, action, data, now, outcome='success'):
        event = dict(scope=self.scope, actor=actor, time=now.strftime('%Y-%m-%dT%H:%M:%SZ'),
                     action=f'incidents.{action}:{key}', data=data, outcome=outcome)
        self._apply(records, key, action, event, len(events) + 1)
        events.append(event)
        write_snapshot(self.journal, events)

    def mutate(self, actor, key, action, revision, fields, clock):
        with locked_directory(self.journal.parent):
            events, records = self.load()
            record = records.get(key)
            if action == 'create':
                if revision != '0' or record is not None:
                    return 'changed'
                data = {field: fields[field] for field in ('title', 'note')}
            elif record is None or revision != record['revision']:
                return 'changed'
            elif action in ('review', 'send'):
                if record['draft'] is None or (action == 'review') != (record['review'] is None):
                    return 'invalid_transition'
                status, _, parties = self.audience(key, clock())
                if parties is None:
                    return status
                source = self.audience_revision(parties)
                expected = fields['source'] if action == 'review' else record['review']['source']
                if source != expected:
                    return 'audience_changed'
                if action == 'send':
                    return self._send(events, records, actor, key, record, parties, clock)
                data = dict(source=source, parties=parties)
            else:
                if ((action in TRANSITIONS and record['state'] != TRANSITIONS[action][0])
                        or (action == 'flag' and record['flagged'])
                        or (action == 'draft' and (not record['flagged'] or record['outcomes']))):
                    return 'invalid_transition'
                data = fields
            self._record(events, records, actor, key, action, data, clock())
        return None

    def _send(self, events, records, actor, key, record, parties, clock):
        pending = [party for party in parties if record['outcomes'].get(party) != 'accepted']
        if not pending:
            return 'invalid_transition'
        for party in pending:
            lang, path = self.parties[party]
            self._record(events, records, actor, key, 'attempt', {'party': party}, clock())
            message = dict(version=1, kind='incident-notice', scope=self.scope, incident=key, party=party,
                           lang=lang, text=record['draft'][lang], idempotency_key=_digest(
                               [self.scope, key, record['draft_id'], record['review']['source'], party]))
            try:
                _require(solution_path(path, self.config) == path)
                deliver_local(self.config, path.relative_to(self.config.parent), message)
            except SOURCE_ERRORS:
                outcome = 'failed'
            else:
                outcome = 'success'
            self._record(events, records, actor, key, 'delivery', {'party': party}, clock(), outcome=outcome)
        return None


def utc_now():
    return datetime.now(timezone.utc)
