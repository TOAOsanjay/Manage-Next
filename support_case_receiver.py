"""Store acknowledged synthetic support messages in a private local outbox."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from socketserver import StreamRequestHandler, UnixStreamServer

from auditlog import unique_keys
from reporting import solution_path
from support_case_register import MESSAGES
from support_cases import CASE_ID, LIMITS, SOURCE_ERRORS, SupportCases, matches, valid_text


class Receiver(StreamRequestHandler):
    timeout = 3

    def handle(self):
        workflow = self.server.workflow
        try:
            raw = self.rfile.readline(16384)
            if not raw.endswith(b'\n'):
                return
            message = json.loads(raw, object_pairs_hook=unique_keys)
            if (not isinstance(message, dict) or message.keys() != {
                    'version', 'kind', 'scope', 'case', 'destination', 'text', 'idempotency_key'}
                    or type(message['version']) is not int or message['version'] != 1
                    or message['kind'] != 'support-message' or message['scope'] != workflow.scope
                    or message['destination'] != workflow.destination or not matches(CASE_ID, message['case'])
                    or not matches('[a-f0-9]{64}', message['idempotency_key'])
                    or not valid_text(message['text'], LIMITS['text'])
                    or solution_path(workflow.outbox, workflow.config) != workflow.outbox):
                return
            key, payload = message['idempotency_key'], json.dumps(message, sort_keys=True)
            with closing(sqlite3.connect(workflow.outbox)) as db, db:
                db.execute('CREATE TABLE IF NOT EXISTS messages (key TEXT PRIMARY KEY, payload TEXT NOT NULL)')
                db.execute('INSERT INTO messages VALUES (?, ?) ON CONFLICT(key) DO NOTHING', (key, payload))
                stored, = db.execute('SELECT payload FROM messages WHERE key = ?', (key,)).fetchone()
                if stored != payload:
                    return
            self.wfile.write(b'OK\n')
        except (*SOURCE_ERRORS, sqlite3.Error):
            # No acknowledgment: the register may retry the same message identifier.
            return


def main():
    lang = os.environ.get('SUPPORT_CASES_LANG', 'en')
    if lang not in MESSAGES:
        print(*(m['cli_language'] for m in MESSAGES.values()), sep='\n', file=sys.stderr)
        return 2
    m = MESSAGES[lang]

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return m['receiver_help'] + '\n'

        def error(self, message):
            self.exit(2, self.format_help())

    parser = Parser(allow_abbrev=False)
    parser.add_argument('config')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        workflow = SupportCases(args.config)
        with UnixStreamServer(os.fspath(workflow.endpoint), Receiver) as server:
            server.workflow = workflow
            try:
                print(m['receiver_ready'], flush=True)
                server.serve_forever()
            finally:
                workflow.endpoint.unlink(missing_ok=True)
    except KeyboardInterrupt:
        return 0
    except SOURCE_ERRORS:
        print(m['receiver_unavailable'], file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
