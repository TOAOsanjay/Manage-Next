"""Acceptance suite for the Rust-native solution-onboarding addon (issue #139).

The block is delivered directly in Rust (`rust/crates/addon-onboarding`,
binary `mn-onboarding`); this suite is its judge and runs on every backend
because the harness command map resolves `onboarding` to the addon binary.
Synthetic identities are supplied through the debug-build-only
`MN_ONBOARDING_ACTOR` seam - the direct analogue of the `pwd.getpwuid` patch
the Python CLI suites use. Build the binary with `cargo build` in `rust/`.

Every acceptance line of the issue maps to a test:
- solution-configured workflow + progress ........ test_inspection_is_scoped...
- prerequisite checks (enforced, incomplete) ..... test_prerequisites_explicit...
- retries, progress preserved across failures .... test_retry_preserves_progress...
- explicit completion (never implicit) ........... test_prerequisites_explicit...
- approved skip rules + skip denial .............. test_prerequisites_explicit...
                                                  + test_retry_preserves_progress...
- verification/publication kept separate ......... test_inspection_is_scoped...
                                                  + test_advance_requires_grant...
- scoped access, denied paths .................... test_inspection_is_scoped...
                                                  + test_advance_requires_grant...
- stale state .................................... test_stale_state_and_concurrent...
- cross-solution access .......................... test_inspection_is_scoped...
- unavailable register ........................... test_inspection_is_scoped...
- product ownership + policy before sensitive .... test_advance_requires_grant...
"""

import errno
import hashlib
import json
import os
import pty
import re
import secrets
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from string import Formatter
from uuid import uuid4

import harness

ROOT = Path(__file__).resolve().parents[1]
CATALOGS = {lang: json.loads((ROOT / "locales" / f"solution-onboarding.{lang}.json").read_text(encoding="utf-8"))
            for lang in ("en", "nl")}

GRANTED = {"guide": ["advance"], "helper": ["advance"]}
# Step ids of the seeded workshop plan (examples/workshop/solution-onboarding.json).
INVENTORY = "0b1c2d3e4f5a60718293a4b5c6d7e8f1"
ACCOUNTS = "1c2d3e4f5a60718293a4b5c6d7e8f1a2"
MAIL_CHOICE = "2d3e4f5a60718293a4b5c6d7e8f1a2b3"
CREDENTIALS = "3e4f5a60718293a4b5c6d7e8f1a2b3c4"
ACTIVATION = "4f5a60718293a4b5c6d7e8f1a2b3c4d5"
TOUR = "5a60718293a4b5c6d7e8f1a2b3c4d5e6"
LIBRARY_STEP = "b2c3d4e5f6a708192a3b4c5d6e7f8091"


class SolutionOnboardingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = secrets.token_hex(18)
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": digest.hex()}
        harness.rust_binary("mn-onboarding")  # fail fast with a build hint

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("*onboarding*.json"):
                shutil.copyfile(source, folder / source.name)
            self.journal(site).chmod(0o660)
        self.configure("workshop", readers=[*GRANTED, "reader"], operators=self.operators(GRANTED))
        self.configure("library", readers=["librarian"], operators=self.operators({"librarian": ["advance"]}))

    # --- fixtures -------------------------------------------------------

    def operators(self, grants):
        return {actor: {"grants": items, "credential": self.credential} for actor, items in grants.items()}

    def manifest(self, site):
        return self.root / site / "solution-onboarding.json"

    def journal(self, site="workshop"):
        return self.root / site / "onboarding-journal.json"

    def configure(self, site, **changes):
        path = self.manifest(site)
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def plan(self, site="workshop"):
        return json.loads(self.manifest(site).read_text())["onboarding"]

    def configure_plan(self, mutate, site="workshop"):
        plan = self.plan(site)
        mutate(plan)
        self.configure(site, onboarding=plan)

    def progress(self, site="workshop"):
        return json.loads(self.journal(site).read_text())["progress"]

    def write_progress(self, progress, site="workshop"):
        scope = json.loads(self.manifest(site).read_text())["scope"]
        self.journal(site).write_text(json.dumps({"scope": scope, "progress": progress}, indent=2) + "\n")
        self.journal(site).chmod(0o660)

    def seed_events(self, step_id, events, site="workshop"):
        progress = self.progress(site)
        progress[step_id] = events
        self.write_progress(progress, site)

    def attempt(self, outcome, reason="Synthetic exercise attempt.", actor="exercise-operator"):
        return {"action": "attempt", "actor": actor, "outcome": outcome, "reason": reason}

    def completed(self, step_id, site="workshop"):
        """Bring a step to `done` directly in the journal (exercise seeding)."""
        self.seed_events(step_id, [self.attempt("completed")], site)

    def restore_workshop(self):
        for name in ("solution-onboarding.json", "onboarding-journal.json"):
            shutil.copyfile(ROOT / "examples" / "workshop" / name, self.root / "workshop" / name)
        self.journal().chmod(0o660)
        self.configure("workshop", readers=[*GRANTED, "reader"], operators=self.operators(GRANTED))

    # --- invocation -----------------------------------------------------

    def command(self, parts, actor, site, lang):
        return (harness.block_command("onboarding", self.manifest(site), *parts),
                {**os.environ, "MN_ONBOARDING_ACTOR": actor, "SOLUTION_ONBOARDING_LANG": lang,
                 "MN_ROOT": str(ROOT)})

    def assert_redacted(self, text):
        for private in (self.secret, *self.credential.values()):
            self.assertNotIn(private, text)
        self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", text))

    def cli(self, *parts, actor="reader", site="workshop", lang="en", code=0):
        cmd, env = self.command(parts, actor, site, lang)
        result = subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=10)
        text = result.stdout + result.stderr
        self.assert_redacted(text)
        self.assertEqual(result.returncode, code, text)
        for name in (*GRANTED, "librarian", "reader", "stranger", "exercise-operator"):
            self.assertNotIn(name, text)
        return text

    @contextmanager
    def terminal(self, *parts, actor, site="workshop", lang="en"):
        cmd, env = self.command(parts, actor, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
            os.execve(cmd[0], cmd, env)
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

        def expect(text):
            while text.encode() not in output:
                self.assertTrue(read(), output.decode(errors="replace"))

        def confirm(phrase=None, *, consent=True):
            word, prompt = (("BEVESTIG", "Voer de oefenwachtzin") if lang == "nl"
                            else ("CONFIRM", "Re-enter the exercise passphrase"))
            expect(f"Typ {word}" if lang == "nl" else f"Type {word}")
            os.write(master, (word + "\n" if consent else "no\n").encode())
            if consent:
                expect(prompt)
                os.write(master, ((self.secret if phrase is None else phrase) + "\n").encode())

        def finish(code=0):
            nonlocal waited
            while read():
                pass
            _, status = os.waitpid(pid, 0)
            waited = True
            text = output.decode()
            self.assert_redacted(text)
            self.assertEqual(os.waitstatus_to_exitcode(status), code, text)
            return text

        try:
            yield expect, confirm, finish
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def decide(self, *parts, phrase=None, consent=True, code=0, **options):
        with self.terminal(*parts, **options) as (_, confirm, finish):
            confirm(phrase, consent=consent)
            return finish(code)

    # --- inspection, scopes, languages ----------------------------------

    def test_inspection_is_scoped_and_bilingual(self):
        listing = self.cli("list")
        self.assertIn("Solution onboarding for Workshop (workshop)", listing)
        # The progress register states the separation from verification and
        # publication decisions on every view.
        self.assertIn("Progress never decides verification or publication", listing)
        for step, state, revision in ((INVENTORY, "Completed", "revision 1"),
                                      (ACCOUNTS, "Failed", "revision 1"),
                                      (MAIL_CHOICE, "Not started", "revision 0"),
                                      (TOUR, "Not started", "revision 0")):
            self.assertIn(f"{step} | ", listing)
            line = listing.split(step)[1].splitlines()[0]
            self.assertIn(state, line)
            self.assertIn(revision, line)
        # Plan order is preserved in the listing.
        self.assertLess(listing.index(INVENTORY), listing.index(ACCOUNTS))
        self.assertLess(listing.index(MAIL_CHOICE), listing.index(ACTIVATION))
        detail = self.cli("show", INVENTORY)
        self.assertIn("Prerequisites: none", detail)
        self.assertIn("Recorded: attempt (completed)", detail)
        self.assertIn("Reason: Service inventory reviewed against the approved plan.", detail)
        tour = self.cli("show", TOUR)
        self.assertIn("Approved skip rule: this step may be skipped with a recorded reason", tour)
        self.assertIn("Prerequisites: Inventory the services of this solution (Completed)", tour)
        activation = self.cli("show", ACTIVATION)
        self.assertIn("Sensitive step: completion requires a typed confirmation", activation)
        self.assertIn("Record the mail provisioning choice (Not started)", activation)
        self.assertIn("Walk the product tour (Not started)", activation)
        # Seeded reasons stay in the journal; actor identities never surface.
        self.assertNotIn("exercise-operator", detail)
        # Denied and unknown paths.
        self.assertIn("no such step", self.cli("show", uuid4().hex, code=1))
        self.assertIn("Access denied", self.cli("list", actor="stranger", code=1))
        self.assertIn("Access denied", self.cli("list", site="library", code=1))
        # The library solution has no approved plan: nothing is tracked or
        # advanced, and its journal is never read.
        library_before = self.journal("library").read_bytes()
        for parts in (("list",), ("show", LIBRARY_STEP), ("next",),
                      ("advance", f"{LIBRARY_STEP}:1", "--outcome", "completed", "--reason", "r"),
                      ("skip", f"{LIBRARY_STEP}:1", "--reason", "r")):
            self.assertIn("approved plan",
                          self.cli(*parts, site="library", actor="librarian", code=1))
        self.assertEqual(self.journal("library").read_bytes(), library_before)
        # Cross-scope isolation: a foreign journal is refused, never read.
        shutil.copyfile(self.journal("library"), self.journal())
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.journal().unlink()
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.restore_workshop()
        # A step outside the approved plan invalidates the register.
        progress = self.progress()
        progress[uuid4().hex] = [self.attempt("completed")]
        self.write_progress(progress)
        self.assertIn("register is unavailable", self.cli("list", code=1))
        # Verification verdicts and publication decisions have no field to
        # live in: an event carrying one makes the register unavailable.
        self.restore_workshop()
        progress = self.progress()
        progress[INVENTORY][0]["verification"] = "pass"
        self.write_progress(progress)
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.restore_workshop()
        progress = self.progress()
        progress[INVENTORY].append(self.attempt("failed"))
        self.write_progress(progress)
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.restore_workshop()
        # A non-synthetic mode invalidates the whole configuration.
        self.configure("workshop", mode="live")
        self.assertIn("Invalid or unavailable solution configuration", self.cli("list", code=2))
        self.restore_workshop()
        # Bilingual listing.
        dutch = self.cli("list", lang="nl")
        self.assertIn("Oplossingsonboarding voor Workshop (workshop)", dutch)
        self.assertIn("Voltooid", dutch)
        self.assertIn("Mislukt", dutch)
        self.assertIn("Niet gestart", dutch)

    # --- next view --------------------------------------------------------

    def test_next_requires_grant_and_never_writes(self):
        self.assertIn("Access denied", self.cli("next", code=1))
        self.assertIn("Access denied", self.cli("next", site="library", code=1))
        view = self.cli("next", actor="guide")
        # The failed step stays eligible (retry) and the skippable tour is
        # ready; steps behind the failed prerequisite are not.
        self.assertIn(ACCOUNTS, view)
        self.assertIn(TOUR, view)
        body = view.split("Excluded:")[0]
        for blocked in (INVENTORY, MAIL_CHOICE, CREDENTIALS, ACTIVATION):
            self.assertNotIn(blocked, body)
        self.assertIn("Excluded: 3 waiting on prerequisites, 1 already finished.", view)
        # Completing the prerequisite opens the sensitive steps.
        self.completed(ACCOUNTS)
        view = self.cli("next", actor="helper")
        for ready in (MAIL_CHOICE, CREDENTIALS, TOUR):
            self.assertIn(ready, view.split("Excluded:")[0])
        self.assertIn("Excluded: 1 waiting on prerequisites, 2 already finished.", view)
        # The view never writes.
        before = self.journal().read_bytes()
        self.cli("next", actor="guide")
        self.assertEqual(self.journal().read_bytes(), before)

    # --- authorization, confirmation, fresh authentication ----------------

    def test_advance_requires_grant_confirmation_and_fresh_auth(self):
        # Non-sensitive completion needs the grant but no ceremony.
        text = self.cli("advance", f"{ACCOUNTS}:1", "--outcome", "completed",
                        "--reason", "Fresh synthetic batch prepared.", actor="guide")
        self.assertIn("progress recorded; verification and publication remain separate decisions", text)
        self.assertEqual(self.progress()[ACCOUNTS][-1],
                         {"action": "attempt", "actor": "guide", "outcome": "completed",
                          "reason": "Fresh synthetic batch prepared."})
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)
        target = f"{MAIL_CHOICE}:0"
        self.assertIn("Access denied",
                      self.cli("advance", target, "--outcome", "completed", "--reason", "r", code=1))
        self.assertIn("Access denied",
                      self.cli("advance", target, "--outcome", "completed", "--reason", "r",
                               actor="stranger", code=1))
        self.assertIn("Access denied",
                      self.cli("advance", target, "--outcome", "completed", "--reason", "r",
                               site="library", actor="guide", code=1))
        before = self.journal().read_bytes()
        # No trusted terminal: refused before any confirmation is read.
        self.assertIn("interactive terminal",
                      self.cli("advance", target, "--outcome", "completed", "--reason", "r",
                               actor="guide", code=1))
        self.assertIn("not confirmed",
                      self.decide("advance", target, "--outcome", "completed", "--reason", "r",
                                  actor="guide", code=1, consent=False))
        self.assertIn("authentication failed",
                      self.decide("advance", target, "--outcome", "completed", "--reason", "r",
                                  actor="guide", code=1, phrase="wrong"))
        self.assertEqual(self.journal().read_bytes(), before)
        # A sensitive completion in Dutch uses the Dutch confirmation word.
        dutch = self.decide("advance", target, "--outcome", "completed",
                            "--reason", "Mailkeuze vastgelegd.", actor="guide", lang="nl")
        self.assertIn("voortgang vastgelegd; verificatie en publicatie blijven aparte besluiten", dutch)
        # Argument grammar (argparse parity): exit 2 without touching the journal.
        for parts in ((MAIL_CHOICE, "--outcome", "completed", "--reason", "r"),
                      (f"{MAIL_CHOICE}:01", "--outcome", "completed", "--reason", "r"),
                      (f"{MAIL_CHOICE.upper()}:0", "--outcome", "completed", "--reason", "r"),
                      (target, "--outcome", "completed"),
                      (target, "--reason", "r"),
                      (target, "--outcome", "published", "--reason", "r"),
                      (target, "--outcome", "verified", "--reason", "r"),
                      (target, "--outcome", "completed", "--reason", " "),
                      (target, "--outcome", "completed", "--reason", "x" * 241),
                      (target, f"{TOUR}:0", "--outcome", "completed", "--reason", "r"),
                      (target, "--outcome", "completed", "--reason", "r", "--limit", "2"),
                      (target, "--outcome", "completed", "--outcome", "failed", "--reason", "r")):
            self.assertIn("Invalid solution onboarding arguments",
                          self.cli("advance", *parts, actor="guide", code=2))
        # Skips carry no outcome flag.
        self.assertIn("Invalid solution onboarding arguments",
                      self.cli("skip", f"{TOUR}:0", "--outcome", "completed", "--reason", "r",
                               actor="guide", code=2))

    # --- prerequisites, explicit completion, skip rules -------------------

    def test_prerequisites_explicit_completion_and_approved_skips(self):
        # Incomplete prerequisites refuse both outcomes, without ceremony.
        self.assertIn("prerequisites are incomplete",
                      self.cli("advance", f"{ACTIVATION}:0", "--outcome", "completed",
                               "--reason", "eager", actor="guide", code=1))
        self.assertIn("prerequisites are incomplete",
                      self.cli("advance", f"{MAIL_CHOICE}:0", "--outcome", "failed",
                               "--reason", "blocked upstream", actor="guide", code=1))
        self.assertNotIn(MAIL_CHOICE, self.progress())
        # Skip denial: only steps the approved plan marks skippable may be
        # skipped; the denial needs no ceremony and writes nothing.
        self.assertIn("skipping this step is not approved",
                      self.cli("skip", f"{CREDENTIALS}:0", "--reason", "Not needed.",
                               actor="guide", code=1))
        self.assertNotIn(CREDENTIALS, self.progress())
        # Explicit completion only: finishing the prerequisite does not
        # complete the dependent step.
        self.cli("advance", f"{ACCOUNTS}:1", "--outcome", "completed",
                 "--reason", "Fresh synthetic batch prepared.", actor="guide")
        line = self.cli("list").split(MAIL_CHOICE)[1].splitlines()[0]
        self.assertIn("Not started", line)
        # The approved skip rule, behind confirmation and fresh auth.
        self.assertIn("approved skip recorded; dependent steps treat it as satisfied",
                      self.decide("skip", f"{TOUR}:0", "--reason", "The group knows the product.",
                                  actor="guide"))
        self.assertEqual(self.progress()[TOUR],
                         [{"action": "skip", "actor": "guide",
                           "reason": "The group knows the product."}])
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)
        # Sensitive completions behind the ceremony.
        self.assertIn("progress recorded",
                      self.decide("advance", f"{MAIL_CHOICE}:0", "--outcome", "completed",
                                  "--reason", "External mailserver chosen with synthetic mailbox.",
                                  actor="guide"))
        self.assertIn("progress recorded",
                      self.decide("advance", f"{CREDENTIALS}:0", "--outcome", "completed",
                                  "--reason", "Scoped intake finished; no credential values recorded.",
                                  actor="helper"))
        # The activation gate opens only now: completed, completed, skipped.
        view = self.cli("next", actor="guide")
        self.assertIn(ACTIVATION, view.split("Excluded:")[0])
        self.assertIn("Excluded: 0 waiting on prerequisites, 5 already finished.", view)
        self.assertIn("progress recorded",
                      self.decide("advance", f"{ACTIVATION}:0", "--outcome", "completed",
                                  "--reason", "Activation gate passed on synthetic evidence.",
                                  actor="guide"))
        listing = self.cli("list")
        for step in (INVENTORY, ACCOUNTS, MAIL_CHOICE, CREDENTIALS, ACTIVATION):
            self.assertIn("Completed", listing.split(step)[1].splitlines()[0])
        self.assertIn("Skipped", listing.split(TOUR)[1].splitlines()[0])
        # A finished plan offers nothing more.
        final = self.cli("next", actor="guide")
        self.assertIn("No steps are eligible to advance now.", final)
        self.assertIn("Excluded: 0 waiting on prerequisites, 6 already finished.", final)

    # --- retries, terminal states, preserved progress ---------------------

    def test_retry_preserves_progress_and_terminal_states(self):
        # A recorded failure preserves every other step's progress.
        self.assertIn("failure recorded; earlier progress is preserved",
                      self.cli("advance", f"{ACCOUNTS}:1", "--outcome", "failed",
                               "--reason", "Second synthetic batch expired too.", actor="guide"))
        self.assertEqual(len(self.progress()[ACCOUNTS]), 2)
        self.assertEqual(len(self.progress()[INVENTORY]), 1)
        # Retry completes at the new revision; the failure trail stays visible.
        self.cli("advance", f"{ACCOUNTS}:2", "--outcome", "completed",
                 "--reason", "Third batch prepared.", actor="guide")
        record = self.progress()[ACCOUNTS]
        self.assertEqual([event["outcome"] for event in record], ["failed", "failed", "completed"])
        detail = self.cli("show", ACCOUNTS)
        self.assertEqual(detail.count("Recorded: attempt (failed)"), 2)
        self.assertIn("Recorded: attempt (completed)", detail)
        # Terminal states: repeating the completion is a safe no-op, any
        # other write is refused without ceremony.
        before = self.journal().read_bytes()
        self.assertIn("unchanged",
                      self.cli("advance", f"{ACCOUNTS}:3", "--outcome", "completed",
                               "--reason", "repeat", actor="guide"))
        self.assertEqual(self.journal().read_bytes(), before)
        self.assertIn("already finished",
                      self.cli("advance", f"{ACCOUNTS}:3", "--outcome", "failed",
                               "--reason", "late failure", actor="guide", code=1))
        self.assertIn("already finished",
                      self.cli("skip", f"{ACCOUNTS}:3", "--reason", "late skip",
                               actor="guide", code=1))
        self.assertEqual(self.journal().read_bytes(), before)
        # A repeated skip is a safe no-op at any revision.
        self.decide("skip", f"{TOUR}:0", "--reason", "Known product.", actor="guide")
        self.assertIn("unchanged",
                      self.cli("skip", f"{TOUR}:9", "--reason", "repeat", actor="guide"))
        self.assertEqual(len(self.progress()[TOUR]), 1)
        # Dependency failure: an unwritable register reports unavailable,
        # loses nothing, and the same retry finishes after repair.
        folder = self.root / "workshop"
        before = self.journal().read_bytes()
        folder.chmod(0o550)
        try:
            self.assertIn("register is unavailable",
                          self.cli("advance", f"{CREDENTIALS}:0", "--outcome", "failed",
                                   "--reason", "Disk exercise.", actor="guide", code=1))
            self.assertEqual(self.journal().read_bytes(), before)
            self.assertNotIn(CREDENTIALS, self.progress())
        finally:
            folder.chmod(0o750)
        self.assertIn("failure recorded",
                      self.cli("advance", f"{CREDENTIALS}:0", "--outcome", "failed",
                               "--reason", "Disk exercise.", actor="guide"))
        self.assertEqual(self.progress()[CREDENTIALS][-1]["outcome"], "failed")

    # --- stale state and concurrency --------------------------------------

    def test_stale_state_and_concurrent_confirmation(self):
        # A stale revision refuses before any ceremony.
        self.assertIn("changed since inspection",
                      self.cli("advance", f"{ACCOUNTS}:5", "--outcome", "completed",
                               "--reason", "stale", actor="guide", code=1))
        self.cli("advance", f"{ACCOUNTS}:1", "--outcome", "completed",
                 "--reason", "Fresh batch.", actor="guide")
        # A competing completion lands first; the waiting command re-decides
        # under the lock and reports the safe no-op instead of writing twice.
        with self.terminal("advance", f"{MAIL_CHOICE}:0", "--outcome", "completed",
                           "--reason", "first operator", actor="guide") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.decide("advance", f"{MAIL_CHOICE}:0", "--outcome", "completed",
                        "--reason", "second operator", actor="helper")
            confirm()
            self.assertIn("unchanged", finish())
        self.assertEqual(len(self.progress()[MAIL_CHOICE]), 1)
        self.assertEqual(self.progress()[MAIL_CHOICE][0]["reason"], "second operator")
        # Revoking the grant while confirming refuses the action after
        # reauthentication: the configuration is reloaded under the lock.
        with self.terminal("advance", f"{CREDENTIALS}:0", "--outcome", "completed",
                           "--reason", "before revocation", actor="guide") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.configure("workshop", operators=self.operators({"helper": ["advance"]}))
            confirm()
            self.assertIn("changed since inspection", finish(1))
        self.assertNotIn(CREDENTIALS, self.progress())
        # Editing the approved plan while confirming refuses as well.
        with self.terminal("advance", f"{CREDENTIALS}:0", "--outcome", "completed",
                           "--reason", "before plan edit", actor="helper") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.configure_plan(lambda plan: plan["steps"][3].update(name="Renamed intake step"))
            confirm()
            self.assertIn("changed since inspection", finish(1))
        self.assertNotIn(CREDENTIALS, self.progress())

    # --- catalog parity ----------------------------------------------------

    def test_language_parity(self):
        english, dutch = CATALOGS["en"], CATALOGS["nl"]
        self.assertEqual(english.keys(), dutch.keys())
        placeholders = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertEqual(placeholders(english[key]), placeholders(dutch[key]))


if __name__ == "__main__":
    unittest.main()
