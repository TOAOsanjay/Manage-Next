"""Acceptance for the protected partner content intake workspace (#136).

Backend-agnostic through the harness launch seam: the block is Rust-native,
so ``harness.block_command`` launches the isolated addon binary
``mn-partner-intake`` on every backend selection. Synthetic organizations,
a local device pairing adapter and a local content-addressed storage
adapter only; no live upload, partner contact or external service.
"""

import errno
import hashlib
import json
import os
import pty
import pwd
import re
import secrets
import select
import shutil
import subprocess
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Formatter

import harness

ROOT = harness.ROOT
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SECRET = "***" + secrets.token_hex(8)
PAIRED = "partner.device.paired"
SUBMITTED = "partner.intake.submitted"
ISSUED = "partner.link.issued"

# The synthetic contents and their content-addressed item IDs.
def digest_of(content):
    return hashlib.sha256(content.encode()).hexdigest()


def item_of(content):
    return "item-" + digest_of(content)[:12]


D1 = digest_of("Synthetic-01")
ITEM1 = "item-" + D1[:12]
TOKEN_PERS = "synthetic-capability-token-0001"
TOKEN_BOEKEN = "synthetic-capability-token-0002"


def future(days=30):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class PartnerIntakeTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("workshop", "library"):
            source = ROOT / "examples" / name
            path = self.base / name
            path.mkdir()
            for file in source.glob("partner-intake*.json"):
                shutil.copyfile(file, path / file.name)
            storage = source / "partner-intake-storage"
            if storage.is_dir():
                shutil.copytree(storage, path / "partner-intake-storage")
        self.grant("workshop", operator=True)

    def grant(self, solution, *, operator=False):
        config = self.base / solution / "partner-intake.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["readers"] = [ACCOUNT]
        data["operators"] = {}
        if operator:
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(SECRET.encode(), salt=salt, n=2**15, r=8, p=1,
                                    maxmem=64 * 1024**2)
            data["operators"][ACCOUNT] = {"salt": salt.hex(), "verifier": digest.hex()}
        config.write_text(json.dumps(data), encoding="utf-8")

    def command(self, solution, lang, *options):
        env = {**os.environ, "PARTNER_INTAKE_LANG": lang, "MN_ROOT": str(ROOT)}
        return (harness.block_command("partner_intake",
                                      self.base / solution / "partner-intake.json", *options), env)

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
        deadline = time.monotonic() + 20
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
        return (("Type RECORD to confirm:", word), ("Operator passphrase: ", secret))

    def events(self, solution):
        path = self.base / solution / "partner-intake-events.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def append_event(self, solution, event):
        path = self.base / solution / "partner-intake-events.json"
        events = json.loads(path.read_text(encoding="utf-8"))
        events.append(event)
        path.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")

    def content(self, name, text):
        path = self.base / name
        path.write_bytes(text.encode())
        return str(path)

    def storage(self, solution):
        return self.base / solution / "partner-intake-storage"

    def issue(self, solution, lang, link, org, source, expires, uses=None):
        """Issue a link through the ceremony and return (result, token)."""
        options = ["--issue-link", link, org, source, "--expires", expires]
        if uses is not None:
            options += ["--uses", str(uses)]
        options += ["--reason", "Synthetic intake window"]
        result = self.change_cli(solution, lang, self.confirm(), *options)
        match = re.search(r"shown exactly once\): ([0-9a-f]{32})", result[1])
        return result, (match.group(1) if match else None)

    # -- scope and grants -------------------------------------------------

    def test_independent_solutions_never_leak_across_the_boundary(self):
        first = self.read_cli("workshop")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Partner intake — Workshop", first.stdout)
        self.assertIn("Synthetic data only. No live upload, partner contact or destination "
                      "dispatch happens here.", first.stdout)
        self.assertIn("cam-ada: paired 2026-07-01T09:00:00Z for foto-vrienden by workshop-lead",
                      first.stdout)
        self.assertIn("cam-bob: revoked 2026-07-06T09:00:00Z by workshop-lead: Synthetic device "
                      "retired (was paired for beeld-gilde)", first.stdout)
        self.assertIn("link-studio: foto-vrienden/studio expired 2026-07-10T00:00:00Z (issued "
                      "2026-07-02T09:00:00Z by workshop-lead)", first.stdout)
        self.assertIn("link-pers: beeld-gilde/pers active until 2027-06-01T00:00:00Z (uses 1/2, "
                      "issued 2026-07-02T09:05:00Z by workshop-lead)", first.stdout)
        self.assertIn(f"{ITEM1}: beeld-gilde/pers via link-pers — processed "
                      f"2026-07-05T09:00:00Z (digest {D1}, 12 bytes)", first.stdout)
        self.assertIn("foto-vrienden: 0 of 3 items stored", first.stdout)
        self.assertIn("beeld-gilde: 1 of 2 items stored", first.stdout)
        self.assertNotIn("toon-toestel", first.stdout)
        self.assertNotIn("lees-club", first.stdout)

        denied = self.read_cli("library")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.assertEqual(denied.stdout, "")

        self.grant("library")
        second = self.read_cli("library", lang="nl")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Partnerinname — Library", second.stdout)
        self.assertIn("Uitsluitend fictieve gegevens. Hier gebeurt geen echte upload, geen "
                      "partnercontact en geen verzending naar een bestemming.", second.stdout)
        self.assertIn("toon-toestel: gekoppeld 2026-07-03T08:00:00Z voor lees-club door "
                      "lees-club-liaison", second.stdout)
        self.assertIn("link-boeken: lees-club/boeken actief tot 2027-01-15T00:00:00Z (gebruik "
                      "0/1, uitgegeven 2026-07-04T09:00:00Z door catalog-leidster)", second.stdout)
        self.assertIn("Er is geen inhoud ingenomen.", second.stdout)
        self.assertIn("lees-club: 0 van 1 items opgeslagen", second.stdout)
        self.assertNotIn("cam-ada", second.stdout)
        self.assertNotIn("foto-vrienden", second.stdout)

    def test_mutations_require_an_operator_grant_in_this_solution(self):
        self.grant("library")
        denied = self.change_cli("library", "en", (),
                                 "--pair-device", "toestel-x", "lees-club",
                                 "--reason", "Not an operator")
        self.assertEqual(denied[0], 1)
        self.assertIn("Access denied for this solution or action.", denied[1])
        self.assertEqual(len(self.events("library")), 2)

        self.grant("library", operator=True)
        recorded = self.change_cli("library", "nl",
                                   (("Typ VASTLEGGEN om te bevestigen:", "VASTLEGGEN"),
                                    ("Operatorwachtzin: ", SECRET)),
                                   "--pair-device", "toestel-nieuw", "lees-club",
                                   "--reason", "Fictief apparaat")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Koppel apparaat toestel-nieuw aan organisatie lees-club; het kan dan "
                      "indienen via de links van die organisatie.", recorded[1])
        self.assertIn("Wijziging vastgelegd.", recorded[1])
        pairing = self.events("library")[2]
        self.assertEqual(pairing["action"], PAIRED)
        self.assertEqual(pairing["actor"], ACCOUNT)
        self.assertEqual(pairing["scope"], "synthetic-library")

        # A submission authenticates with the capability, in Dutch too.
        submission = self.read_cli("library", "--submit", "link-boeken",
                                   "--device", "toon-toestel",
                                   "--capability", TOKEN_BOEKEN,
                                   "--content", self.content("nl.bin", "Synthetic-nl"),
                                   "--reason", "Fictieve partnerinzending", lang="nl")
        self.assertEqual(submission.returncode, 0, submission.stderr)
        self.assertIn(f"Neem inhoud in voor lees-club/boeken via link link-boeken van apparaat "
                      f"toon-toestel: digest {digest_of('Synthetic-nl')}, 12 bytes.",
                      submission.stdout)
        shown = self.read_cli("library", lang="nl")
        self.assertIn(f"{item_of('Synthetic-nl')}: lees-club/boeken via link-boeken — inname",
                      shown.stdout)
        self.assertIn("lees-club: 1 van 1 items opgeslagen", shown.stdout)
        self.assertEqual((self.storage("library") / digest_of("Synthetic-nl")).read_bytes(),
                         b"Synthetic-nl")

    # -- ceremony ---------------------------------------------------------

    def test_management_changes_need_confirmation_and_fresh_authentication(self):
        refused = self.change_cli("workshop", "en", self.confirm("WRONG")[:1],
                                  "--pair-device", "cam-nieuw", "beeld-gilde",
                                  "--reason", "Synthetic device onboarding")
        self.assertEqual(refused[0], 1)
        self.assertIn("Change not confirmed; nothing recorded.", refused[1])
        self.assertEqual(len(self.events("workshop")), 8)

        failed = self.change_cli("workshop", "en",
                                 self.confirm("RECORD", secret="not-the-passphrase"),
                                 "--pair-device", "cam-nieuw", "beeld-gilde",
                                 "--reason", "Synthetic device onboarding")
        self.assertEqual(failed[0], 1)
        self.assertIn("Operator authentication failed; nothing recorded.", failed[1])
        self.assertEqual(len(self.events("workshop")), 8)

        recorded = self.change_cli("workshop", "en", self.confirm(),
                                   "--pair-device", "cam-nieuw", "beeld-gilde",
                                   "--reason", "Synthetic device onboarding")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Pair device cam-nieuw with organization beeld-gilde; it can then submit "
                      "through that organization's links.", recorded[1])
        self.assertIn("Change recorded.", recorded[1])
        pairing = self.events("workshop")[8]
        self.assertEqual(pairing["action"], PAIRED)
        self.assertEqual(pairing["subject"], "cam-nieuw")
        self.assertEqual(pairing["organization"], "beeld-gilde")
        self.assertEqual(pairing["actor"], ACCOUNT)
        self.assertEqual(pairing["reason"], "Synthetic device onboarding")
        self.assertEqual(pairing["scope"], "synthetic-workshop")
        self.assertEqual(pairing["outcome"], "success")

        twice = self.change_cli("workshop", "en", (),
                                "--pair-device", "cam-nieuw", "beeld-gilde",
                                "--reason", "Pair again")
        self.assertEqual(twice[0], 1)
        self.assertIn("That device is already paired; revoke it first.", twice[1])
        self.assertEqual(len(self.events("workshop")), 9)

        # Revocation ends the pairing; re-pairing starts a fresh lifecycle.
        revoked = self.change_cli("workshop", "en", self.confirm(),
                                  "--revoke-device", "cam-nieuw",
                                  "--reason", "Synthetic device retired")
        self.assertEqual(revoked[0], 0, revoked[1])
        self.assertIn("Revoke device cam-nieuw; submissions through it stop immediately.",
                      revoked[1])
        repaid = self.change_cli("workshop", "en", self.confirm(),
                                 "--pair-device", "cam-nieuw", "beeld-gilde",
                                 "--reason", "Synthetic re-onboarding")
        self.assertEqual(repaid[0], 0, repaid[1])
        shown = self.read_cli("workshop")
        self.assertIn("cam-nieuw: paired", shown.stdout)
        unknown = self.change_cli("workshop", "en", (),
                                  "--revoke-device", "cam-onbekend", "--reason", "Foreign device")
        self.assertEqual(unknown[0], 1)
        self.assertIn("No device with that ID in this solution.", unknown[1])

    # -- links and capabilities -------------------------------------------

    def test_link_issue_needs_an_allowlisted_source_and_future_expiry(self):
        outside = self.change_cli("workshop", "en", (),
                                  "--issue-link", "link-x", "foto-vrienden", "pers",
                                  "--expires", future(), "--reason", "Wrong allowlist")
        self.assertEqual(outside[0], 1)
        self.assertIn("That source is not on the organization's allowlist.", outside[1])
        self.assertEqual(len(self.events("workshop")), 8)

        past = self.change_cli("workshop", "en", (),
                               "--issue-link", "link-x", "foto-vrienden", "studio",
                               "--expires", "2026-07-01T00:00:00Z", "--reason", "Backdated")
        self.assertEqual(past[0], 1)
        self.assertIn("The link expiry must be in the future.", past[1])

        foreign = self.change_cli("workshop", "en", (),
                                  "--issue-link", "link-x", "org-onbekend", "studio",
                                  "--expires", future(), "--reason", "Foreign organization")
        self.assertEqual(foreign[0], 1)
        self.assertIn("No partner organization with that ID in this solution.", foreign[1])
        self.assertEqual(len(self.events("workshop")), 8)

    def test_capability_is_shown_once_and_only_its_digest_is_stored(self):
        expiry = future(30)
        (result, token) = self.issue("workshop", "en", "link-archief", "foto-vrienden",
                                     "archief", expiry, uses=3)
        self.assertEqual(result[0], 0, result[1])
        self.assertIsNotNone(token)
        self.assertIn(f"Issue submission link link-archief for foto-vrienden/archief: 3 use(s), "
                      f"active until {expiry}.", result[1])
        self.assertIn(f"Submission capability for link-archief (shown exactly once): {token}",
                      result[1])
        issued = self.events("workshop")[8]
        self.assertEqual(issued["action"], ISSUED)
        self.assertEqual(issued["capability"], digest_of(token))
        self.assertNotIn(token, issued["capability"])
        raw = (self.base / "workshop" / "partner-intake-events.json").read_text()
        self.assertNotIn(token, raw)

        # A second issue under the same ID is refused; link IDs are final.
        again = self.change_cli("workshop", "en", (),
                                "--issue-link", "link-archief", "foto-vrienden", "studio",
                                "--expires", future(), "--reason", "Reuse attempt")
        self.assertEqual(again[0], 1)
        self.assertIn("That submission link ID is already issued; link IDs are final.", again[1])

    def test_submission_enforces_capability_ownership_duplicates_and_budget(self):
        (_, token) = self.issue("workshop", "en", "link-archief", "foto-vrienden",
                                "archief", future(30), uses=3)
        self.change_cli("workshop", "en", self.confirm(),
                        "--pair-device", "cam-nieuw", "beeld-gilde",
                        "--reason", "Synthetic device onboarding")

        expired = self.read_cli("workshop", "--submit", "link-studio", "--device", "cam-ada",
                                "--capability", "not-the-capability",
                                "--content", self.content("a.bin", "Synthetic-02"),
                                "--reason", "Expired window")
        self.assertEqual(expired.returncode, 1)
        self.assertIn("That submission link is expired; it allows no submission.", expired.stderr)
        self.assertEqual(len(self.events("workshop")), 10)

        wrong = self.read_cli("workshop", "--submit", "link-archief", "--device", "cam-ada",
                              "--capability", "not-the-capability",
                              "--content", self.content("a.bin", "Synthetic-02"),
                              "--reason", "Guessed capability")
        self.assertEqual(wrong.returncode, 1)
        self.assertIn("The submission capability does not match this link.", wrong.stderr)
        self.assertEqual(len(self.events("workshop")), 10)
        self.assertFalse((self.storage("workshop") / digest_of("Synthetic-02")).exists())

        revoked_device = self.read_cli("workshop", "--submit", "link-pers", "--device", "cam-bob",
                                       "--capability", TOKEN_PERS,
                                       "--content", self.content("b.bin", "Synthetic-02"),
                                       "--reason", "Revoked device")
        self.assertEqual(revoked_device.returncode, 1)
        self.assertIn("Only a currently paired device can be used or revoked.",
                      revoked_device.stderr)

        cross_org = self.read_cli("workshop", "--submit", "link-archief", "--device", "cam-nieuw",
                                  "--capability", token,
                                  "--content", self.content("c.bin", "Synthetic-02"),
                                  "--reason", "Cross-organization")
        self.assertEqual(cross_org.returncode, 1)
        self.assertIn("That device belongs to another organization; intake never crosses "
                      "organizations.", cross_org.stderr)
        self.assertEqual(len(self.events("workshop")), 10)

        duplicate = self.read_cli("workshop", "--submit", "link-pers", "--device", "cam-nieuw",
                                  "--capability", TOKEN_PERS,
                                  "--content", self.content("d.bin", "Synthetic-01"),
                                  "--reason", "Duplicate content")
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn("That content digest is already taken in; duplicate intake is refused.",
                      duplicate.stderr)

        accepted = self.read_cli("workshop", "--submit", "link-pers", "--device", "cam-nieuw",
                                 "--capability", TOKEN_PERS,
                                 "--content", self.content("e.bin", "Synthetic-02"),
                                 "--reason", "Synthetic partner submission")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        self.assertIn(f"Take in content for beeld-gilde/pers via link link-pers from device "
                      f"cam-nieuw: digest {digest_of('Synthetic-02')}, 12 bytes.",
                      accepted.stdout)
        self.assertIn("Change recorded.", accepted.stdout)
        submission = self.events("workshop")[10]
        self.assertEqual(submission["action"], SUBMITTED)
        self.assertEqual(submission["subject"], item_of("Synthetic-02"))
        self.assertEqual(submission["link"], "link-pers")
        self.assertEqual(submission["device"], "cam-nieuw")
        self.assertEqual(submission["organization"], "beeld-gilde")
        self.assertEqual(submission["source"], "pers")
        self.assertEqual(submission["digest"], digest_of("Synthetic-02"))
        self.assertEqual(submission["size"], "12")
        self.assertEqual(submission["actor"], ACCOUNT)
        self.assertEqual((self.storage("workshop") / digest_of("Synthetic-02")).read_bytes(),
                         b"Synthetic-02")
        shown = self.read_cli("workshop")
        self.assertIn("beeld-gilde: 2 of 2 items stored", shown.stdout)
        self.assertIn("link-pers: beeld-gilde/pers exhausted its 2 uses", shown.stdout)

        exhausted = self.read_cli("workshop", "--submit", "link-pers", "--device", "cam-nieuw",
                                  "--capability", TOKEN_PERS,
                                  "--content", self.content("f.bin", "Synthetic-03"),
                                  "--reason", "One use too many")
        self.assertEqual(exhausted.returncode, 1)
        self.assertIn("That submission link has used all of its allowed submissions.",
                      exhausted.stderr)
        self.assertEqual(len(self.events("workshop")), 11)
        shown = self.read_cli("workshop")
        self.assertIn("link-pers: beeld-gilde/pers exhausted its 2 uses", shown.stdout)

    def test_link_revocation_stops_the_capability(self):
        (_, token) = self.issue("workshop", "en", "link-tweede", "foto-vrienden", "studio",
                                future(30))
        revoked = self.change_cli("workshop", "en", self.confirm(),
                                  "--revoke-link", "link-tweede",
                                  "--reason", "Synthetic window closed")
        self.assertEqual(revoked[0], 0, revoked[1])
        self.assertIn("Revoke submission link link-tweede; its capability stops working.",
                      revoked[1])
        shown = self.read_cli("workshop")
        self.assertIn("link-tweede: foto-vrienden/studio revoked", shown.stdout)
        self.assertIn("(was active until", shown.stdout)

        submission = self.read_cli("workshop", "--submit", "link-tweede", "--device", "cam-ada",
                                   "--capability", token,
                                   "--content", self.content("a.bin", "Synthetic-02"),
                                   "--reason", "Revoked window")
        self.assertEqual(submission.returncode, 1)
        self.assertIn("That submission link is revoked; it allows no submission.",
                      submission.stderr)
        self.assertEqual(len(self.events("workshop")), 10)

        twice = self.change_cli("workshop", "en", (),
                                "--revoke-link", "link-tweede", "--reason", "Revoke again")
        self.assertEqual(twice[0], 1)
        self.assertIn("That submission link is revoked; it allows no submission.", twice[1])

        expired = self.change_cli("workshop", "en", (),
                                  "--revoke-link", "link-studio", "--reason", "Already expired")
        self.assertEqual(expired[0], 1)
        self.assertIn("That submission link is expired; it allows no submission.", expired[1])

        unknown = self.change_cli("workshop", "en", (),
                                  "--revoke-link", "link-onbekend", "--reason", "Foreign link")
        self.assertEqual(unknown[0], 1)
        self.assertIn("No submission link with that ID in this solution.", unknown[1])

    # -- item lifecycle ----------------------------------------------------

    def test_rental_is_reversible_and_rejection_is_final(self):
        rented = self.change_cli("workshop", "en", self.confirm(),
                                 "--rent", ITEM1, "--reason", "Synthetic exhibition rental")
        self.assertEqual(rented[0], 0, rented[1])
        self.assertIn(f"Rent item {ITEM1}; the access state is reversible until it is returned.",
                      rented[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"{ITEM1}: beeld-gilde/pers via link-pers — rented", shown.stdout)

        again = self.change_cli("workshop", "en", (), "--rent", ITEM1, "--reason", "Rent twice")
        self.assertEqual(again[0], 1)
        self.assertIn("Only a processed item can be rented.", again[1])

        rejected_while_rented = self.change_cli("workshop", "en", (),
                                                "--reject", ITEM1, "--reason", "Too late")
        self.assertEqual(rejected_while_rented[0], 1)
        self.assertIn("Only an active, unrented item can be rejected; the decision is final.",
                      rejected_while_rented[1])

        disposed_while_rented = self.change_cli("workshop", "en", (),
                                                "--dispose", ITEM1, "--reason", "Too late")
        self.assertEqual(disposed_while_rented[0], 1)
        self.assertIn("A rented item must be returned before disposal.",
                      disposed_while_rented[1])
        self.assertEqual(len(self.events("workshop")), 9)

        returned = self.change_cli("workshop", "en", self.confirm(),
                                   "--return", ITEM1, "--reason", "Synthetic rental ended")
        self.assertEqual(returned[0], 0, returned[1])
        self.assertIn(f"Return rented item {ITEM1}; it becomes processed again.", returned[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"{ITEM1}: beeld-gilde/pers via link-pers — processed", shown.stdout)

        rejected = self.change_cli("workshop", "en", self.confirm(),
                                   "--reject", ITEM1, "--reason", "Synthetic quality notice")
        self.assertEqual(rejected[0], 0, rejected[1])
        self.assertIn(f"Reject item {ITEM1}; the reason is the rejection notice and the state "
                      "is final.", rejected[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"{ITEM1}: beeld-gilde/pers via link-pers — rejected", shown.stdout)
        self.assertIn(f"by {ACCOUNT}: Synthetic quality notice", shown.stdout)

        prepared = self.change_cli("workshop", "en", (),
                                   "--prepare", ITEM1, "--reason", "After rejection")
        self.assertEqual(prepared[0], 1)
        self.assertIn("Only a fresh intake item can be prepared.", prepared[1])

        disposed = self.change_cli("workshop", "en", self.confirm(),
                                   "--dispose", ITEM1, "--reason", "Synthetic disposal")
        self.assertEqual(disposed[0], 0, disposed[1])
        self.assertIn(f"Dispose item {ITEM1}; stored content is removed and the organization's "
                      "capacity frees up.", disposed[1])
        self.assertFalse((self.storage("workshop") / D1).exists())
        shown = self.read_cli("workshop")
        self.assertIn("beeld-gilde: 0 of 2 items stored", shown.stdout)
        self.assertIn(f"{ITEM1}: beeld-gilde/pers via link-pers — disposed", shown.stdout)

        twice = self.change_cli("workshop", "en", (), "--dispose", ITEM1, "--reason", "Again")
        self.assertEqual(twice[0], 1)
        self.assertIn("That item is already disposed.", twice[1])

    def test_preparation_and_processing_follow_the_intake_order(self):
        (_, token) = self.issue("workshop", "en", "link-archief", "foto-vrienden", "archief",
                                future(30))
        submitted = self.read_cli("workshop", "--submit", "link-archief", "--device", "cam-ada",
                                  "--capability", token,
                                  "--content", self.content("a.bin", "Synthetic-03"),
                                  "--reason", "Synthetic partner submission")
        self.assertEqual(submitted.returncode, 0, submitted.stderr)
        item = item_of("Synthetic-03")

        early = self.change_cli("workshop", "en", (), "--process", item,
                                "--reason", "Skip preparation")
        self.assertEqual(early[0], 1)
        self.assertIn("Only a prepared item can be processed.", early[1])

        prepared = self.change_cli("workshop", "en", self.confirm(),
                                   "--prepare", item, "--reason", "Synthetic preparation")
        self.assertEqual(prepared[0], 0, prepared[1])
        self.assertIn(f"Mark item {item} prepared for processing.", prepared[1])

        unrented = self.change_cli("workshop", "en", (), "--return", item,
                                   "--reason", "Never rented")
        self.assertEqual(unrented[0], 1)
        self.assertIn("Only a rented item can be returned.", unrented[1])

        processed = self.change_cli("workshop", "en", self.confirm(),
                                    "--process", item, "--reason", "Synthetic worker pass")
        self.assertEqual(processed[0], 0, processed[1])
        self.assertIn(f"Record the worker processing pass for item {item}.", processed[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"{item}: foto-vrienden/archief via link-archief — processed", shown.stdout)
        self.assertIn("foto-vrienden: 1 of 3 items stored", shown.stdout)

        unknown = self.change_cli("workshop", "en", (), "--prepare", "item-onbekend",
                                  "--reason", "Foreign item")
        self.assertEqual(unknown[0], 1)
        self.assertIn("No intake item with that ID in this solution.", unknown[1])

    def test_capacity_bounds_storage_and_disposal_frees_it(self):
        (_, token) = self.issue("workshop", "en", "link-cap", "foto-vrienden", "archief",
                                future(30), uses=4)
        for name in ("Synthetic-02", "Synthetic-03", "Synthetic-04"):
            result = self.read_cli("workshop", "--submit", "link-cap", "--device", "cam-ada",
                                   "--capability", token,
                                   "--content", self.content(name + ".bin", name),
                                   "--reason", "Synthetic partner submission")
            self.assertEqual(result.returncode, 0, result.stderr)
        shown = self.read_cli("workshop")
        self.assertIn("foto-vrienden: 3 of 3 items stored", shown.stdout)

        refused = self.read_cli("workshop", "--submit", "link-cap", "--device", "cam-ada",
                                "--capability", token,
                                "--content", self.content("Synthetic-05.bin", "Synthetic-05"),
                                "--reason", "Beyond capacity")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("The organization's storage capacity is reached; dispose an item first.",
                      refused.stderr)
        self.assertEqual(len(self.events("workshop")), 12)
        self.assertFalse((self.storage("workshop") / digest_of("Synthetic-05")).exists())

        disposed = self.change_cli("workshop", "en", self.confirm(),
                                   "--dispose", item_of("Synthetic-02"),
                                   "--reason", "Synthetic disposal")
        self.assertEqual(disposed[0], 0, disposed[1])
        shown = self.read_cli("workshop")
        self.assertIn("foto-vrienden: 2 of 3 items stored", shown.stdout)

        accepted = self.read_cli("workshop", "--submit", "link-cap", "--device", "cam-ada",
                                 "--capability", token,
                                 "--content", self.content("Synthetic-05.bin", "Synthetic-05"),
                                 "--reason", "Synthetic partner submission")
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        shown = self.read_cli("workshop")
        self.assertIn("foto-vrienden: 3 of 3 items stored", shown.stdout)

    # -- unavailable dependencies and conflicts ----------------------------

    def test_unavailable_storage_fails_closed_on_submission(self):
        (_, token) = self.issue("workshop", "en", "link-archief", "foto-vrienden", "archief",
                                future(30))
        shutil.rmtree(self.storage("workshop"))
        self.storage("workshop").write_text("not a directory")
        refused = self.read_cli("workshop", "--submit", "link-archief", "--device", "cam-ada",
                                "--capability", token,
                                "--content", self.content("a.bin", "Synthetic-02"),
                                "--reason", "Broken storage")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Partner intake storage could not be used; nothing was recorded.",
                      refused.stderr)
        self.assertEqual(len(self.events("workshop")), 9)

    def test_failed_disposal_removal_is_reported_after_the_record(self):
        directory = self.storage("workshop")
        permissions = directory.stat().st_mode
        directory.chmod(0o500)
        self.addCleanup(directory.chmod, permissions)
        refused = self.change_cli("workshop", "en", self.confirm(),
                                  "--dispose", ITEM1, "--reason", "Synthetic disposal")
        self.assertEqual(refused[0], 1)
        self.assertIn("The disposal is recorded, but the stored content could not be removed; "
                      "remove the orphaned file by hand.", refused[1])
        # The journal is the state truth: the disposal landed and the orphan
        # is named instead of hidden.
        self.assertEqual(len(self.events("workshop")), 9)
        self.assertEqual(self.events("workshop")[8]["action"], "partner.item.disposed")
        self.assertTrue((directory / D1).exists())

    def test_corrupt_or_foreign_journal_fails_closed(self):
        self.append_event("workshop", {**self.events("workshop")[0],
                                       "scope": "synthetic-library"})
        foreign = self.read_cli("workshop")
        self.assertEqual(foreign.returncode, 1)
        self.assertIn("Partner intake journal could not be read or recorded.", foreign.stderr)

    def test_impossible_history_fails_closed(self):
        # A submission whose device was never paired is an impossible history.
        events = self.events("workshop")
        events = [event for event in events if event["action"] != PAIRED
                  or event["subject"] != "cam-bob"]
        path = self.base / "workshop" / "partner-intake-events.json"
        path.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
        broken = self.read_cli("workshop")
        self.assertEqual(broken.returncode, 1)
        self.assertIn("Partner intake journal could not be read or recorded.", broken.stderr)

    def test_conflicting_update_is_refused(self):
        # The plan is made before the ceremony; a journal that grows during
        # the ceremony is a conflicting update and nothing is recorded.
        command, env = self.command("workshop", "en", "--pair-device", "cam-nieuw",
                                    "beeld-gilde", "--reason", "Synthetic device onboarding")
        pid, master = pty.fork()
        if pid == 0:
            os.execve(command[0], command, env)
        output = bytearray()
        deadline = time.monotonic() + 20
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
            read_until(b"Operator passphrase: ")
            self.append_event("workshop", {
                "actor": "probe", "reason": "Conflict probe", "action": PAIRED,
                "subject": "cam-probe", "organization": "foto-vrienden",
                "scope": "synthetic-workshop", "outcome": "success",
                "time": "2026-08-01T00:00:00Z"})
            os.write(master, (SECRET + "\n").encode())
            read_until(b"\n")
            while True:
                try:
                    chunk = os.read(master, 8192)
                except OSError as error:
                    if error.errno != errno.EIO:
                        raise
                    break
                if not chunk:
                    break
                output.extend(chunk)
            _, result = os.waitpid(pid, 0)
            pid = None
            transcript = output.decode()
            self.assertEqual(os.waitstatus_to_exitcode(result), 1)
            self.assertIn("The partner intake journal changed. Inspect it again before "
                          "recording.", transcript)
            # Only the probe event landed; the interrupted pairing did not.
            self.assertEqual(len(self.events("workshop")), 9)
            shown = self.read_cli("workshop")
            self.assertNotIn("cam-nieuw", shown.stdout)
            self.assertIn("cam-probe: paired", shown.stdout)
        finally:
            os.close(master)
            if pid is not None:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    # -- argument and CLI surface ------------------------------------------

    def test_invalid_arguments_fail_closed(self):
        for options in (("--pair-device", "Cam-A", "org-a", "--reason", "Bad device ID"),
                        ("--pair-device", "cam-a", "org-a"),
                        ("--prepare", "item-x"),
                        ("--reason", "No operation"),
                        ("--issue-link", "link-x", "org-a", "studio", "--reason", "No expiry"),
                        ("--issue-link", "link-x", "org-a", "studio", "--expires", "tomorrow",
                         "--reason", "Bad expiry"),
                        ("--issue-link", "link-x", "org-a", "studio", "--expires", future(),
                         "--uses", "0", "--reason", "Bad budget"),
                        ("--submit", "link-x", "--reason", "Missing modifiers"),
                        ("--submit", "link-x", "--device", "cam-a", "--capability", "t",
                         "--content", "f", "--expires", future(), "--reason", "Stray expiry"),
                        ("--prepare", "item-x", "--reject", "item-y", "--reason",
                         "Two operations")):
            with self.subTest(options=options):
                result = self.read_cli("workshop", *options)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Supply exactly one change", result.stderr)

    def test_read_carries_no_reason_and_no_modifiers(self):
        for options in (("--reason", "Stray reason"),
                        ("--device", "cam-ada"),
                        ("--content", "file.bin")):
            with self.subTest(options=options):
                result = self.read_cli("workshop", *options)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Supply exactly one change", result.stderr)

    def test_cli_help_and_invalid_arguments_surface(self):
        for lang, marker in (("en", "Usage: mn-partner-intake SOLUTION"),
                             ("nl", "Gebruik: mn-partner-intake OPLOSSING")):
            with self.subTest(lang=lang):
                result = self.read_cli("workshop", "--help", lang=lang)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(marker, result.stdout)
        invalid = self.read_cli("workshop", "--unknown")
        self.assertEqual(invalid.returncode, 2)
        self.assertIn("Invalid arguments. See --help for usage.", invalid.stderr)

    def test_unreadable_content_is_refused(self):
        (_, token) = self.issue("workshop", "en", "link-archief", "foto-vrienden", "archief",
                                future(30))
        missing = self.read_cli("workshop", "--submit", "link-archief", "--device", "cam-ada",
                                "--capability", token,
                                "--content", str(self.base / "absent.bin"),
                                "--reason", "Missing file")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("The content file could not be read as a regular file.", missing.stderr)
        directory = self.base / "a-directory"
        directory.mkdir()
        not_a_file = self.read_cli("workshop", "--submit", "link-archief", "--device", "cam-ada",
                                   "--capability", token,
                                   "--content", str(directory),
                                   "--reason", "Directory as content")
        self.assertEqual(not_a_file.returncode, 1)
        self.assertIn("The content file could not be read as a regular file.",
                      not_a_file.stderr)
        self.assertEqual(len(self.events("workshop")), 9)

    # -- data contracts ------------------------------------------------------

    def test_block_catalogs_are_bilingual_and_paired(self):
        catalogs = {lang: json.loads((ROOT / "locales" / f"partner-intake.{lang}.json")
                                     .read_text(encoding="utf-8")) for lang in ("en", "nl")}
        self.assertEqual(catalogs["en"].keys(), catalogs["nl"].keys())
        placeholders = lambda text: sorted(
            name for _, name, _, _ in Formatter().parse(text) if name)
        for key, english in catalogs["en"].items():
            with self.subTest(key=key):
                dutch = catalogs["nl"][key]
                self.assertTrue(dutch.strip())
                self.assertNotEqual(english, dutch)
                self.assertEqual(placeholders(english), placeholders(dutch))

    def test_example_solutions_match_the_documented_contract(self):
        for solution in ("workshop", "library"):
            with self.subTest(solution=solution):
                config = json.loads((ROOT / "examples" / solution / "partner-intake.json")
                                    .read_text(encoding="utf-8"))
                self.assertEqual(config["version"], 1)
                self.assertEqual(config["mode"], "synthetic-test-only")
                self.assertTrue(config["scope"].startswith("synthetic-"))
                self.assertTrue(config["organizations"])
                for organization in config["organizations"].values():
                    self.assertEqual(sorted(organization), ["capacity", "sources"])
                    self.assertGreaterEqual(organization["capacity"], 1)


if __name__ == "__main__":
    unittest.main()
