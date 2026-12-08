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
SECRET = "***" + secrets.token_hex(8)


class MembershipRegisterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("workshop", "library"):
            path = self.base / name
            path.mkdir()
            for source in (ROOT / "examples" / name).glob("membership*.json"):
                shutil.copyfile(source, path / source.name)
        self.grant("workshop", review=True)

    def grant(self, solution, *, review=False):
        config = self.base / solution / "memberships.json"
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
        return ([sys.executable, str(ROOT / "memberships.py"),
                 str(self.base / solution / "memberships.json"), *options],
                {**os.environ, "MEMBERSHIPS_LANG": lang})

    def read_cli(self, solution, *options, lang="en"):
        command, env = self.command(solution, lang, *options)
        return subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, start_new_session=True, timeout=4)

    def change_cli(self, solution, lang, prompts, *options):
        command, env = self.command(solution, lang, *options)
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

    def confirm(self, word="RECORD", secret=SECRET):
        return (("Type RECORD to confirm:", word), ("Review passphrase: ", secret))

    def events(self, solution):
        path = self.base / solution / "membership-events.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_independent_solutions_never_leak_across_the_boundary(self):
        first = self.read_cli("workshop")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Membership register — Workshop", first.stdout)
        self.assertIn("ada-w: Ada Workshop (administrator, joined 2026-07-01T09:00:00Z)",
                      first.stdout)
        self.assertIn("museum-link: ada-w — Example Museum (partner, since", first.stdout)
        self.assertIn("Synthetic data only.", first.stdout)
        self.assertNotIn("Sam Library", first.stdout)
        self.assertNotIn("Example Library Trust", first.stdout)

        denied = self.read_cli("library")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.assertEqual(denied.stdout, "")

        self.grant("library")
        second = self.read_cli("library", lang="nl")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Lidmaatschapsregister — Library", second.stdout)
        self.assertIn("sam-l: Sam Library (administrator, lid sinds 2026-07-03T08:00:00Z)",
                      second.stdout)
        self.assertIn("trust-link: sam-l — Example Library Trust (community, sinds", second.stdout)
        self.assertIn("Uitsluitend fictieve gegevens.", second.stdout)
        self.assertNotIn("Ada Workshop", second.stdout)
        self.assertNotIn("Example Museum", second.stdout)

    def test_role_change_needs_confirmation_and_fresh_authentication(self):
        refused = self.change_cli("workshop", "en", self.confirm("WRONG")[:1],
                                  "--set-role", "ada-w", "viewer", "--reason", "Synthetic rotation")
        self.assertEqual(refused[0], 1)
        self.assertIn("Change not confirmed; nothing recorded.", refused[1])
        self.assertEqual(len(self.events("workshop")), 3)

        failed = self.change_cli("workshop", "en", self.confirm("RECORD", secret="not-the-passphrase"),
                                 "--set-role", "ada-w", "viewer", "--reason", "Synthetic rotation")
        self.assertEqual(failed[0], 1)
        self.assertIn("Review authentication failed; nothing recorded.", failed[1])
        self.assertEqual(len(self.events("workshop")), 3)

        recorded = self.change_cli("workshop", "en", self.confirm(),
                                   "--set-role", "ada-w", "viewer", "--reason", "Synthetic rotation")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Change the role of ada-w from administrator to viewer.", recorded[1])
        self.assertIn("Change recorded.", recorded[1])
        shown = self.read_cli("workshop")
        self.assertIn("ada-w: Ada Workshop (viewer,", shown.stdout)
        change = self.events("workshop")[3]
        self.assertEqual(change["action"], "memberships.member.role")
        self.assertEqual(change["previous"], "administrator")
        self.assertEqual(change["role"], "viewer")
        self.assertEqual(change["actor"], ACCOUNT)
        self.assertEqual(change["reason"], "Synthetic rotation")

        unchanged = self.change_cli("workshop", "en", (),
                                    "--set-role", "ada-w", "viewer", "--reason", "Again")
        self.assertEqual(unchanged[0], 1)
        self.assertIn("That change would not alter the register.", unchanged[1])
        self.assertEqual(len(self.events("workshop")), 4)

    def test_removal_ends_relationships_and_reuse_starts_fresh(self):
        linked = self.change_cli("workshop", "en", self.confirm("RECORD"),
                                 "--link", "bench-link", "bob-w", "Example Bench School", "client",
                                 "--reason", "Synthetic client link")
        self.assertEqual(linked[0], 0, linked[1])
        self.assertIn("Link bob-w to Example Bench School as client (relationship bench-link).",
                      linked[1])

        removed = self.change_cli("workshop", "en", self.confirm("RECORD"),
                                  "--remove-member", "bob-w", "--reason", "Synthetic offboarding")
        self.assertEqual(removed[0], 0, removed[1])
        self.assertIn("Remove member bob-w; active relationships ending: 1.", removed[1])
        shown = self.read_cli("workshop")
        self.assertIn("bob-w: Bob Workshop (removed", shown.stdout)
        self.assertIn("Synthetic offboarding", shown.stdout)
        self.assertIn("bench-link: bob-w — Example Bench School (client, ended", shown.stdout)

        reused = self.change_cli("workshop", "nl",
                                 (("Typ VASTLEGGEN om te bevestigen:", "VASTLEGGEN"),
                                  ("Beoordelingswachtzin: ", SECRET)),
                                 "--add", "bob-w", "Bob Reused", "viewer",
                                 "--reason", "Fictief hergebruik")
        self.assertEqual(reused[0], 0, reused[1])
        self.assertIn("Voeg lid bob-w (Bob Reused) toe met rol viewer.", reused[1])
        self.assertIn("Wijziging vastgelegd.", reused[1])
        after = self.read_cli("workshop")
        self.assertIn("bob-w: Bob Reused (viewer,", after.stdout)
        self.assertNotIn("editor", after.stdout.split("Relationships")[0].split("bob-w")[1])
        self.assertNotIn("Removed members", after.stdout)
        self.assertIn("bench-link: bob-w — Example Bench School (client, ended", after.stdout)
        actions = [event["action"] for event in self.events("workshop")]
        self.assertEqual(actions, ["memberships.member.added", "memberships.member.added",
                                   "memberships.relationship.linked",
                                   "memberships.relationship.linked",
                                   "memberships.member.removed",
                                   "memberships.relationship.ended",
                                   "memberships.member.added"])

        duplicate = self.change_cli("workshop", "en", (),
                                    "--link", "bench-link", "bob-w", "Example Bench School",
                                    "client", "--reason", "Reuse attempt")
        self.assertEqual(duplicate[0], 1)
        self.assertIn("That relationship ID is already used", duplicate[1])

    def test_mutations_require_a_reviewer_grant_in_this_solution(self):
        self.grant("library")
        denied = self.change_cli("library", "en", (),
                                 "--set-role", "sam-l", "viewer", "--reason", "Not a reviewer")
        self.assertEqual(denied[0], 1)
        self.assertIn("Access denied for this solution or action.", denied[1])
        self.assertEqual(len(self.events("library")), 3)

        unknown = self.change_cli("workshop", "en", (),
                                  "--set-role", "ada-l", "viewer", "--reason", "Foreign member")
        self.assertEqual(unknown[0], 1)
        self.assertIn("No active member with that ID in this solution.", unknown[1])

    def test_invalid_arguments_and_corrupt_journal_fail_closed(self):
        for options in (("--set-role", "ada-w", "owner", "--reason", "Bad role"),
                        ("--link", "x", "ada-w", "Org", "vendor", "--reason", "Bad kind"),
                        ("--set-role", "ada-w", "viewer"),
                        ("--reason", "No operation"),
                        ("--remove-member", "bob-w", "--set-role", "ada-w", "viewer",
                         "--reason", "Two operations")):
            with self.subTest(options=options):
                result = self.read_cli("workshop", *options)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Supply exactly one change", result.stderr)

        journal = self.base / "workshop" / "membership-events.json"
        events = json.loads(journal.read_text(encoding="utf-8"))
        events.append({**events[0], "scope": "synthetic-library"})
        journal.write_text(json.dumps(events), encoding="utf-8")
        corrupt = self.read_cli("workshop")
        self.assertEqual(corrupt.returncode, 1)
        self.assertIn("Membership journal could not be read or recorded.", corrupt.stderr)


if __name__ == "__main__":
    unittest.main()
