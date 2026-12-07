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


ROOT = Path(__file__).resolve().parents[1]
DIAGNOSTIC = "private adapter payload (must not be printed or persisted)"
ACTORS = {"requester": ["request", "approve"], "peer": ["request"],
          "reviewer": ["approve"], "executor": ["execute"]}
# Supply synthetic OS identities and observe entry to the actual in-process adapter.
ENTRY = """
import sys
from pathlib import Path
from types import SimpleNamespace
import work_requests
actor, trace, diagnostic = sys.argv[1:4]
work_requests.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
inspect_sample = work_requests.inspect_sample
def traced_sample(case):
    with Path(trace).open('a') as file:
        print(case, file=file)
    return inspect_sample(case) | {'diagnostics': diagnostic, 'extra_check': 'passed'}
work_requests.inspect_sample = traced_sample
del sys.argv[1:4]
sys.exit(work_requests.main())
"""


class WorkRequestsTest(unittest.TestCase):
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
        self.token = secrets.token_hex(16)
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("work-request*.json"):
                shutil.copyfile(source, folder / source.name)
            self.journal(site).chmod(0o660)
        self.configure("workshop", readers=[*ACTORS, "reader"], operators=self.operators(ACTORS))
        self.configure("library", readers=["librarian"], operators=self.operators({"librarian": ["request"]}))

    def operators(self, grants):
        return {actor: {"grants": items, "credential": self.credential} for actor, items in grants.items()}

    def manifest(self, site):
        return self.root / site / "work-requests.json"

    def journal(self, site="workshop"):
        return self.root / site / "work-request-journal.json"

    def configure(self, site, **changes):
        path = self.manifest(site)
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def assert_redacted(self, text, *, output=True):
        for private in (self.secret, *self.credential.values(), self.token, DIAGNOSTIC, "extra_check"):
            self.assertNotIn(private, text)
        if output:
            self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", text))

    def command(self, parts, actor, site, lang):
        return ([sys.executable, "-c", ENTRY, actor, str(self.trace), DIAGNOSTIC, str(self.manifest(site)), *parts],
                {**os.environ, "WORK_REQUESTS_LANG": lang})

    def cli(self, *parts, actor="reader", site="workshop", lang="en", code=0):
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

    def submit(self, case="sample-complete", *, token=None, actor="requester", **options):
        text = self.decide("submit", case, "--token", token or self.token, actor=actor, **options)
        return self.public_id(text)

    def public_id(self, text):
        match = re.search(r"\b[0-9a-f]{32}\b", text)
        self.assertIsNotNone(match, text)
        return match.group()

    def test_submit_replay_conflict_and_project_isolation(self):
        args = ("submit", "sample-complete", "--token", self.token)
        first = self.submit()
        self.assertEqual(self.public_id(self.cli(*args, actor="requester")), first)
        self.assertIn("different check", self.cli("submit", "sample-partial", "--token", self.token,
                                                 actor="requester", code=1))
        self.assertIn("Awaiting approval", self.cli("show", first))
        self.assertNotIn("requester", self.cli("show", first))
        self.assertIn("Access denied", self.cli("list", site="library", code=1))
        self.assertIn("Access denied", self.cli("cancel", first, "--revision", "1", actor="requester",
                                                site="library", code=1))
        self.assertIn("Geen opdrachten", self.cli("list", site="library", actor="librarian", lang="nl"))
        self.assertIn("bestaat niet", self.cli("show", first, site="library", actor="librarian", lang="nl", code=1))
        second = self.submit(site="library", actor="librarian", lang="nl")
        self.assertNotEqual(first, second)
        self.assertNotIn(second, self.cli("list"))
        self.assertEqual(set(json.loads(self.journal().read_text())["requests"]), {first})
        self.assertFalse(self.trace.exists())
        shutil.copyfile(self.journal("library"), self.journal())
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.assertIn("Access denied", self.cli("list", actor="librarian", code=1))
        self.journal().unlink()
        self.assertIn("register is unavailable", self.cli(*args, actor="requester", code=1))
        self.assertFalse(self.journal().exists())
        self.configure("workshop", adapter="remote")
        self.assertIn("Invalid or unavailable project", self.cli("list", code=2))
        self.assertIn("Invalid work request arguments", self.cli("submit", "deploy", "--token", self.token,
                                                                  actor="requester", code=2))

    def test_approval_is_independent_fresh_and_revocable(self):
        key = self.submit()
        rev1, rev2, rev3 = ((key, "--revision", str(i)) for i in (1, 2, 3))
        self.assertIn("current state", self.cli("run", *rev1, actor="executor", code=1))
        self.assertIn("different operator", self.cli("approve", *rev1, actor="requester", code=1))
        self.assertIn("interactive terminal", self.cli("approve", *rev1, actor="reviewer", code=1))
        self.assertIn("not confirmed", self.decide("approve", *rev1, actor="reviewer", code=1, consent=False))
        self.assertIn("authentication failed", self.decide("approve", *rev1, actor="reviewer", code=1, phrase="wrong"))
        self.assertIn("Awaiting approval", self.cli("show", key))
        self.decide("approve", *rev1, actor="reviewer")
        self.assertIn("Access denied", self.cli("run", *rev2, actor="reviewer", code=1))
        self.assertIn("Access denied", self.cli("cancel", *rev2, actor="peer", code=1))
        with self.terminal("run", *rev2, actor="executor") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.decide("revoke", *rev2, actor="reviewer", lang="nl")
            confirm()
            self.assertIn("current state", finish(1))
        self.assertIn("Goedkeuring ingetrokken", self.cli("show", key, lang="nl"))
        self.assertFalse(self.trace.exists())
        self.decide("approve", *rev3, actor="reviewer", lang="nl")
        rev4 = (key, "--revision", "4")
        self.assertIn("changed", self.cli("run", *rev2, actor="executor", code=1))
        with self.terminal("run", *rev4, actor="executor", lang="nl") as (expect, confirm, finish):
            expect("Typ BEVESTIG")
            self.configure("workshop", operators=self.operators(ACTORS | {"reviewer": []}))
            confirm()
            self.assertIn("gewijzigd", finish(1))
        self.assertIn("heeft dit projectrecht niet meer", self.cli("run", *rev4, actor="executor", lang="nl", code=1))
        self.assertFalse(self.trace.exists())

    def test_bilingual_outcomes_and_cancellation(self):
        cases = (("sample-complete", "Completed", "Voltooid", 2),
                 ("sample-partial", "Partial result", "Gedeeltelijk resultaat", 1),
                 ("sample-unavailable", "Result unavailable", "Resultaat niet beschikbaar", 0))
        for lang in ("en", "nl"):
            for case, en, nl, verified in cases:
                with self.subTest(lang=lang, case=case):
                    token = secrets.token_hex(16)
                    key = self.submit(case, token=token, lang=lang)
                    self.decide("approve", key, "--revision", "1", actor="reviewer", lang=lang)
                    final = self.decide("run", key, "--revision", "2", actor="executor", lang=lang)
                    state = en if lang == "en" else nl
                    self.assertIn(f"| {state} |", final)
                    detail = self.cli("show", key, lang=lang)
                    self.assertIn(f"| {state} |", detail)
                    self.assertIn(f"{verified} of 2" if lang == "en" else f"{verified} van 2", detail)
                    self.assertIn("Run local synthetic check" if lang == "en" else "Lokale fictieve controle uitvoeren", detail)
                    self.assertNotIn("executor", detail)
                    self.assertNotIn(token, detail)
                    self.assertNotIn(token, self.journal().read_text())
                    self.assertEqual(self.public_id(self.cli("submit", case, "--token", token, actor="requester",
                                                            lang=lang)), key)
                    self.cli("run", key, "--revision", "3", actor="executor", lang=lang, code=1)
                    self.cli("cancel", key, "--revision", "3", actor="requester", lang=lang, code=1)
                    self.assertIn(f"| {state} |", self.cli("list", lang=lang))
            key = self.submit(token=secrets.token_hex(16), lang=lang)
            self.decide("approve", key, "--revision", "1", actor="reviewer", lang=lang)
            self.decide("cancel", key, "--revision", "2", actor="requester", lang=lang)
            self.cli("run", key, "--revision", "3", actor="executor", lang=lang, code=1)
            self.assertIn("Cancelled before execution" if lang == "en" else "Geannuleerd vóór uitvoering",
                          self.cli("show", key, lang=lang))
        self.assertEqual(self.trace.read_text().splitlines(), [row[0] for row in cases] * 2)
        self.assert_redacted(self.journal().read_text(), output=False)
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)

    def test_concurrent_submission_and_cancel_versus_run(self):
        args = ("submit", "sample-complete", "--token", self.token)
        with self.terminal(*args, actor="requester") as (expect, confirm, finish):
            expect("Type CONFIRM")
            key = self.submit()
            confirm()
            replay = finish()
            self.assertIn("already submitted", replay)
            self.assertEqual(self.public_id(replay), key)
        self.decide("approve", key, "--revision", "1", actor="reviewer")
        race = (key, "--revision", "2")
        with self.terminal("run", *race, actor="executor") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.decide("cancel", *race, actor="requester")
            confirm()
            self.assertIn("current state", finish(1))
        self.assertFalse(self.trace.exists())
        key = self.submit(token=secrets.token_hex(16))
        self.decide("approve", key, "--revision", "1", actor="reviewer")
        race = (key, "--revision", "2")
        with self.terminal("cancel", *race, actor="requester") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.decide("run", *race, actor="executor")
            confirm()
            self.assertIn("current state", finish(1))
        self.assertIn("Completed", self.cli("show", key))
        self.assertEqual(self.trace.read_text().splitlines(), ["sample-complete"])
