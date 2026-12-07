"""Private solution snapshots for feedback; only the journal is writable."""

import json
from datetime import datetime, timezone
from hashlib import sha256
from re import fullmatch

from auditlog import unique_keys

KEY = r'[a-z0-9][a-z0-9-]{0,63}'
CLASSES = ('problem', 'idea', 'question')
DECISIONS = ('accept', 'defer', 'decline')
ORIGINS = ('member', 'public', 'fixture')


def load(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('Expected a private regular file')
    return json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_keys)


def require(condition):
    if not condition:
        raise ValueError('Invalid feedback source')


def key(value):
    return isinstance(value, str) and fullmatch(KEY, value) is not None


def text(value, limit):
    return (isinstance(value, str) and len(value) <= limit and value.encode('utf-8')
            and value.strip() and all(c.isprintable() or c in '\n\r\t' for c in value))


def digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode('ascii')).hexdigest()


def timestamp(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def event(actor, action, record_id, now, **fields):
    return dict(time=timestamp(now), actor=actor, action=f'feedback.{action}:{record_id}', outcome='success', **fields)


def journal(path):
    events = load(path)
    require(isinstance(events, list))
    records, removed = {}, set()
    for item in events:
        require(isinstance(item, dict) and {'time', 'actor', 'action', 'outcome'} <= item.keys())
        require(isinstance(item['time'], str) and isinstance(item['action'], str) and
                isinstance(item['actor'], str) and item['actor'] and item['outcome'] == 'success')
        instant = datetime.strptime(item['time'], '%Y-%m-%dT%H:%M:%SZ')
        require(instant.isoformat(timespec='seconds') + 'Z' == item['time'])
        action, _, rid = item['action'].partition(':')
        require(key(rid) and rid not in removed)
        if action in ('feedback.' + origin for origin in ORIGINS):
            require(rid not in records)
            if 'message' in item:
                require(text(item['message'], 2000) and (item.get('proposal') == '' or text(item.get('proposal'), 1000))
                        and type(item.get('attachment_redacted')) is bool)
            records[rid] = {'submission': item, 'decision': None, 'link': None, 'version': 1}
        else:
            require(rid in records)
            record = records[rid]
            record['version'] += 1
            if action == 'feedback.decide':
                require(item.get('classification') in CLASSES and item.get('decision') in DECISIONS)
                record.update(decision=item, link=None)
            elif action == 'feedback.link':
                require(record['decision'] and record['decision']['decision'] == 'accept' and
                        isinstance(item.get('proof'), str) and fullmatch(r'[0-9a-f]{64}', item['proof']))
                record['link'] = item['proof']
            else:
                require(action == 'feedback.erase' and is_fixture(record) and 'message' not in record['submission'])
                removed.add(rid)
                del records[rid]
    require(all('message' in r['submission'] for r in records.values()))
    return events, records


def is_fixture(record):
    return record['submission']['action'].startswith('feedback.fixture:')


def erasure_allowed(path, record_id):
    policy = load(path)
    require(isinstance(policy, dict) and policy.keys() == {'synthetic_erasures'} and
            isinstance(policy['synthetic_erasures'], list) and all(key(k) for k in policy['synthetic_erasures']))
    return record_id in policy['synthetic_erasures']


def proof(path, record_id, record):
    """Only an independent, passing attestation for this exact decision can be linked."""
    source = load(path)
    require(isinstance(source, dict))
    item = source.get(record_id)
    if item is None:
        return None
    require(isinstance(item, dict) and key(item.get('reference')) and key(item.get('verifier')) and
            item.get('result') in ('passed', 'failed') and isinstance(item.get('review'), str) and
            fullmatch(r'[0-9a-f]{64}', item['review']))
    decision = record['decision']
    if (decision and decision['decision'] == 'accept' and item['result'] == 'passed' and
            item['verifier'] != decision['actor'] and item['review'] == review_digest(record)):
        return item
    return None


def review_digest(record):
    return digest([record['submission'], record['decision']])
