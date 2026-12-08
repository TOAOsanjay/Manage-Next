"""Acceptance for the vulnerability-disclosure custody block (#112).

Backend-agnostic by construction: every launch goes through
``harness.block_command``, so the same file judges the Python block and the
Rust addon (``MN_BACKEND=rust python3 tests/harness.py discover -s tests
-p test_disclosure.py``). Synthetic policy, messages and local test keys
only; scoped grants, typed confirmation plus fresh authentication, and the
separation of desired policy, publication, recipient verification and
protected report handling are the contract under test.
"""

import hashlib
import hmac
import json
import os
import pwd
import re
import secrets
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Formatter

from harness import block_command
from test_risks import pty_exchange


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SCOPES = {"workshop": "synthetic-workshop", "library": "synthetic-library"}
PURPOSES = ("custody", "verification", "artifact")
PLAINTEXT = "Synthetic report: a fictional vulnerable endpoint, no real data."


def seal_data(secret_hex, nonce_hex, plaintext, scope, key_id):
    """The documented synthetic seal format (test-side seeding helper)."""
    dk = hashlib.sha256(bytes.fromhex(secret_hex) + bytes.fromhex(nonce_hex)).digest()
    payload = plaintext.encode("utf-8")
    stream = b""
    counter = 0
    while len(stream) < len(payload):
        stream += hmac.new(dk, b"ctr" + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    ciphertext = bytes(a ^ b for a, b in zip(payload, stream))
    return {"version": 1, "scope": scope, "key_id": key_id, "nonce": nonce_hex,
            "ciphertext": ciphertext.hex(),
            "tag": hmac.new(dk, b"tag" + ciphertext, hashlib.sha256).hexdigest()}


def response_data(scope, recipient, challenge, secret_hex, time_text, *, response=None):
    message = f"{scope}:{recipient}:{challenge}".encode("utf-8")
    return {"version": 1, "scope": scope, "recipient": recipient, "challenge": challenge,
            "response": response or hmac.new(bytes.fromhex(secret_hex), message,
                                             hashlib.sha256).hexdigest(),
            "time": time_text}


def instant(moment):
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


class DisclosureCatalogTest(unittest.TestCase):
    def test_catalog_parity(self):
        catalogs = {lang: json.loads((ROOT / "locales" / f"disclosure.{lang}.json")
                                     .read_text(encoding="utf-8")) for lang in ("en", "nl")}
        english, dutch = catalogs["en"], catalogs["nl"]
        self.assertEqual(english.keys(), dutch.keys())
        placeholders = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                self.assertEqual(placeholders(english[key]), placeholders(dutch[key]))


class DisclosureCustodyTest(unittest.TestCase):
    VALID_DAYS = 7

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.today = datetime.now(timezone.utc).date()
        self.secret = secrets.token_hex(16)
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(self.secret.encode(), salt=salt, n=2**15, r=8, p=1,
                                  maxmem=64 * 1024**2)
        self.credential = {"salt": salt.hex(), "verifier": verifier.hex()}
        self.keys = {}
        for name in ("workshop", "library"):
            folder = self.root / name
            (folder / "disclosure-responses").mkdir(parents=True)
            (folder / "disclosure-reports").mkdir()
            (folder / "disclosure-events.json").write_text("[]\n", encoding="utf-8")
            for purpose in PURPOSES:
                self.write_key(name, purpose)
            self.configure(name)
        self.until = str(self.today + timedelta(days=2))

    # --- fixtures ------------------------------------------------------------

    def write_key(self, solution, purpose, *, expires=None, key_id=None, secret=None):
        data = {"mode": "synthetic-test-only", "scope": SCOPES[solution],
                "key_id": key_id or f"{purpose}-test-key", "purpose": purpose,
                "expires": expires or str(self.today + timedelta(days=30)),
                "secret": secret or secrets.token_bytes(32).hex()}
        path = self.root / solution / f"key-{purpose}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        self.keys[(solution, purpose)] = data
        return data

    def configure(self, solution, **updates):
        config = self.root / solution / "disclosure.json"
        if config.exists():
            base = json.loads(config.read_text(encoding="utf-8"))
        else:
            base = {
                "version": 1, "name": solution.capitalize(), "mode": "synthetic-test-only",
                "scope": SCOPES[solution], "events": "disclosure-events.json",
                "readers": [ACCOUNT], "editors": [], "decryptors": [], "publishers": [],
                "control_owner": ACCOUNT, "credentials": {ACCOUNT: self.credential},
                "keys": {purpose: f"key-{purpose}.json" for purpose in PURPOSES},
                "responses": "disclosure-responses", "reports": "disclosure-reports",
                "artifact": "disclosure-artifact.json", "valid_days": self.VALID_DAYS,
            }
        config.write_text(json.dumps({**base, **updates}), encoding="utf-8")

    def grant_all(self, solution="workshop"):
        self.configure(solution, editors=[ACCOUNT], decryptors=[ACCOUNT], publishers=[ACCOUNT])

    def seal(self, solution, report, plaintext=PLAINTEXT, *, scope=None, key_id=None, nonce=None):
        key = self.keys[(solution, "custody")]
        data = seal_data(key["secret"], nonce or secrets.token_bytes(16).hex(), plaintext,
                         scope if scope is not None else SCOPES[solution],
                         key_id if key_id is not None else key["key_id"])
        path = self.root / solution / "disclosure-reports" / f"{report}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    def respond(self, solution, recipient, challenge, *, time_text=None, response=None):
        key = self.keys[(solution, "verification")]
        data = response_data(SCOPES[solution], recipient, challenge, key["secret"],
                             time_text or instant(datetime.now(timezone.utc)), response=response)
        path = self.root / solution / "disclosure-responses" / f"{recipient}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return path

    # --- launchers -------------------------------------------------------------

    def command(self, solution, lang, options):
        return (block_command("disclosure", self.root / solution / "disclosure.json", *options),
                {**os.environ, "DISCLOSURE_LANG": lang, "MN_ROOT": str(ROOT)})

    def cli(self, solution, *options, lang="en", code=0):
        command, env = self.command(solution, lang, options)
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def terminal(self, options, exchanges, *, code, lang="en", solution="workshop"):
        command, env = self.command(solution, lang, options)
        status, text = pty_exchange(command, env, exchanges, timeout=10)
        self.assertEqual(status, code, text)
        self.assertNotIn(self.secret, text)
        return text

    def prompts(self, word, lang="en"):
        if lang == "nl":
            return [(f"Typ {word}", word), ("Wachtzin: ", self.secret)]
        return [(f"Type {word}", word), ("Passphrase: ", self.secret)]

    def activate(self, solution="workshop", lang="en", days=30):
        return self.terminal(("activate", "--retention-days", str(days),
                              "--decision", "synthetic-custody-1",
                              "--reason", "Synthetic exercise only"),
                             self.prompts("ACTIVEREN" if lang == "nl" else "ACTIVATE", lang),
                             code=0, lang=lang, solution=solution)

    def journal(self, solution="workshop"):
        return self.root / solution / "disclosure-events.json"

    def events(self, solution="workshop"):
        return json.loads(self.journal(solution).read_text(encoding="utf-8"))

    # --- acceptance --------------------------------------------------------------

    def test_scoped_grants_and_cross_solution_refusal(self):
        shown = self.cli("workshop", "show").stdout
        self.assertIn(f"Disclosure custody — Workshop (UTC: {self.today})", shown)
        self.assertIn("Custody not activated. Protected report handling and publication stay closed.",
                      shown)
        self.assertIn("No desired policy recorded.", shown)
        self.assertIn("No published artifact. Saving a desired policy does not publish it.", shown)

        self.configure("library", readers=["different-synthetic-account"])
        denied = self.cli("library", "show", code=1, lang="nl")
        self.assertIn("Geen toegang voor deze oplossing en handeling.", denied.stderr)
        self.assertEqual(denied.stdout, "")

        self.configure("library", readers=[ACCOUNT])
        original = self.journal("library").read_bytes()
        denied = self.cli("library", "policy", "--text", "Niet toegestaan", code=1, lang="nl")
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(self.journal("library").read_bytes(), original)
        denied = self.cli("library", "decrypt", "incident-one", code=1)
        self.assertIn("Access denied for this solution and action.", denied.stderr)

        self.grant_all()
        original = self.journal().read_bytes()
        self.configure("workshop", decryptors=[])
        denied = self.cli("workshop", "decrypt", "incident-one", code=1)
        self.assertIn("Access denied", denied.stderr)
        self.assertEqual(self.journal().read_bytes(), original)
        self.grant_all()
        self.cli("workshop", "verify", "reporter-one")
        self.journal("library").write_bytes(self.journal().read_bytes())
        foreign = self.cli("library", "show", code=1, lang="nl")
        self.assertIn("Het meldingenlogboek van de oplossing is niet beschikbaar", foreign.stderr)
        self.assertEqual(foreign.stdout, "")

    def test_activation_requires_control_owner_confirmation_and_fresh_authentication(self):
        self.grant_all()
        blocked = self.cli("workshop", "renew", "--until", self.until, code=1)
        self.assertIn("Custody is not activated.", blocked.stderr)
        blocked = self.cli("workshop", "decrypt", "incident-one", code=1)
        self.assertIn("Custody is not activated.", blocked.stderr)

        original = self.journal().read_bytes()
        no_tty = self.cli("workshop", "activate", "--retention-days", "30",
                          "--decision", "synthetic-custody-1", "--reason", "Synthetic exercise only",
                          code=1)
        self.assertIn("interactive terminal", no_tty.stderr)
        no = self.terminal(("activate", "--retention-days", "30", "--decision", "synthetic-custody-1",
                            "--reason", "Synthetic exercise only"), [("Type ACTIVATE", "NO")], code=1)
        self.assertIn("Action not confirmed.", no)
        self.assertNotIn("Passphrase:", no)
        wrong = self.terminal(("activate", "--retention-days", "30", "--decision",
                               "synthetic-custody-1", "--reason", "Synthetic exercise only"),
                              [("Type ACTIVATE", "ACTIVATE"), ("Passphrase: ", "wrong")], code=1)
        self.assertIn("Authentication failed.", wrong)
        self.assertEqual(self.journal().read_bytes(), original)
        self.cli("workshop", "activate", "--retention-days", "0", "--decision", "x",
                 "--reason", "y", code=2)
        self.assertEqual(self.journal().read_bytes(), original)

        accepted = self.activate()
        self.assertIn("Proposed custody activation", accepted)
        self.assertIn("Retention: 30 days", accepted)
        self.assertIn("Decision reference: synthetic-custody-1", accepted)
        self.assertIn("Custody activation recorded: retention 30 days.", accepted)
        events = self.events()
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual((event["scope"], event["actor"], event["action"], event["outcome"]),
                         ("synthetic-workshop", ACCOUNT, "disclosure.custody.activated", "success"))
        self.assertEqual(event["data"], {"retention_days": 30, "decision": "synthetic-custody-1",
                                         "reason": "Synthetic exercise only"})
        self.assertNotIn(self.secret, self.journal().read_text(encoding="utf-8"))
        shown = self.cli("workshop", "show").stdout
        self.assertIn("Custody activated:", shown)
        self.assertIn("retention 30 days", shown)

        self.configure("library", editors=[ACCOUNT], decryptors=[ACCOUNT], publishers=[ACCOUNT])
        dutch = self.activate("library", lang="nl", days=14)
        self.assertIn("Voorgestelde activering van bewaring", dutch)
        self.assertIn("Bewaringsactivering vastgelegd: bewaartermijn 14 dagen.", dutch)

    def test_desired_policy_stays_separate_from_publication(self):
        self.grant_all()
        self.activate()
        saved = self.cli("workshop", "policy", "--text", "Synthetic disclosure policy v1").stdout
        self.assertIn("Desired policy saved. Saving does not publish it.", saved)
        shown = self.cli("workshop", "show").stdout
        self.assertIn("Desired policy — saved", shown)
        self.assertIn("Synthetic disclosure policy v1", shown)
        self.assertIn("No published artifact. Saving a desired policy does not publish it.", shown)
        unread = self.cli("workshop", "read", code=1)
        self.assertIn("No published artifact", unread.stderr)
        self.assertEqual(unread.stdout.count("Publication evidence verified"), 0)
        self.cli("workshop", "policy", "--text", "Synthetic disclosure policy v1", code=1)
        self.cli("workshop", "policy", "--text", "", code=2)

        for bad in (str(self.today - timedelta(days=1)), str(self.today + timedelta(days=30))):
            rejected = self.cli("workshop", "renew", "--until", bad, code=2)
            self.assertNotIn("Proposed publication", rejected.stdout)
        self.cli("workshop", "renew", code=2)

        published = self.terminal(("renew", "--until", self.until),
                                  self.prompts("PUBLICEREN", "nl"), code=0, lang="nl")
        self.assertIn("Voorgestelde publicatie tot en met", published)
        self.assertIn("Synthetic disclosure policy v1", published)
        self.assertIn(f"Gepubliceerd artefact vernieuwd tot en met {self.until} (UTC).", published)
        read = self.cli("workshop", "read").stdout
        self.assertIn("Publication evidence verified: published", read)
        self.assertIn(f"valid through {self.until} (inclusive, UTC).", read)
        self.assertIn("Synthetic disclosure policy v1", read)
        artifact = json.loads((self.root / "workshop" / "disclosure-artifact.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual(sorted(artifact), ["key_id", "policy", "published", "scope",
                                            "signature", "until", "version"])
        self.assertIn("The published artifact matches the desired policy.",
                      self.cli("workshop", "show").stdout)

        self.cli("workshop", "policy", "--text", "Synthetic disclosure policy v2")
        read = self.cli("workshop", "read").stdout
        self.assertIn("Synthetic disclosure policy v1", read)
        self.assertNotIn("policy v2", read)
        self.assertIn("The published artifact differs from the desired policy.",
                      self.cli("workshop", "show").stdout)
        self.terminal(("renew", "--until", str(self.today + timedelta(days=3))),
                      self.prompts("PUBLISH"), code=0)
        self.assertIn("Synthetic disclosure policy v2", self.cli("workshop", "read").stdout)

        stale = self.cli("workshop", "--as-of", str(self.today + timedelta(days=4)), "read", code=1)
        self.assertIn("Publication evidence stale", stale.stderr)

        artifact_path = self.root / "workshop" / "disclosure-artifact.json"
        data = json.loads(artifact_path.read_text(encoding="utf-8"))
        data["policy"] = "Tampered policy text"
        artifact_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        tampered = self.cli("workshop", "read", code=1)
        self.assertIn("Publication evidence invalid: the signed artifact failed verification.",
                      tampered.stderr)
        self.assertIn("Publication evidence invalid", self.cli("workshop", "show").stdout)

        rejected = self.cli("workshop", "--as-of", str(self.today), "policy", "--text", "Later",
                            code=2)
        self.assertIn("Invalid disclosure custody arguments.", rejected.stderr)

    def test_recipient_verification_evidence_states(self):
        self.grant_all()
        initiated = self.cli("workshop", "verify", "reporter-one").stdout
        match = re.search(r"Verification challenge for reporter-one: ([0-9a-f]{32})", initiated)
        self.assertIsNotNone(match, initiated)
        challenge = match.group(1)
        self.assertIn("Expected response file:", initiated)
        self.assertIn("Recipient verification initiated: reporter-one.", initiated)
        event = self.events()[-1]
        self.assertEqual(event["action"], "disclosure.verification.initiated")
        self.assertEqual(event["data"], {"recipient": "reporter-one", "challenge": challenge})
        self.cli("workshop", "verify", "REPORTER", code=2)

        self.assertIn("reporter-one: verification response missing.",
                      self.cli("workshop", "show").stdout)
        self.respond("workshop", "reporter-one", challenge, response="00" * 32)
        self.assertIn("reporter-one: verification failed (the response does not match the open challenge).",
                      self.cli("workshop", "show").stdout)
        responded = instant(datetime.now(timezone.utc))
        self.respond("workshop", "reporter-one", challenge, time_text=responded)
        shown = self.cli("workshop", "show").stdout
        self.assertIn(f"reporter-one: recipient verified (response {responded}).", shown)
        self.assertIn("verification key verification-test-key: expires", shown)
        dutch = self.cli("workshop", "show", lang="nl").stdout
        self.assertIn(f"reporter-one: ontvanger geverifieerd (reactie {responded}).", dutch)

        old = instant(datetime.now(timezone.utc) - timedelta(days=self.VALID_DAYS + 1))
        self.respond("workshop", "reporter-one", challenge, time_text=old)
        self.assertIn(f"reporter-one: verification stale (response {old} is older than "
                      f"{self.VALID_DAYS} days).", self.cli("workshop", "show").stdout)

        self.respond("workshop", "reporter-one", challenge)
        reinited = self.cli("workshop", "verify", "reporter-one").stdout
        new_challenge = re.search(r"reporter-one: ([0-9a-f]{32})", reinited).group(1)
        self.assertNotEqual(new_challenge, challenge)
        self.assertIn("reporter-one: verification failed", self.cli("workshop", "show").stdout)

        self.write_key("workshop", "verification", expires=str(self.today - timedelta(days=1)))
        self.assertIn("reporter-one: the verification key expired on",
                      self.cli("workshop", "show").stdout)
        (self.root / "workshop" / "key-verification.json").unlink()
        self.assertIn("The verification key is unavailable. Check the key file.",
                      self.cli("workshop", "show").stdout)

    def test_protected_report_custody_key_expiry_and_failed_verification(self):
        self.grant_all()
        self.activate()
        self.seal("workshop", "incident-one")
        original = self.journal().read_bytes()
        no_tty = self.cli("workshop", "decrypt", "incident-one", code=1)
        self.assertIn("interactive terminal", no_tty.stderr)
        not_confirmed = self.terminal(("decrypt", "incident-one"), [("Type DECRYPT", "NO")], code=1)
        self.assertIn("Action not confirmed.", not_confirmed)
        self.assertEqual(self.journal().read_bytes(), original)

        opened = self.terminal(("decrypt", "incident-one"), self.prompts("DECRYPT"), code=0)
        self.assertIn("Protected report: incident-one", opened)
        self.assertIn("Custody key: custody-test-key (expires", opened)
        self.assertIn(PLAINTEXT, opened)
        self.assertIn("Protected report decrypted: incident-one. Its content is not recorded.",
                      opened)
        events = self.events()
        self.assertEqual(events[-1]["action"], "disclosure.report.decrypted")
        self.assertEqual(events[-1]["data"], {"report": "incident-one"})
        journal_text = self.journal().read_text(encoding="utf-8")
        self.assertNotIn(PLAINTEXT, journal_text)
        self.assertNotIn(self.secret, journal_text)
        self.assertIn("incident-one: decrypted", self.cli("workshop", "show").stdout)

        self.cli("workshop", "decrypt", "incident-two", code=1)
        tampered = self.seal("workshop", "incident-two")
        data = json.loads(tampered.read_text(encoding="utf-8"))
        data["ciphertext"] = ("ff" if data["ciphertext"][:2] != "ff" else "00") + data["ciphertext"][2:]
        tampered.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        refused = self.cli("workshop", "decrypt", "incident-two", code=1)
        self.assertIn("The protected report failed verification. It was not decrypted.",
                      refused.stderr)
        self.assertNotIn(PLAINTEXT, refused.stdout)
        self.seal("workshop", "incident-three", scope="synthetic-library")
        self.assertIn("failed verification",
                      self.cli("workshop", "decrypt", "incident-three", code=1).stderr)
        self.seal("workshop", "incident-four", key_id="rotated-away-key")
        self.assertIn("failed verification",
                      self.cli("workshop", "decrypt", "incident-four", code=1).stderr)

        custody_secret = self.keys[("workshop", "custody")]["secret"]
        self.write_key("workshop", "custody", expires=str(self.today - timedelta(days=1)),
                       secret=custody_secret)
        expired = self.cli("workshop", "decrypt", "incident-one", code=1)
        self.assertIn(f"The custody key expired on {self.today - timedelta(days=1)}.", expired.stderr)
        shown = self.cli("workshop", "show").stdout
        self.assertIn("custody key custody-test-key: expired on", shown)
        self.write_key("workshop", "custody", secret=custody_secret)

        dutch = self.terminal(("decrypt", "incident-one"), self.prompts("ONTSLEUTELEN", "nl"),
                              code=0, lang="nl")
        self.assertIn(PLAINTEXT, dutch)
        self.assertIn("Beschermd rapport ontsleuteld: incident-one. De inhoud is niet vastgelegd.",
                      dutch)

    def test_conflict_and_unavailable_journal(self):
        self.grant_all()
        self.activate()
        self.cli("workshop", "policy", "--text", "Synthetic disclosure policy v1")
        self.seal("workshop", "incident-one")

        def update_during_prompt():
            self.cli("workshop", "policy", "--text", "Updated during the prompt")
            return self.secret

        stale = self.terminal(("decrypt", "incident-one"),
                              [("Type DECRYPT", "DECRYPT"), ("Passphrase: ", update_during_prompt)],
                              code=1)
        self.assertIn("The disclosure journal changed.", stale)
        self.assertNotIn(PLAINTEXT, stale)

        self.journal().unlink()
        missing = self.cli("workshop", "show", code=1)
        self.assertIn("The solution's disclosure journal is unavailable.", missing.stderr)
        self.journal().write_text("{not json", encoding="utf-8")
        self.cli("workshop", "show", code=1)
        self.journal().write_text("[]\n", encoding="utf-8")
        reset = self.cli("workshop", "show").stdout
        self.assertIn("Custody not activated.", reset)


if __name__ == "__main__":
    unittest.main()
