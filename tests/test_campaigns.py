import errno
import hashlib
import json
import os
import pty
import re
import select
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BEFORE = "2030-01-01T10:00:00Z"
EXPIRES = "2030-01-01T10:00:10Z"
ENTRY = """
import sys
from types import SimpleNamespace
import campaigns
actor, now = sys.argv[1:3]
campaigns.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
campaigns.now_utc = lambda: campaigns._instant(now)
del sys.argv[1:3]
sys.exit(campaigns.main())
"""


class CampaignsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = "synthetic private passphrase"
        salt = bytes(16)
        verification = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": verification.hex()}

    def fixture(self, path, language):
        path.mkdir()
        self.language, self.root = language, path
        self.solution = path / "solution.json"
        self.journal = path / "journal.json"
        self.policy = path / "rights.json"
        self.measurements = path / "measurements.json"
        self.scope = {"en": "workshop", "nl": "library"}[language]
        audience = ["test-amber", "test-bee", "test-coral", "test-dove"]
        copy = {"en": {"title": "Open evening", "body": "Join the open evening."},
                "nl": {"title": "Open avond", "body": "Kom naar de open avond."}}

        def operator(*grants):
            return {"grants": list(grants), "credential": self.credential}

        operators = {"writer": operator("author", "preview", "review"), "reviewer": operator("review", "preview"),
                     "dispatcher": operator("deliver"), "reporter": operator("results", "audit"),
                     "privacy": operator("rights")}
        people = {s: {"actor": s.removeprefix("test-"), "language": language, "credential": self.credential}
                  for s in audience}
        self.settings = dict(version=1, name=self.scope.title(), journal=self.journal.name, readers=list(operators),
                             mode="synthetic-test-only", scope=self.scope, operators=operators, recipients=people,
                             confirmation_seconds=10, erasure_policy=self.policy.name, measurements=self.measurements.name,
                             campaigns={name: dict(kind=kind, channel=channel, author="writer", copy=copy,
                                                   audience=audience, provider={"type": "local-test", "behavior": behavior})
                                        for name, kind, channel, behavior in (
                                            ("invite", "referral", self.scope, "accept"),
                                            ("fail", "campaign", "offline", "fail"),
                                            ("refuse", "campaign", "closed", "refuse"))})
        self.save(self.solution, self.settings)
        self.save(self.journal, {"scope": self.scope, "events": []})
        self.save(self.policy, {"synthetic_erasures": ["test-coral"]})

    @staticmethod
    def save(path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    def command(self, parts, actor, now):
        return ([sys.executable, "-c", ENTRY, actor, now, str(self.solution), *parts],
                {**os.environ, "CAMPAIGNS_LANG": self.language})

    def cli(self, *parts, actor, now=BEFORE, code=0):
        command, env = self.command(parts, actor, now)
        result = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=4)
        text = result.stdout + result.stderr
        self.assertEqual(result.returncode, code, text)
        return text

    @contextmanager
    def terminal(self, *parts, actor, now=BEFORE):
        command, env = self.command(parts, actor, now)
        pid, master = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
            os.execve(command[0], command, env)
        output = bytearray()
        deadline, waited = time.monotonic() + 6, False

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

        def send(answer):
            os.write(master, (answer + "\n").encode())

        def authenticate():
            expect(self.local("Type CONFIRM", "Typ BEVESTIG"))
            send(self.local("CONFIRM", "BEVESTIG"))
            expect(self.local("Re-enter the exercise passphrase", "Voer de oefenwachtzin"))
            send(self.secret)

        def finish(code):
            nonlocal waited
            while read():
                pass
            _, status = os.waitpid(pid, 0)
            waited = True
            transcript = output.decode()
            self.assertNotIn(self.secret, transcript)
            self.assertEqual(os.waitstatus_to_exitcode(status), code, transcript)
            return transcript

        try:
            yield expect, send, authenticate, finish
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def local(self, en, nl):
        return en if self.language == "en" else nl

    def write(self, *parts, actor, now=BEFORE, code=0, token=None):
        with self.terminal(*parts, actor=actor, now=now) as (expect, send, authenticate, finish):
            authenticate()
            if token is not None:
                expect(self.local("Enter the local confirmation code", "Voer de lokale bevestigingscode in"))
                send(token)
            return finish(code)

    def revision(self, campaign):
        preview = self.cli("preview", campaign, actor="reviewer")
        self.assertIn("[en] Open evening", preview)
        self.assertIn("[nl] Open avond", preview)
        self.assertNotIn("test-amber", preview)
        return re.search(r"[a-f0-9]{64}", preview)[0]

    def approve(self, campaign):
        revision = self.revision(campaign)
        args = (campaign, "--revision", revision)
        self.assertIn(self.local("independent approval", "onafhankelijke goedkeuring"),
                      self.cli("dispatch", *args, actor="dispatcher", code=1))
        self.write("submit", *args, actor="writer")
        self.assertIn(self.local("cannot approve their own", "mag de eigen campagne niet goedkeuren"),
                      self.cli("approve", *args, actor="writer", code=1))
        self.write("approve", *args, actor="reviewer")
        return args

    def subscribe(self, campaign, actor, *options, now=BEFORE):
        response = self.write("subscribe", campaign, *options, actor=actor, now=now)
        self.assertIn(self.local("Open evening", "Open avond"), response)
        return re.search(r"code: ([a-f0-9]{32})", response, re.IGNORECASE)[1]

    def confirm(self, campaign, actor, token, *, now=BEFORE):
        response = self.write("confirm", campaign, actor=actor, now=now, token=token)
        self.assertIn(self.local("Subscription confirmed", "Aanmelding bevestigd"), response)
        self.assertNotIn(token, response)
        self.assertNotIn(token, self.journal.read_text())

    def test_referrals_consent_handoff_and_duplicate_deliveries_in_both_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            for language in ("en", "nl"):
                with self.subTest(language=language):
                    self.fixture(Path(tmp) / language, language)
                    args = self.approve("invite")
                    self.assertIn(self.local("not authorized", "niet bevoegd"),
                                  self.cli("results", "invite", actor="amber", code=1))
                    self.assertIn(self.local("not authorized", "niet bevoegd"),
                                  self.cli("subscribe", "invite", actor="reviewer", code=1))
                    expired = self.subscribe("invite", "amber")
                    self.assertIn(self.local("Awaiting subscription", "Wacht op bevestiging"),
                                  self.cli("subscription", "invite", actor="amber"))
                    self.assertIn(self.local("No confirmed recipients", "Geen bevestigde ontvangers"),
                                  self.cli("dispatch", *args, actor="dispatcher", code=1))
                    self.assertIn(self.local("confirmation has expired", "bevestiging is verlopen"),
                                  self.cli("confirm", "invite", actor="amber", now=EXPIRES, code=1))
                    fresh = self.subscribe("invite", "amber", now=EXPIRES)
                    self.assertIn(self.local("does not match", "hoort niet bij"),
                                  self.write("confirm", "invite", actor="amber", now=EXPIRES, token=expired, code=1))
                    self.confirm("invite", "amber", fresh, now=EXPIRES)
                    share = self.cli("referral-code", "invite", actor="amber", now=EXPIRES)
                    code = re.search(r"([a-f0-9]{32})", share)[1]
                    bee = self.subscribe("invite", "bee", "--referral", code, now=EXPIRES)
                    self.confirm("invite", "bee", bee, now=EXPIRES)
                    coral = self.subscribe("invite", "coral", now=EXPIRES)
                    self.confirm("invite", "coral", coral, now=EXPIRES)
                    self.assertIn(self.local("does not authorize this handoff", "staat deze overdracht niet toe"),
                                  self.cli("erase", actor="bee", code=1))
                    self.assertIn(self.local("Data has not been erased", "Gegevens zijn niet verwijderd"),
                                  self.write("erase", actor="coral", now=EXPIRES))
                    self.assertIn(self.local("delivery is blocked", "aflevering is geblokkeerd"),
                                  self.cli("subscription", "invite", actor="coral", now=EXPIRES))
                    self.assertIn("test-coral", self.cli("rights", actor="privacy"))
                    self.assertNotIn("test-coral", self.cli("rights", actor="reporter", code=1))

                    # Stop a formerly eligible recipient and confirm a new one while dispatch awaits authorization.
                    dove = self.subscribe("invite", "dove", now=EXPIRES)
                    with self.terminal("dispatch", *args, actor="dispatcher", now=EXPIRES) as (expect, _, auth, finish):
                        expect(self.local("Type CONFIRM", "Typ BEVESTIG"))
                        self.assertIn(self.local("Opted out", "Afgemeld"),
                                      self.write("opt-out", "invite", actor="bee", now=EXPIRES))
                        self.confirm("invite", "dove", dove, now=EXPIRES)
                        auth()
                        finish(0)
                    report = self.cli("results", "invite", actor="reporter", now=EXPIRES)
                    self.assertIn(self.local("1 accepted, 0 refused, 0 failed", "1 geaccepteerd, 0 geweigerd, 0 mislukt"), report)
                    self.assertIn(self.local("1 unique confirmed referrals", "1 unieke bevestigde doorverwijzingen"), report)
                    self.assertIn(self.local("measurement missing; not zero", "meting ontbreekt; dit is geen nul"), report)
                    self.write("dispatch", *args, actor="dispatcher", now=EXPIRES)
                    self.assertIn(self.local("already have a recorded attempt", "al een poging vastgelegd"),
                                  self.cli("dispatch", *args, actor="dispatcher", now=EXPIRES, code=1))
                    attempts = [e["data"]["results"] for e in json.loads(self.journal.read_text())["events"]
                                if e["command"] == "dispatch"]
                    self.assertEqual(attempts, [{"test-amber": "accepted"}, {"test-dove": "accepted"}])
                    self.assertIn(self.local("nothing was issued", "er is niets uitgegeven"),
                                  self.cli("reward", "invite", actor="reviewer", code=1))
                    audit = self.cli("audit", actor="reporter")
                    for action in ("approve:invite", "dispatch:invite", "opt-out:invite", "erase"):
                        self.assertIn(f"campaigns.{action}", audit)
                    for private in (fresh, bee, dove, code, "test-coral", self.secret):
                        self.assertNotIn(private, audit)

    def test_provider_failure_refusal_and_sourced_measurements_in_both_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            for language in ("en", "nl"):
                with self.subTest(language=language):
                    self.fixture(Path(tmp) / language, language)
                    for campaign, counters in (
                        ("fail", self.local("0 accepted, 0 refused, 1 failed", "0 geaccepteerd, 0 geweigerd, 1 mislukt")),
                        ("refuse", self.local("0 accepted, 1 refused, 0 failed", "0 geaccepteerd, 1 geweigerd, 0 mislukt")),
                    ):
                        args = self.approve(campaign)
                        self.confirm(campaign, "amber", self.subscribe(campaign, "amber"))
                        self.assertIn(self.local("refused or failed", "geweigerd of mislukt"),
                                      self.write("dispatch", *args, actor="dispatcher", code=1))
                        self.assertIn(counters, self.cli("results", campaign, actor="reporter"))
                        self.assertIn(self.local("already have a recorded attempt", "al een poging vastgelegd"),
                                      self.cli("dispatch", *args, actor="dispatcher", code=1))
                    export = dict(mode="synthetic-test-only", scope=self.scope,
                                  campaigns={"refuse": dict(revision=args[-1], observed_at=BEFORE, conversions=0)})
                    self.save(self.measurements, export)
                    actual = self.cli("results", "refuse", actor="reporter")
                    self.assertIn(self.local("0 conversions, observed", "0 conversies, waargenomen"), actual)
                    self.assertIn(self.local("measurement missing", "meting ontbreekt"),
                                  self.cli("results", "fail", actor="reporter"))
                    export["campaigns"]["refuse"]["revision"] = "0" * 64
                    self.save(self.measurements, export)
                    self.assertIn(self.local("another revision", "een andere revisie"),
                                  self.cli("results", "refuse", actor="reporter"))
                    self.save(self.measurements, export | {"scope": "foreign"})
                    self.assertIn(self.local("unavailable or invalid", "ongeldig of niet beschikbaar"),
                                  self.cli("results", "refuse", actor="reporter"))
                    self.assertEqual([e["outcome"] for e in json.loads(self.cli("audit", actor="reporter"))
                                      if e["action"].startswith("campaigns.dispatch:")], ["failed", "failed"])

    def test_revision_and_solution_scope_are_enforced(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.fixture(Path(tmp) / "en", "en")
            args = self.approve("invite")
            self.confirm("invite", "amber", self.subscribe("invite", "amber"))
            old = self.settings["campaigns"]["invite"]["copy"]["en"]["body"]
            self.settings["campaigns"]["invite"]["copy"]["en"]["body"] = "Different copy."
            self.save(self.solution, self.settings)
            self.assertIn("revision or available audience changed", self.cli("dispatch", *args, actor="dispatcher", code=1))
            amended = self.approve("invite")
            self.assertNotEqual(args[-1], amended[-1])
            self.assertIn("No confirmed recipients", self.cli("dispatch", *amended, actor="dispatcher", code=1))
            self.assertIn("private terminal", self.cli("opt-out", "invite", actor="amber", code=1))
            self.assertIn("Not subscribed", self.cli("subscription", "invite", actor="amber"))
            self.settings["campaigns"]["invite"]["copy"]["en"]["body"] = old
            self.settings["campaigns"]["invite"]["provider"]["type"] = "external"
            self.save(self.solution, self.settings)
            self.assertIn("Invalid synthetic campaign solution", self.cli("preview", "invite", actor="reviewer", code=2))
            self.settings["campaigns"]["invite"]["provider"]["type"] = "local-test"
            self.save(self.solution, self.settings)
            self.save(self.journal, {"scope": "foreign", "events": []})
            self.assertIn("journal is unavailable", self.cli("preview", "invite", actor="reviewer", code=1))

    def test_missing_rights_policy_is_reported_specifically(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.fixture(Path(tmp) / "en", "en")
            self.policy.unlink()
            self.assertIn("does not authorize this handoff", self.cli("erase", actor="coral", code=1))
            self.assertNotIn("source or journal is unavailable", self.cli("erase", actor="coral", code=1))
            self.policy.write_text("not json")
            self.assertIn("does not authorize this handoff", self.cli("erase", actor="coral", code=1))


if __name__ == "__main__":
    unittest.main()
