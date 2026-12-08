import errno
import hashlib
import json
import os
import pty
import pwd
import secrets
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name


def pty_exchange(command, env, exchanges, *, timeout=5):
    """Answer prompts in a real PTY and return (exit code, full transcript)."""
    pid, master = pty.fork()
    if pid == 0:
        os.execve(command[0], command, env)
    deadline = time.monotonic() + timeout
    output = bytearray()
    waited = False

    def read():
        if not select.select([master], [], [], max(0, deadline - time.monotonic()))[0]:
            raise AssertionError(output.decode(errors="replace"))
        try:
            chunk = os.read(master, 8192)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            return False
        output.extend(chunk)
        return bool(chunk)

    try:
        for prompt, answer in exchanges:
            marker = prompt.encode()
            while marker not in output:
                if not read():
                    raise AssertionError(output.decode(errors="replace"))
            if callable(answer):
                answer = answer()
            os.write(master, (answer + "\n").encode())
        while read():
            pass
        _, status = os.waitpid(pid, 0)
        waited = True
        return os.waitstatus_to_exitcode(status), output.decode()
    finally:
        os.close(master)
        if not waited:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            os.waitpid(pid, 0)


class RiskRegisterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("workshop", "library"):
            folder = self.root / name
            folder.mkdir()
            for source in (ROOT / "examples" / name).glob("risk*.json"):
                shutil.copyfile(source, folder / source.name)
        self.secret = secrets.token_hex(16)
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(self.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        self.credential = {"salt": salt.hex(), "verifier": verifier.hex()}
        self.configure("workshop", readers=[ACCOUNT], editors=[ACCOUNT], acceptors={ACCOUNT: self.credential})
        self.today = datetime.now(timezone.utc).date()
        self.until = str(self.today + timedelta(days=3))
        self.first_review = str(self.today + timedelta(days=2))
        self.next_review = str(self.today + timedelta(days=9))
        self.accept = ("accept", "delivery", "--until", self.until, "--decision", "synthetic-decision-1",
                       "--reason", "Synthetic exercise only")

    def configure(self, solution, **updates):
        config = self.root / solution / "risks.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        config.write_text(json.dumps({**data, **updates}), encoding="utf-8")

    def command(self, solution, lang, options):
        return ([sys.executable, str(ROOT / "risks.py"), str(self.root / solution / "risks.json"), *options],
                {**os.environ, "RISKS_LANG": lang})

    def cli(self, solution, *options, lang="en", code=0):
        command, env = self.command(solution, lang, options)
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                start_new_session=True, timeout=4)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def terminal(self, options, exchanges, *, code, lang="en", solution="workshop"):
        command, env = self.command(solution, lang, options)
        status, text = pty_exchange(command, env, exchanges)
        self.assertEqual(status, code, text)
        self.assertNotIn(self.secret, text)
        return text

    def journal(self, solution="workshop"):
        return self.root / solution / "risk-events.json"

    def test_scoped_read_and_action_grants_with_configured_links(self):
        workshop = self.cli("workshop", "show", "delivery").stdout
        self.assertIn("Risk register — Workshop", workshop)
        self.assertIn("No owner decision recorded", workshop)
        self.assertIn("https://workshop.example.invalid/observations/delivery-trial", workshop)
        self.assertNotIn("library.example.invalid", workshop)

        self.configure("library", readers=["different-synthetic-account"])
        denied = self.cli("library", "show", "delivery", code=1, lang="nl")
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(denied.stdout, "")
        self.configure("library", readers=[ACCOUNT], editors=[ACCOUNT])
        original = self.journal("library").read_bytes()
        denied = self.cli("library", *self.accept, code=1, lang="nl")
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(denied.stdout, "")
        self.assertEqual(self.journal("library").read_bytes(), original)
        library = self.cli("library", "show", "delivery", lang="nl").stdout
        self.assertIn("Risicoregister — Library", library)
        self.assertIn("Geen besluit van de risicoverantwoordelijke vastgelegd", library)
        self.assertIn("https://library.example.invalid/oefenverslagen/levering", library)
        self.assertNotIn("workshop.example.invalid", library)

        self.configure("library", editors=[], acceptors={ACCOUNT: self.credential})
        denied = self.cli("library", "update", "delivery", "--title", "Niet toegestaan", code=1, lang="nl")
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(self.journal("library").read_bytes(), original)
        shutil.copyfile(self.journal("workshop"), self.journal("library"))
        foreign = self.cli("library", "show", "delivery", code=1, lang="nl")
        self.assertIn("risicologboek van de oplossing is niet beschikbaar", foreign.stderr)
        self.assertEqual(foreign.stdout, "")

    def test_register_update_and_distinguish_missing_and_unavailable_evidence(self):
        self.cli("workshop", "add", "packing", "--title", "Packing exercise", "--description", "Fictional delay",
                 "--level", "medium", "--review-on", self.first_review, "--link", "observations:not-present")
        read = self.cli("workshop", "show", "packing").stdout
        self.assertIn("Packing exercise | Risk level: Medium | No owner decision recorded", read)
        self.assertIn("Description: Fictional delay", read)
        self.assertIn("observations:not-present: evidence reference not found in the source", read)
        self.cli("workshop", "update", "packing", "--link", "observations:delivery-trial")
        self.assertIn("Packing exercise", self.cli("workshop", "list").stdout)
        source = self.root / "workshop" / "risk-evidence.json"
        source.unlink()
        read = self.cli("workshop", "show", "packing").stdout
        self.assertIn("observations:delivery-trial: evidence source unavailable", read)
        self.assertIn("No owner decision recorded", read)
        self.assertIn(f"Next review: {self.first_review}", read)
        self.assertNotIn("not found in the source", read)
        foreign = self.root / "library" / source.name
        shutil.copyfile(foreign, source)
        read = self.cli("workshop", "show", "packing").stdout
        self.assertIn("evidence source unavailable", read)
        self.assertNotIn("library.example.invalid", read)
        source.unlink()
        source.symlink_to(foreign)
        self.assertIn("evidence source unavailable", self.cli("workshop", "show", "packing").stdout)
        rejected = self.cli("workshop", "update", "packing", "--link", "oefenverslagen:levering", code=2)
        self.assertIn("not configured for this solution", rejected.stderr)
        self.cli("workshop", "update", "packing", "--clear-links")
        self.assertIn("No evidence links configured", self.cli("workshop", "show", "packing").stdout)

    def test_acceptance_needs_explicit_confirmation_and_fresh_authentication(self):
        original = self.journal().read_bytes()
        no_tty = self.cli("workshop", *self.accept, code=1)
        self.assertIn("interactive terminal", no_tty.stderr)
        no = self.terminal(self.accept, [("Type ACCEPT", "NO")], code=1)
        self.assertIn("Acceptance not confirmed", no)
        self.assertNotIn("Acceptance passphrase:", no)
        wrong = self.terminal(self.accept, [("Type ACCEPT", "ACCEPT"), ("Acceptance passphrase:", "wrong")], code=1)
        self.assertIn("Acceptance authentication failed", wrong)
        self.assertEqual(self.journal().read_bytes(), original)

        prompts = [("Type ACCEPT", "ACCEPT"), ("Acceptance passphrase:", self.secret)]
        accepted = self.terminal(self.accept, prompts, code=0)
        self.assertIn(f"Proposed acceptance through {self.until}", accepted)
        self.assertIn("Owner decision reference: synthetic-decision-1", accepted)
        self.assertIn("Temporary risk acceptance recorded: delivery", accepted)
        original = self.journal().read_bytes()
        second_attempt = self.cli("workshop", *self.accept, code=1)
        self.assertIn("interactive terminal", second_attempt.stderr)
        self.assertEqual(self.journal().read_bytes(), original)
        events = json.loads(original)
        event = events[-1]
        self.assertEqual((event["scope"], event["actor"], event["action"], event["outcome"], event["risk"]),
                         ("synthetic-workshop", ACCOUNT, "risks.acceptance.recorded", "success", "delivery"))
        self.assertEqual(event["data"], {"until": self.until, "decision": "synthetic-decision-1",
                                         "reason": "Synthetic exercise only"})
        self.assertNotIn(self.secret, original.decode())

    def test_review_dates_expiry_and_dutch_actions_are_independent(self):
        self.cli("workshop", "reassess", "delivery", "--level", "high", "--review-on", self.first_review,
                 "--reason", "Oefenrisico opnieuw beoordeeld", lang="nl")
        accepted = self.terminal(self.accept, [("Typ ACCEPTEREN", "ACCEPTEREN"),
                                 ("Acceptatiewachtzin:", self.secret)], lang="nl", code=0)
        self.assertIn("Voorgestelde acceptatie tot en met", accepted)
        self.assertIn("Tijdelijke risicoacceptatie vastgelegd", accepted)
        boundary = self.cli("workshop", "--as-of", self.until, "show", "delivery", lang="nl").stdout
        self.assertIn("Risiconiveau: Hoog | Tijdelijk geaccepteerd", boundary)
        self.assertIn(f"Herbeoordeling te laat sinds de geplande datum: {self.first_review}", boundary)
        self.assertIn("Laatste herbeoordeling:", boundary)
        self.assertIn("Oefenrisico opnieuw beoordeeld", boundary)
        (self.root / "workshop" / "risk-evidence.json").unlink()
        expired = self.cli("workshop", "--as-of", str(self.today + timedelta(days=4)), "show", "delivery",
                           lang="nl").stdout
        self.assertIn("Acceptatie verlopen", expired)
        self.assertIn("bewijsbron niet beschikbaar", expired)
        self.assertIn(f"tot en met {self.until}", expired)
        self.assertNotIn("Geen besluit van de risicoverantwoordelijke", expired)
        self.cli("workshop", "reassess", "delivery", "--level", "low", "--review-on", self.next_review,
                 "--reason", "Tweede fictieve herbeoordeling", lang="nl")
        after = self.cli("workshop", "show", "delivery", lang="nl").stdout
        self.assertIn("Risiconiveau: Laag | Acceptatie geldt niet meer na een wijziging", after)
        self.assertIn(f"Volgende herbeoordeling: {self.next_review}", after)
        self.assertIn("synthetic-decision-1", after)
        history = json.loads(self.journal().read_text(encoding="utf-8"))
        reviews = [event for event in history if event["action"] == "risks.reassessed"]
        self.assertEqual([event["data"]["review_on"] for event in reviews], [self.first_review, self.next_review])
        self.assertTrue(all(event["actor"] == ACCOUNT and event["outcome"] == "success" for event in reviews))

    def test_reject_out_of_window_and_stale_preview(self):
        args = list(self.accept)
        for date in (str(self.today - timedelta(days=1)), str(self.today + timedelta(days=14)), "invalid-date"):
            args[3] = date
            self.assertNotIn("Proposed acceptance", self.cli("workshop", *args, code=2).stdout)
        self.cli("workshop", "--as-of", self.until, *self.accept, code=2)
        self.cli("workshop", "accept", "delivery", "--until", self.until, "--reason", "No owner decision", code=2)

        def update_during_preview():
            self.cli("workshop", "update", "delivery", "--title", "Updated during preview")
            return self.secret

        stale = self.terminal(self.accept, [("Type ACCEPT", "ACCEPT"),
                              ("Acceptance passphrase:", update_during_preview)], code=1)
        self.assertIn("The risk register changed", stale)
        detail = self.cli("workshop", "show", "delivery").stdout
        self.assertIn("Updated during preview", detail)
        self.assertIn("No owner decision recorded", detail)
        self.assertNotIn("synthetic-decision-1", detail)


if __name__ == "__main__":
    unittest.main()
