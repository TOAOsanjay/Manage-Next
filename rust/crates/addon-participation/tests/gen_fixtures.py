#!/usr/bin/env python3
"""Generate the cross-language parity fixtures for addon-participation.

Run from the repository root with Python 3 (no packages needed):

    python3 rust/crates/addon-participation/tests/gen_fixtures.py

The Rust tests treat these vectors as the contract: the Python block and the
Rust addon must produce byte-identical capability digests, reminder
idempotency keys, content digests, journal serialisation and scrypt
verifiers. Regenerate after any contract change and commit the result.
"""

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

import participation  # noqa: E402  (the Python reference block)

TOKEN = "ab" * 32
SCOPE = "synthetic-workshop"
PARTICIPANT = "workshop-one"
SUBMISSION = "Synthetic content submission — café · 日本語"
PASSWORD = "***"
SALT = bytes.fromhex("33" * 16)

DESIGN_EVENT = {
    "action": "participation.design.updated",
    "actor": "sanjay",
    "data": {
        "greeting": "Synthetic welcome — café · 日本語",
        "feedback": True,
        "calendar": False,
        "reminder_days": 2,
        "retention_days": 90,
    },
    "scope": SCOPE,
    "outcome": "success",
    "time": "2026-12-08T10:00:00Z",
}


def main():
    verifier = hashlib.scrypt(PASSWORD.encode(), salt=SALT, n=2**15, r=8, p=1,
                              maxmem=64 * 1024**2)
    journal = json.dumps([DESIGN_EVENT], ensure_ascii=False, indent=2) + "\n"
    fixtures = {
        "token_digest": {"token": TOKEN,
                         "digest": participation.token_digest(TOKEN)},
        "reminder_key": {"scope": SCOPE, "participant": PARTICIPANT, "count": 2,
                         "key": participation.reminder_key(SCOPE, PARTICIPANT, 2)},
        "submission_digest": {
            "text": SUBMISSION,
            "digest": hashlib.sha256(SUBMISSION.encode("utf-8")).hexdigest(),
            "size": len(SUBMISSION),
        },
        "scrypt": {"password": PASSWORD, "salt": SALT.hex(), "verifier": verifier.hex()},
        "journal_pretty": {"events": [DESIGN_EVENT], "text": journal},
    }
    target = HERE / "fixtures" / "parity.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(fixtures, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
