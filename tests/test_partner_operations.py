"""Acceptance for the scoped partner operations workspace (#135).

The block is Rust-native (born on the Rust side of the strangler fig, no
Python module exists), so the harness ``RUST_NATIVE`` routing launches the
isolated addon binary ``mn-partners`` under every backend selection; these
assertions judge that binary unmodified. Synthetic organizations and local
device adapters only: no physical control is activated anywhere.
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
from string import Formatter

import harness

ROOT = harness.ROOT
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SECRET = "***" + secrets.token_hex(8)
BLOCK_CATALOGS = {
    lang: json.loads((ROOT / "locales" / f"partner-operations.{lang}.json").read_text(encoding="utf-8"))
    for lang in ("en", "nl")
}
UNIT_REGISTERED = "partner.unit.registered"


def future(days=30):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


class PartnerOperationsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("workshop", "library"):
            path = self.base / name
            path.mkdir()
            for source in (ROOT / "examples" / name).glob("partner-operations*.json"):
                shutil.copyfile(source, path / source.name)
        self.grant("workshop", review=True)

    def grant(self, solution, *, review=False):
        config = self.base / solution / "partner-operations.json"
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
        env = {**os.environ, "PARTNERS_LANG": lang, "MN_ROOT": str(ROOT)}
        return (harness.block_command("partner_operations",
                                      self.base / solution / "partner-operations.json", *options), env)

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
        path = self.base / solution / "partner-operations-events.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_workspace_read_is_scoped_per_solution(self):
        first = self.read_cli("workshop")
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("Partner operations — Workshop", first.stdout)
        self.assertIn("Synthetic data only. Recorded commands never activate physical controls.",
                      first.stdout)
        # Rooms, groups and assignments from the seeded journal.
        self.assertIn("room-hall: Hall (registered 2026-07-01T09:00:00Z)", first.stdout)
        self.assertIn("group-alpha: Alpha (registered 2026-07-01T09:10:00Z)", first.stdout)
        self.assertIn("cart-1: resource -> room-hall (Supply cart", first.stdout)
        # Per-organization and per-room grants, including expiry and revocation.
        self.assertIn("ada@north-org: operator, room room-hall (issued 2026-07-01T10:00:00Z by "
                      "workshop-lead: Synthetic partner onboarding)", first.stdout)
        self.assertIn("bob@north-org: pairing, organization-wide, expired 2026-07-10T00:00:00Z",
                      first.stdout)
        self.assertIn("carol@north-org: physical, organization-wide, revoked 2026-07-06T09:00:00Z "
                      "by workshop-lead: Synthetic authority withdrawn", first.stdout)
        # Devices: pairing state from the journal, status from the local adapter.
        self.assertIn("display-north: display, paired for room-hall, online", first.stdout)
        self.assertIn("display-south: display, pairing expired 2026-07-10T00:00:00Z", first.stdout)
        self.assertIn("display-stage: display, unpaired, online", first.stdout)
        self.assertIn("door-stage: door, paired for room-hall, offline", first.stdout)
        # Handoffs and incidents.
        self.assertIn("shift-prev: room-hall approved 2026-07-07T18:00:00Z by workshop-lead",
                      first.stdout)
        self.assertIn("shift-current: room-hall pending (submitted 2026-07-08T07:00:00Z by ada: "
                      "Synthetic morning handoff)", first.stdout)
        self.assertIn("inc-lamp: room-hall open (opened 2026-07-08T08:00:00Z by ada: Synthetic "
                      "lamp failure)", first.stdout)
        self.assertIn("inc-spill: room-hall closed 2026-07-05T16:00:00Z by ada", first.stdout)
        # Nothing leaks from the other solution.
        self.assertNotIn("Sam", first.stdout)
        self.assertNotIn("panel-loft", first.stdout)

        denied = self.read_cli("library")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.assertEqual(denied.stdout, "")

        self.grant("library")
        second = self.read_cli("library", lang="nl")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("Partnerhandelingen — Library", second.stdout)
        self.assertIn("Uitsluitend fictieve gegevens. Vastgelegde commando's activeren nooit "
                      "fysieke besturing.", second.stdout)
        self.assertIn("sam@south-org: operator, organisatiebreed (verleend "
                      "2026-07-01T10:00:00Z door library-lead: Synthetic partner onboarding)",
                      second.stdout)
        self.assertIn("panel-loft (scherm): gekoppeld voor room-loft, verbonden", second.stdout)
        self.assertIn("inc-lock: room-loft open (geopend 2026-07-03T09:00:00Z door sam: "
                      "Synthetic lock fault)", second.stdout)
        self.assertNotIn("ada@north-org", second.stdout)
        self.assertNotIn("display-north", second.stdout)

    def test_governance_changes_need_confirmation_and_fresh_authentication(self):
        base = len(self.events("workshop"))
        refused = self.change_cli("workshop", "en", self.confirm("WRONG")[:1],
                                  "--issue-grant", "judy", "operator", "--org", "north-org",
                                  "--reason", "Synthetic onboarding")
        self.assertEqual(refused[0], 1)
        self.assertIn("Change not confirmed; nothing recorded.", refused[1])
        self.assertEqual(len(self.events("workshop")), base)

        failed = self.change_cli("workshop", "en",
                                 self.confirm("RECORD", secret="not-the-passphrase"),
                                 "--issue-grant", "judy", "operator", "--org", "north-org",
                                 "--reason", "Synthetic onboarding")
        self.assertEqual(failed[0], 1)
        self.assertIn("Review authentication failed; nothing recorded.", failed[1])
        self.assertEqual(len(self.events("workshop")), base)

        recorded = self.change_cli("workshop", "en", self.confirm(),
                                   "--issue-grant", "judy", "operator", "--org", "north-org",
                                   "--reason", "Synthetic onboarding")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Issue judy@north-org a operator grant, organization-wide.", recorded[1])
        self.assertIn("Change recorded.", recorded[1])
        shown = self.read_cli("workshop")
        self.assertIn("judy@north-org: operator, organization-wide (issued", shown.stdout)
        grant = self.events("workshop")[base]
        self.assertEqual(grant["action"], "partner.grant.issued")
        self.assertEqual(grant["account"], "judy")
        self.assertEqual(grant["org"], "north-org")
        self.assertEqual(grant["role"], "operator")
        self.assertEqual(grant["actor"], ACCOUNT)
        self.assertEqual(grant["reason"], "Synthetic onboarding")
        self.assertEqual(grant["scope"], "synthetic-workshop")
        self.assertEqual(grant["outcome"], "success")

        twice = self.change_cli("workshop", "en", (),
                                "--issue-grant", "judy", "operator", "--org", "north-org",
                                "--reason", "Second active grant")
        self.assertEqual(twice[0], 1)
        self.assertIn("That account already has an active grant in this organization; revoke it "
                      "first.", twice[1])
        self.assertEqual(len(self.events("workshop")), base + 1)

    def test_scoped_actions_enforce_grants_authority_classes_and_room_scope(self):
        base = len(self.events("workshop"))
        # A room-scoped operator grant is refused outside its room.
        cross = self.change_cli("workshop", "en", (),
                                "--display-command", "on", "room-stage",
                                "--as", "ada", "--org", "north-org", "--reason", "Out of scope")
        self.assertEqual(cross[0], 1)
        self.assertIn("The grant does not cover that room; cross-scope actions are refused.",
                      cross[1])
        # An expired grant allows nothing, whatever the class.
        expired = self.change_cli("workshop", "en", (),
                                  "--pair-device", "display-stage", "room-stage", future(1),
                                  "--as", "bob", "--org", "north-org", "--reason", "Expired grant")
        self.assertEqual(expired[0], 1)
        self.assertIn("The partner account has no active grant for that organization; expired and "
                      "revoked grants allow nothing.", expired[1])
        # A revoked grant allows nothing.
        revoked = self.change_cli("workshop", "en", (),
                                  "--physical-command", "unlock", "door-main",
                                  "--as", "carol", "--org", "north-org", "--reason", "Revoked")
        self.assertEqual(revoked[0], 1)
        self.assertIn("no active grant", revoked[1])
        # Authority classes stay separate: operator never pairs, never actuates.
        pairing = self.change_cli("workshop", "en", (),
                                  "--pair-device", "display-stage", "room-stage", future(1),
                                  "--as", "ada", "--org", "north-org", "--reason", "Wrong class")
        self.assertEqual(pairing[0], 1)
        self.assertIn("Device pairing needs the pairing authority; operator grants never pair "
                      "devices.", pairing[1])
        physical = self.change_cli("workshop", "en", (),
                                   "--physical-command", "unlock", "door-main",
                                   "--as", "ada", "--org", "north-org", "--reason", "Wrong class")
        self.assertEqual(physical[0], 1)
        self.assertIn("Physical controls need an approved physical authority; nothing is "
                      "activated without it.", physical[1])
        operator = self.change_cli("workshop", "en", (),
                                   "--display-command", "on", "room-hall",
                                   "--as", "eve", "--org", "north-org", "--reason", "Wrong class")
        self.assertEqual(operator[0], 1)
        self.assertIn("Operator actions need an operator grant; pairing and display control stay "
                      "separate.", operator[1])
        # A foreign organization's account has no grant in this workspace.
        foreign = self.change_cli("workshop", "en", (),
                                  "--display-command", "on", "room-hall",
                                  "--as", "sam", "--org", "south-org", "--reason", "Foreign")
        self.assertEqual(foreign[0], 1)
        self.assertIn("no active grant", foreign[1])
        self.assertEqual(len(self.events("workshop")), base)

        # The approved physical authority records the command — and only that.
        unlocked = self.change_cli("workshop", "en", self.confirm(),
                                   "--physical-command", "unlock", "door-main",
                                   "--as", "dave", "--org", "north-org",
                                   "--reason", "Synthetic approved authority")
        self.assertEqual(unlocked[0], 0, unlocked[1])
        self.assertIn("No physical control is activated; the command is recorded only.",
                      unlocked[1])
        self.assertIn("Change recorded.", unlocked[1])
        command = self.events("workshop")[base]
        self.assertEqual(command["action"], "partner.physical.commanded")
        self.assertEqual(command["device"], "door-main")
        self.assertEqual(command["command"], "unlock")
        self.assertEqual(command["account"], "dave")
        self.assertEqual(command["outcome"], "success")
        # A display is not a physical control.
        not_physical = self.change_cli("workshop", "en", (),
                                       "--physical-command", "unlock", "display-north",
                                       "--as", "dave", "--org", "north-org",
                                       "--reason", "Wrong device")
        self.assertEqual(not_physical[0], 1)
        self.assertIn("That device is not a physical control.", not_physical[1])
        self.assertEqual(len(self.events("workshop")), base + 1)

    def test_display_command_reports_partial_failure_honestly(self):
        base = len(self.events("workshop"))
        # room-hall has one online and one offline paired display: the batch
        # records both outcomes, reaches part of its targets and says so.
        partial = self.change_cli("workshop", "en", self.confirm(),
                                  "--display-command", "off", "room-hall",
                                  "--as", "ada", "--org", "north-org",
                                  "--reason", "Synthetic evening shutdown")
        self.assertEqual(partial[0], 1)
        self.assertIn("display-north, display-west", partial[1])
        self.assertIn("display-north: recorded", partial[1])
        self.assertIn("display-west: unavailable (offline)", partial[1])
        self.assertIn("Recorded with partial failure: 1 of 2 target devices were reached.",
                      partial[1])
        events = self.events("workshop")
        self.assertEqual(len(events), base + 2)
        outcomes = {event["device"]: event["outcome"] for event in events[base:]}
        self.assertEqual(outcomes, {"display-north": "success", "display-west": "unavailable"})
        for event in events[base:]:
            self.assertEqual(event["action"], "partner.display.commanded")
            self.assertEqual(event["command"], "off")
            self.assertEqual(event["room"], "room-hall")
            self.assertEqual(event["actor"], ACCOUNT)
        # A room without paired displays is refused before any ceremony.
        issued = self.change_cli("workshop", "en", self.confirm(),
                                 "--issue-grant", "judy", "operator", "--org", "north-org",
                                 "--reason", "Synthetic onboarding")
        self.assertEqual(issued[0], 0, issued[1])
        base += 1
        empty = self.change_cli("workshop", "en", (),
                                "--display-command", "on", "room-stage",
                                "--as", "judy", "--org", "north-org", "--reason", "No displays")
        self.assertEqual(empty[0], 1)
        self.assertIn("That room has no paired displays.", empty[1])
        self.assertEqual(len(self.events("workshop")), base + 2)

    def test_offline_physical_device_is_recorded_as_unavailable(self):
        base = len(self.events("workshop"))
        offline = self.change_cli("workshop", "en", self.confirm(),
                                  "--physical-command", "lock", "door-stage",
                                  "--as", "dave", "--org", "north-org",
                                  "--reason", "Synthetic closing round")
        self.assertEqual(offline[0], 1)
        self.assertIn("door-stage: unavailable (offline)", offline[1])
        self.assertIn("Recorded; the target device was unavailable. No command was delivered.",
                      offline[1])
        events = self.events("workshop")
        self.assertEqual(len(events), base + 1)
        self.assertEqual(events[base]["outcome"], "unavailable")
        self.assertEqual(events[base]["action"], "partner.physical.commanded")

    def test_pairing_expiry_completion_and_reuse(self):
        base = len(self.events("workshop"))
        # The seeded pending pairing of display-south is past its expiry.
        expired = self.change_cli("workshop", "en", (),
                                  "--complete-pairing", "display-south",
                                  "--as", "eve", "--org", "north-org", "--reason", "Too late")
        self.assertEqual(expired[0], 1)
        self.assertIn("The pairing window has expired; request pairing again.", expired[1])
        # A backdated pairing window is refused.
        backdated = self.change_cli("workshop", "en", (),
                                    "--pair-device", "display-stage", "room-stage",
                                    "2026-07-01T00:00:00Z",
                                    "--as", "eve", "--org", "north-org", "--reason", "Backdated")
        self.assertEqual(backdated[0], 1)
        self.assertIn("The expiry must be in the future.", backdated[1])
        # The expired pending slot can be replaced by a fresh request.
        window = future(1)
        requested = self.change_cli("workshop", "en", self.confirm(),
                                    "--pair-device", "display-south", "room-stage", window,
                                    "--as", "eve", "--org", "north-org",
                                    "--reason", "Synthetic re-pairing")
        self.assertEqual(requested[0], 0, requested[1])
        self.assertIn(f"Pair display-south for room-stage, pending until {window}.", requested[1])
        # While pending, a second request conflicts.
        again = self.change_cli("workshop", "en", (),
                                "--pair-device", "display-south", "room-stage", future(2),
                                "--as", "eve", "--org", "north-org", "--reason", "Twice")
        self.assertEqual(again[0], 1)
        self.assertIn("That device already awaits pairing completion.", again[1])
        # Completion inside the window pairs the device.
        completed = self.change_cli("workshop", "en", self.confirm(),
                                    "--complete-pairing", "display-south",
                                    "--as", "eve", "--org", "north-org",
                                    "--reason", "Synthetic pairing check")
        self.assertEqual(completed[0], 0, completed[1])
        self.assertIn("Complete the pairing of display-south for room-stage.", completed[1])
        shown = self.read_cli("workshop")
        self.assertIn("display-south: display, paired for room-stage, offline", shown.stdout)
        # A paired device never re-pairs, and completion without a request fails.
        final = self.change_cli("workshop", "en", (),
                                "--pair-device", "display-south", "room-stage", future(3),
                                "--as", "eve", "--org", "north-org", "--reason", "Re-pair")
        self.assertEqual(final[0], 1)
        self.assertIn("That device is already paired.", final[1])
        unknown = self.change_cli("workshop", "en", (),
                                  "--complete-pairing", "display-stage",
                                  "--as", "eve", "--org", "north-org", "--reason", "Unrequested")
        self.assertEqual(unknown[0], 1)
        self.assertIn("That device has no pending or completed pairing.", unknown[1])
        # An unknown device never reaches the ceremony.
        absent = self.change_cli("workshop", "en", (),
                                 "--pair-device", "ghost", "room-stage", future(1),
                                 "--as", "eve", "--org", "north-org", "--reason", "Unknown")
        self.assertEqual(absent[0], 1)
        self.assertIn("No device with that ID in the local adapter.", absent[1])
        events = self.events("workshop")
        self.assertEqual(len(events), base + 2)
        self.assertEqual(events[base]["action"], "partner.pairing.requested")
        self.assertEqual(events[base]["expires"], window)
        self.assertEqual(events[base + 1]["action"], "partner.pairing.completed")
        self.assertEqual(events[base + 1]["account"], "eve")

    def test_conflicting_assignments_and_destructive_release(self):
        base = len(self.events("workshop"))
        recorded = self.change_cli("workshop", "en", self.confirm(),
                                   "--assign", "cart-2", "resource", "group-alpha", "Spare cart",
                                   "--reason", "Synthetic assignment")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Assign cart-2 (resource) to group-alpha as Spare cart.", recorded[1])
        conflict = self.change_cli("workshop", "en", (),
                                   "--assign", "cart-2", "staff", "room-hall", "Twice",
                                   "--reason", "Conflicting assignment")
        self.assertEqual(conflict[0], 1)
        self.assertIn("That item is already actively assigned; release it first.", conflict[1])
        unknown = self.change_cli("workshop", "en", (),
                                  "--assign", "cart-3", "resource", "room-nowhere", "Nowhere",
                                  "--reason", "Unknown target")
        self.assertEqual(unknown[0], 1)
        self.assertIn("No registered room or group with that ID in this solution.", unknown[1])
        # The destructive release previews its effect and needs the ceremony.
        refused = self.change_cli("workshop", "en", self.confirm("WRONG")[:1],
                                  "--unassign", "cart-2", "--reason", "Synthetic release")
        self.assertEqual(refused[0], 1)
        self.assertIn("Change not confirmed; nothing recorded.", refused[1])
        self.assertEqual(len(self.events("workshop")), base + 1)
        released = self.change_cli("workshop", "en", self.confirm(),
                                   "--unassign", "cart-2", "--reason", "Synthetic release")
        self.assertEqual(released[0], 0, released[1])
        self.assertIn("Release cart-2 from group-alpha. This destructive change ends the "
                      "assignment.", released[1])
        shown = self.read_cli("workshop")
        self.assertNotIn("cart-2", shown.stdout)
        again = self.change_cli("workshop", "en", (),
                                "--unassign", "cart-2", "--reason", "Release again")
        self.assertEqual(again[0], 1)
        self.assertIn("That item has no active assignment.", again[1])
        self.assertEqual(len(self.events("workshop")), base + 2)

    def test_handoff_review_and_incident_lifecycle(self):
        base = len(self.events("workshop"))
        # A pending handoff can only be reviewed once, by the local reviewer.
        reviewed = self.change_cli("workshop", "en", self.confirm(),
                                   "--review-handoff", "shift-current", "approve",
                                   "--reason", "Synthetic review")
        self.assertEqual(reviewed[0], 0, reviewed[1])
        self.assertIn("Approve handoff shift-current for room-hall; the handoff takes effect.",
                      reviewed[1])
        twice = self.change_cli("workshop", "en", (),
                                "--review-handoff", "shift-current", "reject",
                                "--reason", "Review again")
        self.assertEqual(twice[0], 1)
        self.assertIn("Only a pending handoff can be reviewed.", twice[1])
        final = self.change_cli("workshop", "en", (),
                                "--submit-handoff", "shift-current", "room-hall", "Resubmit",
                                "--as", "ada", "--org", "north-org", "--reason", "Final handoff")
        self.assertEqual(final[0], 1)
        self.assertIn("An approved handoff is final; submit a new shift for changes.", final[1])
        # A rejected handoff can be resubmitted as a fresh cycle.
        submitted = self.change_cli("workshop", "en", self.confirm(),
                                    "--submit-handoff", "shift-next", "room-hall",
                                    "Synthetic next handoff",
                                    "--as", "ada", "--org", "north-org",
                                    "--reason", "Synthetic handoff")
        self.assertEqual(submitted[0], 0, submitted[1])
        pending = self.change_cli("workshop", "en", (),
                                  "--submit-handoff", "shift-next", "room-hall", "Twice",
                                  "--as", "ada", "--org", "north-org", "--reason", "Duplicate")
        self.assertEqual(pending[0], 1)
        self.assertIn("That shift already awaits review.", pending[1])
        rejected = self.change_cli("workshop", "en", self.confirm(),
                                   "--review-handoff", "shift-next", "reject",
                                   "--reason", "Synthetic rejection")
        self.assertEqual(rejected[0], 0, rejected[1])
        resubmitted = self.change_cli("workshop", "en", self.confirm(),
                                      "--submit-handoff", "shift-next", "room-hall",
                                      "Synthetic corrected handoff",
                                      "--as", "ada", "--org", "north-org",
                                      "--reason", "Synthetic resubmission")
        self.assertEqual(resubmitted[0], 0, resubmitted[1])
        shown = self.read_cli("workshop")
        self.assertIn("shift-next: room-hall pending", shown.stdout)
        self.assertIn("shift-next", shown.stdout)
        # Incidents: open once, close once, within the grant's room scope.
        opened = self.change_cli("workshop", "en", self.confirm(),
                                 "--open-incident", "inc-door", "room-hall", "Synthetic door fault",
                                 "--as", "ada", "--org", "north-org", "--reason", "Synthetic report")
        self.assertEqual(opened[0], 0, opened[1])
        duplicate = self.change_cli("workshop", "en", (),
                                    "--open-incident", "inc-door", "room-hall", "Twice",
                                    "--as", "ada", "--org", "north-org", "--reason", "Duplicate")
        self.assertEqual(duplicate[0], 1)
        self.assertIn("That incident is already open.", duplicate[1])
        out_of_scope = self.change_cli("workshop", "en", (),
                                       "--open-incident", "inc-stage", "room-stage", "Out of scope",
                                       "--as", "ada", "--org", "north-org", "--reason", "Cross")
        self.assertEqual(out_of_scope[0], 1)
        self.assertIn("cross-scope", out_of_scope[1])
        closed = self.change_cli("workshop", "en", self.confirm(),
                                 "--close-incident", "inc-door",
                                 "--as", "ada", "--org", "north-org",
                                 "--reason", "Synthetic repair done")
        self.assertEqual(closed[0], 0, closed[1])
        again = self.change_cli("workshop", "en", (),
                                "--close-incident", "inc-door",
                                "--as", "ada", "--org", "north-org", "--reason", "Close again")
        self.assertEqual(again[0], 1)
        self.assertIn("That incident is not open.", again[1])
        # A closed incident can be reopened as a fresh cycle.
        reopened = self.change_cli("workshop", "en", self.confirm(),
                                   "--open-incident", "inc-door", "room-hall", "Synthetic recurrence",
                                   "--as", "ada", "--org", "north-org",
                                   "--reason", "Synthetic recurrence")
        self.assertEqual(reopened[0], 0, reopened[1])
        actions = [event["action"] for event in self.events("workshop")[base:]]
        self.assertEqual(actions, [
            "partner.handoff.reviewed",
            "partner.handoff.submitted",
            "partner.handoff.reviewed",
            "partner.handoff.submitted",
            "partner.incident.opened",
            "partner.incident.closed",
            "partner.incident.opened",
        ])

    def test_grant_lifecycle_bounds_and_revocation(self):
        base = len(self.events("workshop"))
        window = future(7)
        issued = self.change_cli("workshop", "en", self.confirm(),
                                 "--issue-grant", "frank", "operator",
                                 "--org", "north-org", "--room", "room-hall",
                                 "--expires", window,
                                 "--reason", "Synthetic temporary partner")
        self.assertEqual(issued[0], 0, issued[1])
        self.assertIn(f"Issue frank@north-org a operator grant, room room-hall, valid until "
                      f"{window}.", issued[1])
        shown = self.read_cli("workshop")
        self.assertIn(f"frank@north-org: operator, room room-hall, valid until {window}",
                      shown.stdout)
        # The bounded grant works inside its scope while it is active.
        acted = self.change_cli("workshop", "en", self.confirm(),
                                "--open-incident", "inc-frank", "room-hall", "Synthetic check",
                                "--as", "frank", "--org", "north-org",
                                "--reason", "Synthetic scoped action")
        self.assertEqual(acted[0], 0, acted[1])
        # Revocation is destructive and stops the scoped actions immediately.
        revoked = self.change_cli("workshop", "en", self.confirm(),
                                  "--revoke-grant", "frank", "--org", "north-org",
                                  "--reason", "Synthetic partner offboarding")
        self.assertEqual(revoked[0], 0, revoked[1])
        self.assertIn("Revoke the operator grant of frank@north-org, room room-hall. This "
                      "destructive change stops its scoped actions immediately.", revoked[1])
        denied = self.change_cli("workshop", "en", (),
                                 "--open-incident", "inc-frank-two", "room-hall", "Denied",
                                 "--as", "frank", "--org", "north-org", "--reason", "After revoke")
        self.assertEqual(denied[0], 1)
        self.assertIn("no active grant", denied[1])
        again = self.change_cli("workshop", "en", (),
                                "--revoke-grant", "frank", "--org", "north-org",
                                "--reason", "Revoke twice")
        self.assertEqual(again[0], 1)
        self.assertIn("That account has no active grant in this organization.", again[1])
        # A revoked slot accepts a fresh grant cycle; unknown rooms never do.
        reissued = self.change_cli("workshop", "en", self.confirm(),
                                   "--issue-grant", "frank", "operator", "--org", "north-org",
                                   "--reason", "Synthetic re-onboarding")
        self.assertEqual(reissued[0], 0, reissued[1])
        unknown_room = self.change_cli("workshop", "en", (),
                                       "--issue-grant", "gina", "operator", "--org", "north-org",
                                       "--room", "room-nowhere", "--reason", "Unknown room")
        self.assertEqual(unknown_room[0], 1)
        self.assertIn("No registered room with that ID in this solution.", unknown_room[1])
        past = self.change_cli("workshop", "en", (),
                               "--issue-grant", "gina", "operator", "--org", "north-org",
                               "--expires", "2026-07-01T00:00:00Z", "--reason", "Backdated")
        self.assertEqual(past[0], 1)
        self.assertIn("The expiry must be in the future.", past[1])
        events = self.events("workshop")
        self.assertEqual([event["action"] for event in events[base:]], [
            "partner.grant.issued",
            "partner.incident.opened",
            "partner.grant.revoked",
            "partner.grant.issued",
        ])
        self.assertEqual(events[base]["expires"], window)
        self.assertEqual(events[base]["room"], "room-hall")

    def test_dutch_ceremony_and_messages(self):
        self.grant("library", review=True)
        recorded = self.change_cli("library", "nl",
                                   (("Typ VASTLEGGEN om te bevestigen:", "VASTLEGGEN"),
                                    ("Beoordelingswachtzin: ", SECRET)),
                                   "--open-incident",
                                   "inc-nieuw", "room-loft", "Fictieve storing",
                                   "--as", "sam", "--org", "south-org",
                                   "--reason", "Fictieve melding")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Open incident inc-nieuw voor room-loft: Fictieve storing", recorded[1])
        self.assertIn("Wijziging vastgelegd.", recorded[1])
        denied = self.change_cli("library", "nl", (),
                                 "--display-command", "on", "room-loft",
                                 "--as", "sam", "--org", "north-org", "--reason", "Verkeerde org")
        self.assertEqual(denied[0], 1)
        self.assertIn("Het partneraccount heeft geen actief mandaat voor die organisatie",
                      denied[1])
        event = self.events("library")[-1]
        self.assertEqual(event["action"], "partner.incident.opened")
        self.assertEqual(event["reason"], "Fictieve melding")
        self.assertEqual(event["scope"], "synthetic-library")

    def test_mutations_require_a_reviewer_grant_in_this_solution(self):
        self.grant("library")
        denied = self.change_cli("library", "en", (),
                                 "--register-room", "room-new", "New room",
                                 "--reason", "Not a reviewer")
        self.assertEqual(denied[0], 1)
        self.assertIn("Access denied for this solution or action.", denied[1])
        self.assertEqual(len(self.events("library")), 8)

    def test_invalid_arguments_and_broken_storage_fail_closed(self):
        for options in (("--assign", "cart-9", "vehicle", "room-hall", "Bad kind"),
                        ("--issue-grant", "Bad-ID", "operator", "--org", "north-org"),
                        ("--issue-grant", "judy", "manager", "--org", "north-org"),
                        ("--issue-grant", "judy", "operator"),
                        ("--display-command", "dim", "room-hall", "--as", "ada",
                         "--org", "north-org"),
                        ("--display-command", "on", "room-hall"),
                        ("--review-handoff", "shift-current", "approve", "--as", "ada",
                         "--org", "north-org"),
                        ("--register-room", "room-x", "X", "--org", "north-org"),
                        ("--pair-device", "display-stage", "room-stage", "tomorrow",
                         "--as", "eve", "--org", "north-org"),
                        ("--unassign", "cart-1"),
                        ("--register-room", "room-x"),
                        ("--register-room", "room-x", "X", "--register-group", "group-y", "Y")):
            with self.subTest(options=options):
                result = self.read_cli("workshop", *options, "--reason", "Synthetic argument check")
                if result.returncode != 2:
                    result = self.read_cli("workshop", *options)
                self.assertEqual(result.returncode, 2, result.stderr)
        stray = self.read_cli("workshop", "--reason", "No operation")
        self.assertEqual(stray.returncode, 2)
        self.assertIn("Supply exactly one change", stray.stderr)

        # A journal event from another solution's scope makes the journal
        # unreadable: the workspace fails closed rather than mixing scopes.
        journal = self.base / "workshop" / "partner-operations-events.json"
        events = json.loads(journal.read_text(encoding="utf-8"))
        events.append({**events[0], "scope": "synthetic-library"})
        journal.write_text(json.dumps(events), encoding="utf-8")
        corrupt = self.read_cli("workshop")
        self.assertEqual(corrupt.returncode, 1)
        self.assertIn("Partner journal could not be read or recorded.", corrupt.stderr)
        events.pop()
        journal.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")

        # A broken local adapter fails the device-touching surfaces closed,
        # while governance changes that never touch a device keep working.
        adapter = self.base / "workshop" / "partner-operations-devices.json"
        good = adapter.read_text(encoding="utf-8")
        adapter.write_text("{}", encoding="utf-8")
        broken_read = self.read_cli("workshop")
        self.assertEqual(broken_read.returncode, 1)
        self.assertIn("Local device adapter could not be read.", broken_read.stderr)
        broken_pair = self.change_cli("workshop", "en", (),
                                      "--pair-device", "display-stage", "room-stage", future(1),
                                      "--as", "eve", "--org", "north-org", "--reason", "Broken")
        self.assertEqual(broken_pair[0], 1)
        self.assertIn("Local device adapter could not be read.", broken_pair[1])
        base = len(self.events("workshop"))
        governance = self.change_cli("workshop", "en", self.confirm(),
                                     "--register-group", "group-beta", "Beta",
                                     "--reason", "Synthetic group")
        self.assertEqual(governance[0], 0, governance[1])
        self.assertEqual(len(self.events("workshop")), base + 1)
        adapter.write_text(good, encoding="utf-8")

    def test_conflicting_update_is_refused(self):
        # The plan is made before the ceremony; a journal that grows during
        # the ceremony is a conflicting update and nothing is recorded.
        command, env = self.command("workshop", "en", "--register-room", "room-new", "New room",
                                    "--reason", "Synthetic expansion")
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
            journal = self.base / "workshop" / "partner-operations-events.json"
            events = json.loads(journal.read_text(encoding="utf-8"))
            events.append({"actor": "probe", "reason": "Conflict probe", "action": UNIT_REGISTERED,
                           "unit": "room-probe", "kind": "room", "name": "Probe",
                           "scope": "synthetic-workshop", "outcome": "success",
                           "time": "2026-08-01T00:00:00Z"})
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
            self.assertIn("The partner journal changed. Inspect it again before recording.",
                          transcript)
            # Only the probe event landed; the interrupted registration did not.
            events = self.events("workshop")
            self.assertEqual(len(events), 29)
            self.assertEqual(events[-1]["unit"], "room-probe")
            shown = self.read_cli("workshop")
            self.assertIn("room-probe: Probe", shown.stdout)
            self.assertNotIn("room-new", shown.stdout)
        finally:
            os.close(master)
            if pid is not None:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)


class CatalogContract(unittest.TestCase):
    def test_block_catalogs_are_bilingual_and_paired(self):
        english, dutch = BLOCK_CATALOGS["en"], BLOCK_CATALOGS["nl"]
        self.assertEqual(english.keys(), dutch.keys())
        placeholders = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                self.assertEqual(placeholders(english[key]), placeholders(dutch[key]))

    def test_examples_load_and_match_the_documented_contract(self):
        for solution, name in (("workshop", "Workshop"), ("library", "Library")):
            directory = ROOT / "examples" / solution
            config = json.loads((directory / "partner-operations.json").read_text(encoding="utf-8"))
            self.assertEqual(config["name"], name)
            self.assertEqual(sorted(config), ["devices", "events", "mode", "name", "readers",
                                              "reviewers", "scope", "version"])
            self.assertEqual(config["mode"], "synthetic-test-only")
            events = json.loads((directory / "partner-operations-events.json").read_text(encoding="utf-8"))
            self.assertIsInstance(events, list)
            self.assertTrue(events)
            devices = json.loads((directory / "partner-operations-devices.json").read_text(encoding="utf-8"))
            for device in devices:
                self.assertEqual(sorted(device), ["id", "kind", "online"])


if __name__ == "__main__":
    unittest.main()
