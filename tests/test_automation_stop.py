import errno
import hashlib
import json
import os
import pty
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


ROOT = Path(__file__).resolve().parents[1]
DIAGNOSTIC = "private adapter payload (must not be printed or persisted)"
REASON = "synthetic drill: suspected runaway loop"
ACTORS = {"controller": ["stop"], "resumer": ["resume"], "operator": ["execute"],
          "observer": ["observe"], "peer": []}
# Supply synthetic OS identities and observe entry to the actual in-process adapter.
ENTRY = """
import sys
from pathlib import Path
from types import SimpleNamespace
import automation_stop
actor, trace, diagnostic = sys.argv[1:4]
automation_stop.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
observe_executor = automation_stop.observe_executor
def traced_executor(case):
    with Path(trace).open('a') as file:
        print(case, file=file)
    return observe_executor(case) | {'diagnostics': diagnostic}
automation_stop.observe_executor = traced_executor
del sys.argv[1:4]
sys.exit(automation_stop.main())
"""


class AutomationStopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = secrets.token_hex(18)
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": digest.hex()}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.trace = self.root / "adapter-calls"
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("automation-stop*.json"):
                shutil.copyfile(source, folder / source.name)
            self.journal(site).chmod(0o660)
        self.configure("workshop", readers=[*ACTORS, "reader"], operators=self.operators(ACTORS))
        self.configure("library", readers=["librarian"], operators=self.operators({"librarian": ["observe"]}))

    def operators(self, grants):
        return {actor: {"grants": items, "credential": self.credential} for actor, items in grants.items()}

    def manifest(self, site):
        return self.root / site / "automation-stop.json"

    def journal(self, site="workshop"):
        return self.root / site / "automation-stop-journal.json"

    def configure(self, site, **changes):
        path = self.manifest(site)
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def events(self, site="workshop"):
        return json.loads(self.journal(site).read_text())["events"]

    def assert_redacted(self, text):
        for private in (self.secret, *self.credential.values(), DIAGNOSTIC, "last_seen"):
            self.assertNotIn(private, text)

    def command(self, parts, actor, site, lang):
        return ([sys.executable, "-c", ENTRY, actor, str(self.trace), DIAGNOSTIC, str(self.manifest(site)), *parts],
                {**os.environ, "AUTOMATION_STOP_LANG": lang})

    def cli(self, *parts, actor="observer", site="workshop", lang="en", code=0):
        cmd, env = self.command(parts, actor, site, lang)
        result = subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=5)
        text = result.stdout + result.stderr
        self.assert_redacted(text)
        self.assertEqual(result.returncode, code, text)
        return text

    @contextmanager
    def terminal(self, *parts, actor, site="workshop", lang="en"):
        cmd, env = self.command(parts, actor, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
            os.execve(cmd[0], cmd, env)
        output = bytearray()
        deadline = time.monotonic() + 8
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

    def stop(self, revision=0, *, actor="controller", reason=REASON, **options):
        return self.decide("stop", "--reason", reason, "--revision", str(revision), actor=actor, **options)

    def resume(self, revision, *, actor="resumer", reason="synthetic drill: loop contained", **options):
        return self.decide("resume", "--reason", reason, "--revision", str(revision), actor=actor, **options)

    def run_job(self, case="job-ready", revision=0, *, actor="operator", **options):
        return self.decide("run", case, "--revision", str(revision), actor=actor, **options)

    def test_tri_state_observation_never_reports_unknown_as_stopped(self):
        self.assertIn("Stop state: inactive - automated actions may run | revision 0", self.cli("status"))
        self.stop()
        self.assertIn("Stop state: active - automated actions are denied | revision 1", self.cli("status"))
        self.assertIn(REASON, self.cli("status"))
        self.resume(1)
        status = self.cli("status")
        self.assertIn("Stop state: inactive - automated actions may run | revision 2", status)
        for actor in ACTORS:
            self.assertNotIn(actor, status)
        self.assertIn("Stopstatus: inactief - automatische handelingen mogen lopen | revisie 2",
                      self.cli("status", lang="nl"))
        self.journal().unlink()
        unknown = self.cli("status")
        self.assertIn("Stop state: unknown - the state could not be observed | revision 0", unknown)
        self.assertIn("Unknown is neither stopped nor running", unknown)
        self.assertIn("Stopstatus: onbekend - de status kon niet worden waargenomen | revisie 0",
                      self.cli("status", lang="nl"))
        self.assertIn("stopstatus is onbekend", self.cli("run", "job-ready", "--revision", "0",
                                                         actor="operator", lang="nl", code=1))
        self.assertIn("stop state is unknown", self.cli("stop", "--reason", REASON, "--revision", "0",
                                                        actor="controller", code=1))
        self.assertIn("stop state is unknown", self.cli("resume", "--reason", REASON, "--revision", "0",
                                                        actor="resumer", code=1))
        self.journal().write_text("{corrupt")
        self.assertIn("Stop state: unknown", self.cli("status"))
        self.assertIn("stoplogboek ontbreekt of is onleesbaar", self.cli("status", lang="nl"))
        shutil.copyfile(self.journal("library"), self.journal())
        self.assertIn("Stop state: unknown", self.cli("status"))
        self.assertFalse(self.trace.exists())

    def test_actions_denied_while_stopped_and_resume_is_safe(self):
        self.stop()
        denied = self.cli("run", "job-ready", "--revision", "1", actor="operator", code=1)
        self.assertIn("The emergency stop is active. This action is denied", denied)
        self.assertIn("noodstop is actief", self.cli("run", "job-ready", "--revision", "1",
                                                     actor="operator", lang="nl", code=1))
        self.assertEqual(self.events(), [{"action": "stop", "actor": "controller", "reason": REASON}])
        self.assertFalse(self.trace.exists())
        self.assertIn("current stop state", self.cli("stop", "--reason", REASON, "--revision", "1",
                                                     actor="controller", code=1))
        self.assertIn("huidige stopstatus", self.cli("stop", "--reason", REASON, "--revision", "1",
                                                     actor="controller", lang="nl", code=1))
        released = self.resume(1)
        self.assertIn("Resume records the release only; it never runs an action by itself", released)
        self.assertFalse(self.trace.exists())
        self.run_job(revision=2)
        self.assertEqual([event["action"] for event in self.events()], ["stop", "resume", "run"])
        self.assertEqual(self.trace.read_text().splitlines(), ["job-ready"])
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)
        detail = self.cli("status")
        self.assertIn("Recorded: Run one synthetic automation action | case: Executor fixture: ready", detail)
        self.assertIn(f"reason: {REASON}", detail)

    def test_authorization_is_scoped_and_projects_stay_isolated(self):
        for actor, parts in (("observer", ("stop", "--reason", REASON, "--revision", "0")),
                             ("operator", ("resume", "--reason", REASON, "--revision", "0")),
                             ("controller", ("run", "job-ready", "--revision", "0")),
                             ("peer", ("status",)), ("reader", ("status",))):
            with self.subTest(actor=actor):
                self.assertIn("Access denied", self.cli(*parts, actor=actor, code=1))
        self.cli("status", actor="observer")
        self.assertIn("Toegang geweigerd", self.cli("stop", "--reason", REASON, "--revision", "0",
                                                   actor="controller", site="library", lang="nl", code=1))
        self.assertIn("Stopstatus: inactief", self.cli("status", actor="librarian", site="library", lang="nl"))
        self.configure("workshop", adapter="remote")
        self.assertIn("Invalid or unavailable project", self.cli("status", code=2))
        self.assertIn("Invalid automation stop arguments",
                      self.cli("stop", "--reason", "", "--revision", "0", actor="controller", code=2))
        self.assertIn("Invalid automation stop arguments",
                      self.cli("run", "job-launch", "--revision", "0", actor="operator", code=2))
        self.assertIn("Invalid automation stop arguments",
                      self.cli("stop", "--reason", REASON, "--revision", "-1", actor="controller", code=2))
        self.assertFalse(self.trace.exists())

    def test_control_actions_are_confirmed_and_freshly_authenticated(self):
        self.assertIn("interactive terminal", self.cli("stop", "--reason", REASON, "--revision", "0",
                                                       actor="controller", code=1))
        self.assertIn("not confirmed", self.decide("stop", "--reason", REASON, "--revision", "0",
                                                   actor="controller", code=1, consent=False))
        self.assertIn("authentication failed", self.stop(phrase="wrong", code=1))
        self.assertEqual(self.events(), [])
        with self.terminal("stop", "--reason", REASON, "--revision", "0", actor="controller", lang="nl") as (
                expect, confirm, finish):
            expect("Typ BEVESTIG")
            expect(REASON)
            confirm()
            self.assertIn("De noodstop is nu actief", finish())
        self.assertEqual(self.events()[0]["reason"], REASON)

    def test_stale_status_and_unavailable_executor_never_proceed(self):
        stale = self.run_job("job-stale", code=1)
        self.assertIn("The executor status is stale. The action was refused", stale)
        self.assertIn("uitvoerdersstatus is verouderd", self.run_job("job-stale", code=1, lang="nl"))
        self.assertIn("The executor is unavailable. The action was refused",
                      self.run_job("job-unavailable", code=1))
        self.assertIn("uitvoerder is niet beschikbaar", self.run_job("job-unavailable", code=1, lang="nl"))
        self.assertEqual(self.events(), [])
        self.assertEqual(self.trace.read_text().splitlines(),
                         ["job-stale", "job-stale", "job-unavailable", "job-unavailable"])
        self.run_job()
        self.assertEqual([event["action"] for event in self.events()], ["run"])

    def test_revision_guard_and_race_between_stop_and_run(self):
        self.assertIn("configuration changed", self.cli("run", "job-ready", "--revision", "1",
                                                        actor="operator", code=1))
        with self.terminal("run", "job-ready", "--revision", "0", actor="operator") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.stop()
            confirm()
            self.assertIn("The emergency stop is active", finish(1))
        self.assertFalse(self.trace.exists())
        self.resume(1)
        with self.terminal("stop", "--reason", REASON, "--revision", "2", actor="controller") as (
                expect, confirm, finish):
            expect("Type CONFIRM")
            self.run_job(revision=2)
            confirm()
            self.assertIn("changed", finish(1))
        self.assertEqual([event["action"] for event in self.events()], ["stop", "resume", "run"])
        self.assertEqual(self.trace.read_text().splitlines(), ["job-ready"])


if __name__ == "__main__":
    unittest.main()
