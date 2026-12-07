"""Confirm and freshly authenticate a solution-local terminal decision."""

import getpass
import sys
import warnings
from hashlib import scrypt
from hmac import compare_digest


def valid_verifier(credential):
    if not isinstance(credential, dict) or credential.keys() != {"salt", "verifier"}:
        return False
    return all(isinstance(value, str) and len(value) == length and
               all(char in "0123456789abcdef" for char in value)
               for value, length in ((credential["salt"], 32), (credential["verifier"], 128)))


def confirm_and_authenticate(messages, credential):
    try:
        with open("/dev/tty", encoding="utf-8") as terminal:
            print(messages["confirm_prompt"], end=" ", file=sys.stderr, flush=True)
            if terminal.readline(256).rstrip("\r\n") != messages["confirm_word"]:
                return "not_confirmed"
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            secret = getpass.getpass(messages["password"])
    except (OSError, EOFError, KeyboardInterrupt, UnicodeError, getpass.GetPassWarning):
        return "terminal_required"
    if not secret or len(secret) > 1024:
        return "auth_failed"
    try:
        secret_bytes = secret.encode("utf-8")
    except UnicodeError:
        return "auth_failed"
    actual = scrypt(secret_bytes, salt=bytes.fromhex(credential["salt"]), n=2**15, r=8, p=1,
                    maxmem=64 * 1024**2)
    return None if compare_digest(actual, bytes.fromhex(credential["verifier"])) else "auth_failed"
