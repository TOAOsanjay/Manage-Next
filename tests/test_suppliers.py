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
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name


class SupplierRegisterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("workshop", "library"):
            path = self.base / name
            path.mkdir()
            for source in (ROOT / "examples" / name).glob("supplier*.json"):
                shutil.copyfile(source, path / source.name)
        self.secret = secrets.token_hex(16)
        self.grant("workshop", review=True)

    def grant(self, solution, *, review=False):
        config = self.base / solution / "suppliers.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["readers"] = [ACCOUNT]
        if review:
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(self.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
            data["reviewers"] = {ACCOUNT: {"salt": salt.hex(), "verifier": digest.hex()}}
        config.write_text(json.dumps(data), encoding="utf-8")

    def command(self, solution, lang, *options):
        return ([sys.executable, str(ROOT / "suppliers.py"), str(self.base / solution / "suppliers.json"), *options],
                {**os.environ, "SUPPLIERS_LANG": lang})

    def read_cli(self, solution, *options, lang="en"):
        command, env = self.command(solution, lang, *options)
        return subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              start_new_session=True, timeout=4)

    def review_cli(self, solution, kind, status, reason, prompts, *, lang="en"):
        command, env = self.command(solution, lang, "--review", "practice-supplier", kind, status, "--reason", reason)
        pid, master = pty.fork()
        if pid == 0:
            os.execve(command[0], command, env)
        output = bytearray()
        deadline = time.monotonic() + 5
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

    def test_expiry_and_cost_evidence_across_independent_solutions(self):
        first = self.read_cli("workshop", "--as-of", "2026-07-07")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Contract expired: 2026-07-06", first.stdout)
        self.assertIn("practice-supplier", first.stdout)
        self.assertIn("quarterly-parts: 0 EUR", first.stdout)
        self.assertIn("quarterly-bench: not measured", first.stdout)
        self.assertIn("delivery: Practice parts arrive late", first.stdout)
        self.assertNotIn("Example Library Supplies", first.stdout)
        boundary = self.read_cli("workshop", "--as-of", "2026-07-06")
        self.assertEqual(boundary.returncode, 0, boundary.stderr)
        self.assertIn("Contract expires: 2026-07-06 (inclusive)", boundary.stdout)
        self.assertNotIn("Contract expired", boundary.stdout)

        denied = self.read_cli("library", lang="nl")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(denied.stdout, "")
        self.grant("library")
        second = self.read_cli("library", "--as-of", "2026-07-07", lang="nl")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Leveranciersregister — Library", second.stdout)
        self.assertIn("quarterly-parts: 2351 USD", second.stdout)
        self.assertIn("delivery: Practice book covers arrive late", second.stdout)
        self.assertIn("geen juridische goedkeuring", second.stdout)
        self.assertNotIn("Example Workshop Parts", second.stdout)

    def test_unavailable_evidence_never_uses_another_solution_or_fabricates_amounts(self):
        first, second = (self.base / name for name in ("workshop", "library"))
        (first / "supplier-costs.json").unlink()
        shutil.copyfile(second / "supplier-risks.json", first / "supplier-risks.json")
        unavailable = self.read_cli("workshop")
        self.assertEqual(unavailable.returncode, 0, unavailable.stderr)
        self.assertIn("delivery: unavailable", unavailable.stdout)
        self.assertIn("quarterly-parts: measurement source unavailable", unavailable.stdout)
        self.assertNotIn("not measured", unavailable.stdout)
        self.assertNotIn("book covers", unavailable.stdout)

        (first / "supplier-costs.json").symlink_to(second / "supplier-costs.json")
        foreign = self.read_cli("workshop")
        self.assertEqual(foreign.returncode, 0, foreign.stderr)
        self.assertIn("quarterly-parts: measurement source unavailable", foreign.stdout)
        self.assertNotIn("2351", foreign.stdout)
        shutil.copyfile(second / "supplier-register.json", first / "supplier-register.json")
        denied = self.read_cli("workshop")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Supplier register unavailable", denied.stderr)
        self.assertEqual(denied.stdout, "")

    def test_review_needs_permission_confirmation_and_fresh_terminal_authentication(self):
        options = ("--review", "practice-supplier", "contract", "reviewed", "--reason", "Synthetic terms checked")
        self.grant("library")
        denied = self.read_cli("library", *options)
        self.assertIn("Access denied", denied.stderr)
        self.assertEqual(denied.returncode, 1)
        self.assertEqual(denied.stdout, "")

        no_terminal = self.read_cli("workshop", *options)
        self.assertIn("interactive terminal", no_terminal.stderr)
        self.assertEqual(no_terminal.returncode, 1)
        reason = "Synthetic terms checked"
        code, declined = self.review_cli("workshop", "contract", "reviewed", reason, [("Type RECORD", "NO")])
        self.assertEqual(code, 1, declined)
        self.assertIn("Decision not confirmed", declined)
        self.assertNotIn("Review passphrase:", declined)
        code, wrong = self.review_cli("workshop", "contract", "reviewed", reason,
                                      [("Type RECORD", "RECORD"), ("Review passphrase:", "wrong passphrase")])
        self.assertEqual(code, 1, wrong)
        self.assertIn("Review authentication failed", wrong)
        journal = self.base / "workshop" / "supplier-review-events.json"
        self.assertFalse(journal.exists())
        self.assertFalse((self.base / "library" / journal.name).exists())

        code, accepted = self.review_cli("workshop", "contract", "reviewed", reason,
                                         [("Type RECORD", "RECORD"), ("Review passphrase:", self.secret)])
        self.assertEqual(code, 0, accepted)
        self.assertIn("Review decision recorded", accepted)
        self.assertNotIn(self.secret, accepted)
        duplicate = self.read_cli("workshop", *options)
        self.assertIn("already recorded", duplicate.stderr)
        self.assertEqual(duplicate.returncode, 1)
        read = self.read_cli("workshop", "--as-of", "2026-07-07")
        self.assertEqual(read.returncode, 0, read.stderr)
        self.assertIn("Contract workshop-parts-v1: Reviewed", read.stdout)
        self.assertIn("Contract expired", read.stdout)
        self.assertIn("workshop-processing-v1: Review pending", read.stdout)
        self.assertIn(reason, read.stdout)

        dutch_prompts = [("Typ VASTLEGGEN", "VASTLEGGEN"), ("Beoordelingswachtzin:", "wrong passphrase")]
        code, rejected = self.review_cli("workshop", "processing", "follow-up", "Fictieve opvolging",
                                         dutch_prompts, lang="nl")
        self.assertEqual(code, 1, rejected)
        self.assertIn("Verificatie voor beoordeling mislukt", rejected)
        dutch_prompts[-1] = ("Beoordelingswachtzin:", self.secret)
        code, accepted = self.review_cli("workshop", "processing", "follow-up", "Fictieve opvolging",
                                         dutch_prompts, lang="nl")
        self.assertEqual(code, 0, accepted)
        self.assertIn("Beoordelingsbesluit vastgelegd", accepted)
        self.assertNotIn(self.secret, accepted)
        dutch = self.read_cli("workshop", lang="nl")
        self.assertEqual(dutch.returncode, 0, dutch.stderr)
        self.assertIn("Verwerkersovereenkomst workshop-processing-v1: Opvolging vereist", dutch.stdout)
        events = json.loads(journal.read_text(encoding="utf-8"))
        self.assertEqual([(event["scope"], event["supplier"], event["kind"], event["status"], event["reason"],
                           event["actor"], event["action"], event["outcome"]) for event in events],
                         [("synthetic-workshop", "practice-supplier", "contract", "reviewed", reason,
                           ACCOUNT, "suppliers.review.recorded", "success"),
                          ("synthetic-workshop", "practice-supplier", "processing", "follow-up", "Fictieve opvolging",
                           ACCOUNT, "suppliers.review.recorded", "success")])

        shutil.copyfile(journal, self.base / "library" / journal.name)
        foreign = self.read_cli("library")
        self.assertEqual(foreign.returncode, 1)
        self.assertIn("Review history could not be read", foreign.stderr)
        self.assertEqual(foreign.stdout, "")
        register = self.base / "workshop" / "supplier-register.json"
        data = json.loads(register.read_text(encoding="utf-8"))
        data["records"]["practice-supplier"]["expires"] = "2028-07-06"
        register.write_text(json.dumps(data), encoding="utf-8")
        changed = self.read_cli("workshop")
        self.assertEqual(changed.returncode, 0, changed.stderr)
        self.assertIn("Contract workshop-parts-v1: Review pending", changed.stdout)
        self.assertIn("workshop-processing-v1: Follow-up required", changed.stdout)
        self.assertNotIn(reason, changed.stdout)


if __name__ == "__main__":
    unittest.main()
