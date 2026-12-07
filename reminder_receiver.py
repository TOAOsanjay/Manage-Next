"""Accept synthetic reminders into a local SQLite outbox; never send to recipients."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from socketserver import StreamRequestHandler, UnixStreamServer

from auditlog import unique_keys
from invitations import InvitationWorkflow, MESSAGES, SOURCE_ERRORS


def _store(database, message):
    with closing(sqlite3.connect(database)) as connection, connection:
        connection.execute('CREATE TABLE IF NOT EXISTS reminders (key TEXT PRIMARY KEY, message TEXT NOT NULL)')
        connection.execute('INSERT INTO reminders VALUES (?, ?) ON CONFLICT(key) DO NOTHING',
                           (message['idempotency_key'], json.dumps(message)))


class Receiver(StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            raw = self.rfile.readline(8192)
            if not raw.endswith(b'\n'):
                return
            message = json.loads(raw, object_pairs_hook=unique_keys)
            if (not isinstance(message, dict) or message.get('version') != 1
                    or message.get('kind') != 'invitation-reminder'
                    or not isinstance(message.get('idempotency_key'), str) or not message['idempotency_key']):
                return
            _store(self.server.database, message)
            self.wfile.write(b'OK\n')
        except (OSError, ValueError, sqlite3.Error):
            # Missing acknowledgment makes this handoff retryable with the same key.
            return


def main():
    lang = 'nl' if os.environ.get('INVITATIONS_LANG') == 'nl' else 'en'
    messages = MESSAGES[lang]

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages['receiver_help'] + '\n'

        def error(self, message):
            self.exit(2, self.format_help())

    parser = Parser(allow_abbrev=False)
    parser.add_argument('config', type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        workflow = InvitationWorkflow(args.config)
        endpoint = workflow.endpoint
        if endpoint is None:
            print(messages['delivery_unconfigured'], file=sys.stderr)
            return 2
        database = endpoint.with_name(endpoint.name + '.sqlite3')
        if database.resolve() != database or database in (workflow.config, workflow.source, workflow.journal):
            raise ValueError('Receiver database must be separate from solution inputs')
        with UnixStreamServer(os.fspath(endpoint), Receiver) as server:
            server.database = database
            try:
                print(messages['receiver_ready'], flush=True)
                server.serve_forever()
            finally:
                endpoint.unlink(missing_ok=True)
    except KeyboardInterrupt:
        return 0
    except SOURCE_ERRORS:
        print(messages['receiver_unavailable'], file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
