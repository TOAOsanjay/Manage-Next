"""Accept synthetic incident notices into a private SQLite outbox, with no onward send."""

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from re import fullmatch
from socketserver import StreamRequestHandler, UnixStreamServer

from auditlog import unique_keys
from incident_register import MESSAGES
from incidents import KEY, LIMITS, SOURCE_ERRORS, IncidentWorkflow, valid_text


class Receiver(StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            raw = self.rfile.readline(8192)
            if not raw.endswith(b'\n'):
                return
            message = json.loads(raw, object_pairs_hook=unique_keys)
            scope, party, lang = self.server.recipient
            if (not isinstance(message, dict) or message.keys() != {
                    'version', 'kind', 'scope', 'incident', 'party', 'lang', 'text', 'idempotency_key'}
                    or type(message['version']) is not int or message['version'] != 1
                    or message['kind'] != 'incident-notice'
                    or (message['scope'], message['party'], message['lang']) != (scope, party, lang)
                    or not isinstance(message['incident'], str) or not fullmatch(KEY, message['incident'])
                    or not isinstance(message['idempotency_key'], str)
                    or not fullmatch('[a-f0-9]{64}', message['idempotency_key'])
                    or not valid_text(message['text'], LIMITS[lang])):
                return
            key, payload = message['idempotency_key'], json.dumps(message, sort_keys=True)
            if self.server.database.resolve() != self.server.database:
                return
            with closing(sqlite3.connect(self.server.database)) as connection, connection:
                connection.execute('CREATE TABLE IF NOT EXISTS notices (key TEXT PRIMARY KEY, message TEXT NOT NULL)')
                connection.execute('INSERT INTO notices VALUES (?, ?) ON CONFLICT(key) DO NOTHING', (key, payload))
                stored, = connection.execute('SELECT message FROM notices WHERE key = ?', (key,)).fetchone()
                if stored != payload:
                    return
            self.wfile.write(b'OK\n')
        except (OSError, ValueError, RuntimeError, sqlite3.Error):
            # Missing acknowledgment leaves the same idempotency key retryable.
            return


def main():
    m = MESSAGES['nl' if os.environ.get('INCIDENTS_LANG') == 'nl' else 'en']

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return m['receiver_help'] + '\n'

        def error(self, message):
            self.exit(2, self.format_help())

    parser = Parser(allow_abbrev=False)
    parser.add_argument('config', type=Path)
    parser.add_argument('party')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        workflow = IncidentWorkflow(args.config)
        lang, endpoint = workflow.parties[args.party]
        database = endpoint.with_name(endpoint.name + '.sqlite3')
        if database.resolve() != database or database in {workflow.config, workflow.journal, workflow.source,
                                                          *(path for _, path in workflow.parties.values())}:
            raise ValueError('Outbox must be separate from solution inputs and endpoints')
        with UnixStreamServer(os.fspath(endpoint), Receiver) as server:
            server.recipient = (workflow.scope, args.party, lang)
            server.database = database
            try:
                print(m['receiver_ready'], flush=True)
                server.serve_forever()
            finally:
                endpoint.unlink(missing_ok=True)
    except KeyboardInterrupt:
        return 0
    except (*SOURCE_ERRORS, KeyError):
        print(m['receiver_unavailable'], file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
