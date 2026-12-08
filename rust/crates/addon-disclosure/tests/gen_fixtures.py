#!/usr/bin/env python3
"""Generate the cross-language parity fixtures for addon-disclosure.

Run from the repository root with Python 3 (no packages needed):

    python3 rust/crates/addon-disclosure/tests/gen_fixtures.py

The Rust tests treat these vectors as the contract: the Python block and the
Rust addon must produce byte-identical crypto, canonical payloads, journal
serialisation and scrypt verifiers. Regenerate after any contract change and
commit the result.
"""

import hashlib
import hmac
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

import disclosure  # noqa: E402  (the Python reference block)

SECRET = bytes.fromhex("11" * 32)
NONCE = bytes.fromhex("22" * 16)
PLAINTEXT = "Synthetic report: a fictional vulnerable endpoint, no real data."
SCOPE = "synthetic-workshop"
RECIPIENT = "reporter-one"
CHALLENGE = "ab" * 16
PASSWORD = "***"
SALT = bytes.fromhex("33" * 16)
POLICY = "Synthetic disclosure policy v1 — café · 日本語"
PUBLISHED = "2026-12-08T10:00:00Z"
UNTIL = "2026-12-10"
KEY_ID = "artifact-test-key"

EVENT = {
    "action": "disclosure.policy.updated",
    "actor": "sanjay",
    "data": {"text": POLICY},
    "scope": SCOPE,
    "outcome": "success",
    "time": PUBLISHED,
}


def main():
    dk = disclosure._derive(SECRET, NONCE)
    ciphertext = bytes(
        a ^ b for a, b in zip(PLAINTEXT.encode("utf-8"), disclosure._keystream(dk, len(PLAINTEXT)))
    )
    seal = disclosure.seal_report(SECRET, NONCE, PLAINTEXT)
    assert seal["ciphertext"] == ciphertext.hex()
    payload = disclosure.artifact_payload(SCOPE, KEY_ID, POLICY, PUBLISHED, UNTIL)
    verifier = hashlib.scrypt(PASSWORD.encode(), salt=SALT, n=2**15, r=8, p=1,
                              maxmem=64 * 1024**2)
    journal = json.dumps([EVENT], ensure_ascii=False, indent=2) + "\n"
    fixtures = {
        "hmac": {"key": "key", "message": "message",
                 "digest": hmac.new(b"key", b"message", hashlib.sha256).hexdigest()},
        "seal": {
            "secret": SECRET.hex(),
            "nonce": NONCE.hex(),
            "plaintext": PLAINTEXT,
            "ciphertext": ciphertext.hex(),
            "tag": seal["tag"],
        },
        "verification_response": {
            "secret": SECRET.hex(), "scope": SCOPE, "recipient": RECIPIENT,
            "challenge": CHALLENGE,
            "response": disclosure.verification_response(SECRET, SCOPE, RECIPIENT, CHALLENGE),
        },
        "artifact": {
            "secret": SECRET.hex(), "scope": SCOPE, "key_id": KEY_ID, "policy": POLICY,
            "published": PUBLISHED, "until": UNTIL,
            "payload": payload.decode("utf-8"),
            "signature": disclosure.artifact_signature(SECRET, payload),
        },
        "scrypt": {"password": PASSWORD, "salt": SALT.hex(), "verifier": verifier.hex()},
        "journal_pretty": {"events": [EVENT], "text": journal},
    }
    target = HERE / "fixtures" / "parity.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(fixtures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
