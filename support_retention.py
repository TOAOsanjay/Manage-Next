"""Unmounted WSGI adapter for an explicitly authorized, disposable support fixture."""

import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from heapq import nsmallest
from uuid import uuid4

from auditlog import reply, unique_keys
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot
from support_case_register import MESSAGES
from support_cases import CASE_ID, MODE, RETENTION_LIMIT, SOURCE_ERRORS, SupportCases, matches


def _policy(workflow):
    p = workflow.retention
    if (isinstance(p, dict) and p.keys() == {'scope', 'approval', 'days', 'holds'}
            and p['scope'] == workflow.scope and p['approval'] == MODE and type(p['days']) is int
            and p['days'] > 0 and isinstance(p['holds'], list) and all(matches(CASE_ID, k) for k in p['holds'])):
        return p


def _selection(cases, policy, now, limit):
    cutoff = now - policy['days'] * 86400
    holds = set(policy['holds'])

    def eligible():
        for key, case in cases.items():
            if case.state == 'resolved' and key not in holds:
                closed = next(event['time'] for action, event in reversed(case.history) if action == 'status')
                if _instant(closed).timestamp() <= cutoff:
                    yield closed, key

    return [key for _, key in nsmallest(limit, eligible())]


def _outboxes(workflow, destinations):
    paths = []
    for dest in destinations:
        endpoint = workflow.config.parent / (dest + '.sock')
        if endpoint.is_symlink() or endpoint.exists():
            return None
        path = endpoint.with_suffix('.sqlite3')
        if solution_path(path, workflow.config) != path or path == workflow.journal:
            raise ValueError('Unsafe outbox path')
        if path.exists():
            if not path.is_file() or path.stat().st_nlink != 1:
                raise ValueError('Expected a private fixture outbox')
            paths.append((dest, path))
    return paths


def _run(workflow, actor, route, value, now):
    policy = _policy(workflow)
    if not policy:
        return '409 Conflict', 'retention_policy', {}
    events, cases = workflow.load()
    stamp = datetime.fromtimestamp(now, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    policy_id = sha256(json.dumps(policy, sort_keys=True).encode()).hexdigest()
    last = next((e for e in reversed(events) if e['action'].split(':')[0] in
                 ('support.preview', 'support.purge', 'support.purged')), None)

    def record(action, key, data):
        return dict(time=stamp, actor=actor, scope=workflow.scope, outcome='success',
                    action=f'support.{action}:{key}', data=data)

    if route == '/preview':
        if last and last['action'].startswith('support.purge:'):
            return '409 Conflict', 'retention_pending', {}
        ids = _selection(cases, policy, now, value)
        batch = uuid4().hex
        events.append(record('preview', batch, dict(cases=ids, policy=policy_id, days=policy['days'], limit=value)))
        write_snapshot(workflow.journal, events)
        return '200 OK', 'retention_preview', dict(preview=batch, cases=ids, as_of=stamp, days=policy['days'])

    stale = ('409 Conflict', 'retention_confirm', {})
    if not last or last['actor'] != actor or last['action'].split(':')[1] != value:
        return stale
    phase = last['action'].split(':')[0]
    data = last['data']
    ids = data['cases']
    result = ('200 OK', 'retention_applied', dict(cases=ids))
    if phase == 'support.purged':
        return result
    selected = set(ids)
    if selected.intersection(policy['holds']):
        return stale
    if phase == 'support.preview':
        if (events[-1] is not last or policy_id != data['policy'] or _instant(last['time']).timestamp() > now
                or ids != _selection(cases, policy, _instant(last['time']).timestamp(), data['limit'])):
            return stale
        destinations = sorted({workflow.destination} | {msg['destination'] for key in ids
                                                       for msg in cases[key].messages.values()})
    else:
        if selected.intersection(cases):
            raise ValueError('Pending cleanup cannot target a current case')
        destinations = data['destinations']
    paths = _outboxes(workflow, destinations)
    if paths is None:
        return '409 Conflict', 'retention_offline', {}

    if phase == 'support.preview':
        # Revisions and receiver delivery keys use journal positions. Replace in place, not by filtering.
        for i, event in enumerate(events):
            action, key = event['action'].split(':')
            if key in selected and action not in ('support.preview', 'support.purge', 'support.purged'):
                events[i] = record('retired', key, {})
        events.append(record('purge', value, dict(cases=ids, destinations=destinations)))
        write_snapshot(workflow.journal, events)

    # The durable purge record survives a failed SQLite commit or final snapshot. Repeating the
    # same confirmation finishes only this batch, including deliveries whose ACK was lost.
    for dest, path in paths:
        with closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True, timeout=1)) as db, db:
            db.execute("DELETE FROM messages WHERE json_extract(payload,'$.scope') = ? "
                       "AND json_extract(payload,'$.destination') = ? AND json_extract(payload,'$.case') "
                       "IN (SELECT value FROM json_each(?))", (workflow.scope, dest, json.dumps(ids)))
    events.append(record('purged', value, dict(cases=ids)))
    write_snapshot(workflow.journal, events)
    return result


def create_app(config_path, *, clock=time.time):
    """Trust only the gateway's REMOTE_USER. Reload grants and policy inside the case writer lock."""
    journal = SupportCases(config_path).journal

    def application(env, start):
        query = env['QUERY_STRING']
        lang = 'nl' if query == 'lang=nl' else 'en'

        def respond(status, code, fields=None):
            body = json.dumps(dict(message=MESSAGES[lang][code], **(fields or {})), ensure_ascii=False)
            return reply(start, status, body, 'application/json', [('Content-Language', lang)])

        route, actor = env['PATH_INFO'], env.get('REMOTE_USER')
        try:
            with locked_directory(journal.parent):
                workflow = SupportCases(config_path)
                if 'retention' not in workflow.operators.get(actor, ()):
                    return respond('403 Forbidden', 'forbidden')
                if workflow.journal != journal:
                    return respond('503 Service Unavailable', 'unavailable')
                if route not in ('/preview', '/apply'):
                    return respond('404 Not Found', 'not_found')
                if query not in ('', 'lang=en', 'lang=nl'):
                    return respond('400 Bad Request', 'invalid_selection')
                if env['REQUEST_METHOD'] != 'POST':
                    return respond('405 Method Not Allowed', 'invalid_method')
                length = env.get('CONTENT_LENGTH')
                if (env.get('CONTENT_TYPE') != 'application/json' or not matches(r'[1-9][0-9]{0,2}', length)):
                    return respond('400 Bad Request', 'invalid_form')
                raw = env['wsgi.input'].read(int(length))
                try:
                    body = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_keys)
                except (ValueError, RecursionError):
                    return respond('400 Bad Request', 'invalid_form')
                field = 'limit' if route == '/preview' else 'confirm'
                if len(raw) != int(length) or not isinstance(body, dict) or body.keys() != {field}:
                    return respond('400 Bad Request', 'invalid_form')
                value = body[field]
                if ((field == 'limit' and not (type(value) is int and 1 <= value <= RETENTION_LIMIT))
                        or (field == 'confirm' and not matches(CASE_ID, value))):
                    return respond('400 Bad Request', 'invalid_form')
                return respond(*_run(workflow, actor, route, value, int(clock())))
        except (*SOURCE_ERRORS, sqlite3.Error):
            return respond('503 Service Unavailable', 'unavailable')

    return application
