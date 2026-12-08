"""Acceptance for the verification decision and exception register (#123).

Backend-agnostic through the harness launch seam: the default backend runs
``verification.py``; ``MN_BACKEND=rust python3 tests/harness.py discover -s
tests -p test_verification.py`` runs the isolated Rust addon with these very
same assertions unmodified.
"""

import errno
import hashlib
import json
import os
import pty
import pwd
import secrets
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import harness

ROOT = harness.ROOT
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SECRET = "***" + secrets.token_hex(8)
REGISTERED = "verification.subject.registered"


def future(days=30):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class VerificationRegisterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("workshop", "library"):
            path = self.base / name
            path.mkdir()
            for source in (ROOT / "examples" / name).glob("verification*.json"):
                shutil.copyfile(source, path / source.name)
        self.grant("workshop", review=True)

    def grant(self, solution, *, review=False):
        config = self.base / solution / "verification.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["readers"] = [ACCOUNT]
        data["reviewers"] = {}
        if review:
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(SECRET.encode(), salt=salt, n=2**15, r=8, p=1,
                                    maxmem=64 * 1024**2)
            data["reviewers"][ACCOUNT] = {"salt": salt.hex(), "verifier": digest.hex()}
        config.write_text(json.dumps(data), encoding="utf-8")

    def command(self, solution, lang, *options):
        env = {**os.environ, "VERIFICATION_LANG": lang, "MN_ROOT": str(ROOT)}
        return (harness.block_command("verification",
                                      self.base / solution / "verification.json", *options), env)

    def read_cli(self, solution, *options, lang="en"):
        command, env = self.command(solution, lang, *options)
        return subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, start_new_session=True, timeout=10)

    def change_cli(self, solution, lang, prompts, *options):
        command, env = self.command(solution, lang, *options)
        pid, master = pty.fork()
        if pid == 0:
            os.execve(command[0], command, env)
        output = bytearray()
        deadline = time.monotonic() + 10
        waited = False

        def read():
            self.assertTrue(select.select([master], [], [], max(0, deadline - time.monotonic()))[0],
                            output.decode(errors="replace"))
            try:
                chunk = os.read(master, 8192)
            except OSError as error:
                if error.errno != errno.EIO:
                    raise
                return False
            output.extend(chunk)
            return bool(chunk)

        try:
            for prompt, answer in prompts:
                marker = prompt.encode()
                while marker not in output:
                    self.assertTrue(read(), output.decode(errors="replace"))
                os.write(master, (answer + "\n").encode())
            while read():
                pass
            _, result = os.waitpid(pid, 0)
            waited = True
            return os.waitstatus_to_exitcode(result), output.decode()
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def confirm(self, word="RECORD", secret=SECRET):
        return (("Type RECORD to confirm:", word), ("Review passphrase: ", secret))

    def events(self, solution):
        path = self.base / solution / "verification-events.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_independent_solutions_never_leak_across_the_boundary(self):
        first = self.read_cli("workshop")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Verification decisions — Workshop", first.stdout)
        self.assertIn("Synthetic data only. A recorded verification status is not legal "
                      "certification.", first.stdout)
        self.assertIn("ada-v: Ada Verification (pending, requested 2026-07-01T09:00:00Z)",
                      first.stdout)
        self.assertIn("bob-v: Bob Verification (verified 2026-07-02T10:00:00Z by workshop-lead: "
                      "Synthetic evidence review)", first.stdout)
        self.assertIn("carol-v: Carol Verification (denied 2026-07-07T09:00:00Z by workshop-lead: "
                      "Synthetic evidence missing)", first.stdout)
        # The seeded exception is past its expiry and is shown as expired, not allowed.
        self.assertIn("ada-v: expired 2026-07-10T00:00:00Z (granted 2026-07-03T08:00:00Z by "
                      "workshop-lead: Synthetic interim allowance)", first.stdout)
        self.assertIn("carol-v: revoked 2026-07-06T09:00:00Z by ada-v: Synthetic allowance "
                      "withdrawn (was allowed until 2027-06-01T00:00:00Z)", first.stdout)
        self.assertNotIn("Sam Verification", first.stdout)
        self.assertNotIn("Jip Verification", first.stdout)

        denied = self.read_cli("library")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.assertEqual(denied.stdout, "")

        self.grant("library")
        second = self.read_cli("library", lang="nl")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Verificatiebesluiten — Library", second.stdout)
        self.assertIn("Uitsluitend fictieve gegevens. Een vastgelegde verificatiestatus is "
                      "geen wettelijke certificering.", second.stdout)
        self.assertIn("sam-v: Sam Verification (in behandeling, aangevraagd "
                      "2026-07-03T08:00:00Z)", second.stdout)
        self.assertIn("jip-v: toegestaan tot 2027-01-15T00:00:00Z (verleend "
                      "2026-07-04T09:00:00Z door sam-v: Fictieve interimtoestemming)",
                      second.stdout)
        self.assertNotIn("Ada Verification", second.stdout)
        self.assertNotIn("Carol Verification", second.stdout)

    def test_decisions_need_confirmation_and_fresh_authentication(self):
        refused = self.change_cli("workshop", "en", self.confirm("WRONG")[:1],
                                  "--approve", "ada-v", "--reason", "Synthetic evidence review")
        self.assertEqual(refused[0], 1)
        self.assertIn("Change not confirmed; nothing recorded.", refused[1])
        self.assertEqual(len(self.events("workshop")), 8)

        failed = self.change_cli("workshop", "en",
                                 self.confirm("RECORD", secret="not-the-passphrase"),
                                 "--approve", "ada-v", "--reason", "Synthetic evidence review")
        self.assertEqual(failed[0], 1)
        self.assertIn("Review authentication failed; nothing recorded.", failed[1])
        self.assertEqual(len(self.events("workshop")), 8)

        recorded = self.change_cli("workshop", "en", self.confirm(),
                                   "--approve", "ada-v", "--reason", "Synthetic evidence review")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Approve ada-v (Ada Verification); pending becomes verified.", recorded[1])
        self.assertIn("Change recorded.", recorded[1])
        shown = self.read_cli("workshop")
        self.assertIn("ada-v: Ada Verification (verified", shown.stdout)
        decision = self.events("workshop")[8]
        self.assertEqual(decision["action"], "verification.decision.approved")
        self.assertEqual(decision["subject"], "ada-v")
        self.assertEqual(decision["actor"], ACCOUNT)
        self.assertEqual(decision["reason"], "Synthetic evidence review")
        self.assertEqual(decision["scope"], "synthetic-workshop")
        self.assertEqual(decision["outcome"], "success")

        settled = self.change_cli("workshop", "en", (),
                                  "--approve", "ada-v", "--reason", "Again")
        self.assertEqual(settled[0], 1)
        self.assertIn("Only a pending subject can be decided", settled[1])
        self.assertEqual(len(self.events("workshop")), 9)

    def test_exception_lifecycle_expiry_and_revocation(self):
        verified = self.change_cli("workshop", "en", (),
                                   "--grant-exception", "bob-v", "--expires", future(),
                                   "--reason", "Verified subject")
        self.assertEqual(verified[0], 1)
        self.assertIn("Only a pending subject can be decided or carry a new exception",
                      verified[1])

        past = self.change_cli("workshop", "en", (),
                               "--grant-exception", "ada-v", "--expires",
                               "2026-07-01T00:00:00Z", "--reason", "Backdated")
        self.assertEqual(past[0], 1)
        self.assertIn("The exception expiry must be in the future.", past[1])
        self.assertEqual(len(self.events("workshop")), 8)

        expiry = future(7)
        granted = self.change_cli("workshop", "en", self.confirm(),
                                  "--grant-exception", "ada-v", "--expires", expiry,
                                  "--reason", "Synthetic interim allowance")
        self.assertEqual(granted[0], 0, granted[1])
        self.assertIn(f"Grant ada-v an exception until {expiry}.", granted[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"ada-v: allowed until {expiry}", shown.stdout)
        # The new grant supersedes the expired seeded slot.
        self.assertNotIn("ada-v: expired", shown.stdout)
        grant = self.events("workshop")[8]
        self.assertEqual(grant["action"], "verification.exception.granted")
        self.assertEqual(grant["expires"], expiry)

        overlap = self.change_cli("workshop", "en", (),
                                  "--grant-exception", "ada-v", "--expires", future(9),
                                  "--reason", "Second active exception")
        self.assertEqual(overlap[0], 1)
        self.assertIn("That subject already has an active exception; revoke it first.",
                      overlap[1])

        revoked = self.change_cli("workshop", "en", self.confirm(),
                                  "--revoke-exception", "ada-v",
                                  "--reason", "Synthetic allowance withdrawn")
        self.assertEqual(revoked[0], 0, revoked[1])
        self.assertIn(f"Revoke the exception of ada-v (allowed until {expiry}).", revoked[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"ada-v: revoked", shown.stdout)
        self.assertIn(f"(was allowed until {expiry})", shown.stdout)

        twice = self.change_cli("workshop", "en", (),
                                "--revoke-exception", "ada-v", "--reason", "Revoke again")
        self.assertEqual(twice[0], 1)
        self.assertIn("That subject has no active exception.", twice[1])

    def test_reuse_after_denial_starts_fresh(self):
        reused = self.change_cli("workshop", "en", self.confirm(),
                                 "--register", "carol-v", "Carol Reconsidered",
                                 "--reason", "Synthetic reconsideration")
        self.assertEqual(reused[0], 0, reused[1])
        self.assertIn("Register carol-v (Carol Reconsidered) for verification; the request "
                      "starts pending.", reused[1])
        shown = self.read_cli("workshop")
        self.assertIn("carol-v: Carol Reconsidered (pending, requested", shown.stdout)
        # The fresh request cycle cleared the old revoked exception slot.
        self.assertNotIn("carol-v: revoked", shown.stdout)

        final = self.change_cli("workshop", "en", (),
                                "--register", "bob-v", "Bob Again", "--reason", "Reuse attempt")
        self.assertEqual(final[0], 1)
        self.assertIn("a recorded verification is final", final[1])

        pending = self.change_cli("workshop", "en", (),
                                  "--register", "ada-v", "Ada Twice", "--reason", "Duplicate")
        self.assertEqual(pending[0], 1)
        self.assertIn("That subject already awaits a decision.", pending[1])

        unknown = self.change_cli("workshop", "en", (),
                                  "--deny", "stranger-v", "--reason", "Foreign subject")
        self.assertEqual(unknown[0], 1)
        self.assertIn("No verification subject with that ID in this solution.", unknown[1])

    def test_mutations_require_a_reviewer_grant_in_this_solution(self):
        self.grant("library")
        denied = self.change_cli("library", "en", (),
                                 "--deny", "sam-v", "--reason", "Not a reviewer")
        self.assertEqual(denied[0], 1)
        self.assertIn("Access denied for this solution or action.", denied[1])
        self.assertEqual(len(self.events("library")), 3)

        self.grant("library", review=True)
        recorded = self.change_cli("library", "nl",
                                   (("Typ VASTLEGGEN om te bevestigen:", "VASTLEGGEN"),
                                    ("Beoordelingswachtzin: ", SECRET)),
                                   "--deny", "sam-v", "--reason", "Fictief besluit")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Weiger sam-v (Sam Verification); in behandeling wordt geweigerd.",
                      recorded[1])
        self.assertIn("Wijziging vastgelegd.", recorded[1])
        decision = self.events("library")[3]
        self.assertEqual(decision["action"], "verification.decision.denied")
        self.assertEqual(decision["reason"], "Fictief besluit")

    def test_invalid_arguments_and_corrupt_journal_fail_closed(self):
        for options in (("--approve", "Bad-ID", "--reason", "Bad subject ID"),
                        ("--approve", "ada-v"),
                        ("--reason", "No operation"),
                        ("--grant-exception", "ada-v", "--reason", "Missing expiry"),
                        ("--grant-exception", "ada-v", "--expires", "tomorrow",
                         "--reason", "Bad expiry"),
                        ("--approve", "ada-v", "--expires", future(), "--reason", "Stray expiry"),
                        ("--approve", "ada-v", "--deny", "bob-v", "--reason", "Two operations")):
            with self.subTest(options=options):
                result = self.read_cli("workshop", *options)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Supply exactly one change", result.stderr)

        journal = self.base / "workshop" / "verification-events.json"
        events = json.loads(journal.read_text(encoding="utf-8"))
        events.append({**events[0], "scope": "synthetic-library"})
        journal.write_text(json.dumps(events), encoding="utf-8")
        corrupt = self.read_cli("workshop")
        self.assertEqual(corrupt.returncode, 1)
        self.assertIn("Verification journal could not be read or recorded.", corrupt.stderr)

    def test_conflicting_update_is_refused(self):
        # The plan is made before the ceremony; a journal that grows during the
        # ceremony is a conflicting update and nothing is recorded.
        command, env = self.command("workshop", "en", "--approve", "ada-v",
                                    "--reason", "Synthetic evidence review")
        pid, master = pty.fork()
        if pid == 0:
            os.execve(command[0], command, env)
        output = bytearray()
        deadline = time.monotonic() + 10
        try:
            def read_until(marker):
                while marker not in output:
                    self.assertTrue(select.select([master], [], [],
                                                  max(0, deadline - time.monotonic()))[0],
                                    output.decode(errors="replace"))
                    chunk = os.read(master, 8192)
                    self.assertTrue(chunk, output.decode(errors="replace"))
                    output.extend(chunk)

            read_until(b"Type RECORD to confirm: ")
            os.write(master, b"RECORD\n")
            read_until(b"Review passphrase: ")
            journal = self.base / "workshop" / "verification-events.json"
            events = json.loads(journal.read_text(encoding="utf-8"))
            events.append({"actor": "probe", "reason": "Conflict probe", "action": REGISTERED,
                           "subject": "probe-x", "name": "Probe", "scope": "synthetic-workshop",
                           "outcome": "success", "time": "2026-08-01T00:00:00Z"})
            journal.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
            os.write(master, (SECRET + "\n").encode())
            read_until(b"\n")
            while True:
                try:
                    chunk = os.read(master, 8192)
                except OSError as error:
                    if error.errno == errno.EIO:
                        break
                    raise
                if not chunk:
                    break
                output.extend(chunk)
            _, result = os.waitpid(pid, 0)
            pid = None
            transcript = output.decode()
            self.assertEqual(os.waitstatus_to_exitcode(result), 1)
            self.assertIn("The verification journal changed. Inspect it again before recording.",
                          transcript)
            # Only the probe event landed; the interrupted approval did not.
            self.assertEqual(len(self.events("workshop")), 9)
            shown = self.read_cli("workshop")
            self.assertIn("ada-v: Ada Verification (pending", shown.stdout)
        finally:
            os.close(master)
            if pid is not None:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)


if __name__ == "__main__":
    unittest.main()
