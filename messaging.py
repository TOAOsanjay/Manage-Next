"""Send one JSON message to a solution-local Unix receiver and require acknowledgment."""

import json
import os
import socket

from reporting import solution_path


def deliver_local(config, endpoint, message):
    path = solution_path(config.parent / endpoint, config)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(os.fspath(path))
        client.sendall((json.dumps(message) + "\n").encode("utf-8"))
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as response:
            if response.readline(4) != b"OK\n":
                raise ValueError("Receiver did not acknowledge the message")
