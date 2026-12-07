"""Solution-owned invitation schedule, register state, and reminder audit journal."""

import argparse
import fcntl
import json
import os
import pwd
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from re import fullmatch

from auditlog import MESSAGES as COMMON, load_solution, unique_keys
from messaging import deliver_local
from reporting import report_date, solution_path
from snapshot import write_snapshot


MESSAGES = {lang: {**common, **json.loads((Path(__file__).with_name('locales') /
            f'invitations.{lang}.json').read_text(encoding='utf-8'))} for lang, common in COMMON.items()}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
KEY = r'[a-z0-9][a-z0-9-]{0,63}'


def _key(value):
    return isinstance(value, str) and fullmatch(KEY, value) is not None


def _translations(value):
    if (not isinstance(value, dict) or value.keys() != MESSAGES.keys()
            or not all(isinstance(text, str) and text.strip() and text.isprintable() for text in value.values())):
        raise ValueError('Expected English and Dutch labels')
    return value


def _path(config, value):
    if not isinstance(value, str) or not value.strip() or not value.isprintable():
        raise ValueError('Expected a relative solution path')
    path = Path(value)
    if path.is_absolute() or '..' in path.parts:
        raise ValueError('Path must stay within the solution')
    solution_path(config.parent / path, config)
    return config.parent / path


def _load(config, path):
    if solution_path(path, config) != path or not path.is_file():
        raise ValueError('Expected a separate regular file within the solution')
    with path.open(encoding='utf-8') as file:
        return json.load(file, object_pairs_hook=unique_keys)


class InvitationWorkflow:
    def __init__(self, path):
        self.config = Path(path).resolve(strict=True)
        (self.name, self.source, self.readers, operators, self.scheduler_user,
         self.statuses, rules, journal, endpoint) = load_solution(
            self.config, 'invitations', 'operators', 'scheduler_user', 'statuses', 'rules', 'journal', 'delivery')
        if (not isinstance(operators, list)
                or not all(isinstance(u, str) and u.isprintable() and u in self.readers for u in operators)):
            raise ValueError('Operators must be solution readers')
        self.operators = frozenset(operators)
        if (not isinstance(self.scheduler_user, str) or not self.scheduler_user.isprintable()
                or not self.scheduler_user.strip()):
            raise ValueError('Expected a scheduler account')
        if not isinstance(self.statuses, dict) or not self.statuses or not all(map(_key, self.statuses)):
            raise ValueError('Expected solution status codes')
        for label in self.statuses.values():
            _translations(label)
        if not isinstance(rules, dict) or not rules or not all(map(_key, rules)):
            raise ValueError('Expected solution reminder rules')
        for rule in rules.values():
            if (not isinstance(rule, dict) or rule.keys() != {'after_days', 'statuses'}
                    or type(rule['after_days']) is not int or rule['after_days'] < 0
                    or not isinstance(rule['statuses'], list) or not rule['statuses']
                    or not all(_key(status) and status in self.statuses for status in rule['statuses'])):
                raise ValueError('Invalid reminder rule')
        self.rules = rules
        self.journal = _path(self.config, journal)
        self.endpoint = None if endpoint is None else _path(self.config, endpoint)
        paths = [self.source, self.journal] + ([self.endpoint] if self.endpoint is not None else [])
        if len(set(paths)) != len(paths) or any(path != path.resolve() for path in paths):
            raise ValueError('Sources, journal and receiver must have distinct non-aliased paths')

    @contextmanager
    def locked(self):
        # Lock the directory, not the snapshot inode replaced by write_snapshot.
        fd = os.open(self.journal.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def register(self):
        rows = _load(self.config, self.source)
        if rows is None:
            return None
        if not isinstance(rows, dict):
            raise ValueError('Expected an invitation index or null')
        result = []
        for key, row in rows.items():
            if (not _key(key) or not isinstance(row, dict) or row.keys() != {'label', 'status', 'invited_on'}
                    or not _key(row['status']) or row['status'] not in self.statuses):
                raise ValueError('Invalid invitation record')
            invited = report_date(row['invited_on'])
            schedule = {}
            for rule_id, rule in self.rules.items():
                if row['status'] in rule['statuses']:
                    try:
                        schedule[f'{key}/{rule_id}'] = invited + timedelta(days=rule['after_days'])
                    except OverflowError as error:
                        raise ValueError('Reminder date out of range') from error
            result.append((key, _translations(row['label']), row['status'], schedule))
        return result

    def state(self):
        events = _load(self.config, self.journal)
        if not isinstance(events, list):
            raise ValueError('Invalid reminder journal')
        paused, revision, accepted, delivery = False, 0, set(), 'delivery_unmeasured'
        for event in events:
            if (not isinstance(event, dict) or not all(isinstance(event.get(k), str) and event[k].isprintable()
                    for k in ('time', 'actor', 'action', 'outcome')) or not event['actor'].strip()):
                raise ValueError('Invalid reminder audit event')
            instant = datetime.strptime(event['time'], '%Y-%m-%dT%H:%M:%SZ')
            if instant.isoformat(timespec='seconds') + 'Z' != event['time']:
                raise ValueError('Invalid audit timestamp')
            action, _, key = event['action'].partition(':')
            outcome = event['outcome']
            if event['action'] == ('reminders.resume' if paused else 'reminders.pause') and outcome == 'success':
                paused = not paused
                revision += 1
            elif (action == 'reminders.dispatch' and not paused and fullmatch(f'{KEY}/{KEY}', key)
                  and key not in accepted and outcome in ('success', 'failed')):
                if outcome == 'success':
                    accepted.add(key)
                delivery = 'delivery_accepted' if outcome == 'success' else 'delivery_unavailable'
            else:
                raise ValueError('Invalid reminder event sequence')
        return events, paused, revision, accepted, delivery

    def record(self, events, actor, action, outcome):
        events.append({'time': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                       'actor': actor, 'action': action, 'outcome': outcome})
        write_snapshot(self.journal, events)

    def scheduled(self, actor, as_of):
        if actor != self.scheduler_user:
            return 'scheduler_denied', 1
        try:
            # Keep the gate held through receiver acknowledgment and journal persistence.
            with self.locked():
                events, paused, _, accepted, _ = self.state()
                if paused:
                    return 'paused', 0
                rows = self.register()
                if rows is None:
                    return 'source_unmeasured', 1
                if self.endpoint is None:
                    return 'delivery_unconfigured', 0
                jobs = sorted((due, token, key) for key, _, _, schedule in rows
                              for token, due in schedule.items() if token not in accepted and due <= as_of)
                for due, token, key in jobs:
                    message = {'version': 1, 'kind': 'invitation-reminder', 'solution': self.name,
                               'idempotency_key': token, 'invitation': key, 'due_on': due.isoformat()}
                    try:
                        deliver_local(self.config, self.endpoint, message)
                    except SOURCE_ERRORS:
                        self.record(events, actor, f'reminders.dispatch:{token}', 'failed')
                        return 'delivery_unavailable', 1
                    self.record(events, actor, f'reminders.dispatch:{token}', 'success')
                return ('delivery_accepted' if jobs else 'nothing_due'), 0
        except SOURCE_ERRORS:
            return 'sources_unavailable', 1


def run_scheduler(args):
    lang = 'nl' if os.environ.get('INVITATIONS_LANG') == 'nl' else 'en'
    messages = MESSAGES[lang]

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages['scheduler_help'] + '\n'

        def error(self, message):
            self.exit(2, self.format_help())

    parser = Parser(allow_abbrev=False)
    parser.add_argument('config', type=Path)
    parser.add_argument('--as-of')
    options = parser.parse_args(args)
    try:
        as_of = report_date(options.as_of) if options.as_of is not None else datetime.now(timezone.utc).date()
        workflow = InvitationWorkflow(options.config)
    except SOURCE_ERRORS:
        print(messages['scheduler_config'], file=sys.stderr)
        return 2
    key, code = workflow.scheduled(pwd.getpwuid(os.getuid()).pw_name, as_of)
    print(messages[key], file=sys.stderr if code else sys.stdout)
    return code


if __name__ == '__main__':
    sys.exit(run_scheduler(sys.argv[1:]))
