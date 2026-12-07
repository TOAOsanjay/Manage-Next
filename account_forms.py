"""Bounded forms and revision-bound tokens for authenticated account pages."""

import hmac
import json
from re import fullmatch
from secrets import token_bytes
from urllib.parse import parse_qs


def account_csrf():
    secret = token_bytes(32)

    def token(user, revision):
        return hmac.digest(secret, json.dumps([user, revision]).encode('ascii'), 'sha256').hex()

    def valid(user, revision, submitted):
        return (fullmatch('[a-f0-9]{64}', revision) is not None
                and fullmatch('[a-f0-9]{64}', submitted) is not None
                and hmac.compare_digest(submitted, token(user, revision)))

    return token, valid


def read_form(env, required, optional=(), *, max_bytes=2048):
    if env.get('CONTENT_TYPE', '').split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
        raise ValueError('Expected form data')
    size = int(env.get('CONTENT_LENGTH') or 0)
    if not 0 < size <= max_bytes:
        raise ValueError('Invalid form length')
    raw = env['wsgi.input'].read(size)
    if len(raw) != size:
        raise ValueError('Incomplete form data')
    allowed = required.union(optional)
    fields = parse_qs(raw.decode('ascii'), keep_blank_values=True, strict_parsing=True,
                      errors='strict', max_num_fields=len(allowed))
    if not required <= fields.keys() <= allowed or any(len(values) != 1 for values in fields.values()):
        raise ValueError('Invalid form fields')
    return {name: values[0] for name, values in fields.items()}
