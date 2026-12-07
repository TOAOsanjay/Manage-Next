"""Acknowledge and report synthetic test receipts without forwarding any messages."""

import argparse
import json
import os
import sys
from pathlib import Path
from socketserver import StreamRequestHandler, UnixStreamServer

from auditlog import load_solution, unique_keys
from device_notifications import MESSAGES, TESTS, approved_devices, socket_name


class Receiver(StreamRequestHandler):
    timeout = 3

    def handle(self):
        try:
            raw = self.rfile.readline(512)
            if not raw.endswith(b'\n') or self.rfile.read(1):
                return
            message = json.loads(raw, object_pairs_hook=unique_keys)
            if (not isinstance(message, dict)
                    or message.keys() != {'version', 'kind', 'device', 'language', 'severity'}
                    or type(message['version']) is not int or message['version'] != 1
                    or message['kind'] != 'device-notification-test'
                    or message['device'] != self.server.device
                    or message['language'] not in ('en', 'nl') or message['severity'] not in TESTS):
                return
            print(json.dumps(message), flush=True)
            self.wfile.write(b'OK\n')
        except (OSError, ValueError):
            return


def main():
    lang = 'nl' if os.environ.get('ACCOUNT_PREFERENCES_LANG') == 'nl' else 'en'
    messages = MESSAGES[lang]

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages['receiver_help'] + '\n'

        def error(self, message):
            self.exit(2, self.format_help())

    parser = Parser(allow_abbrev=False)
    parser.add_argument('config', type=Path)
    parser.add_argument('device')
    args = parser.parse_args()
    os.umask(0o077)
    try:
        config = args.config.resolve(strict=True)
        _, preferences, readers, options = load_solution(config, 'preferences', optional=('device_notifications',))
        _, accounts = approved_devices(config, preferences, readers, options)
        if not any(args.device in devices for devices in accounts.values()):
            raise ValueError('Unapproved device')
        endpoint = config.parent / socket_name(args.device)
        with UnixStreamServer(os.fspath(endpoint), Receiver) as server:
            try:
                server.device = args.device
                print(messages['receiver_ready'], flush=True)
                server.serve_forever()
            finally:
                endpoint.unlink(missing_ok=True)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, RuntimeError):
        print(messages['receiver_unavailable'], file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
