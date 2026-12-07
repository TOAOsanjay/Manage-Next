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
BEFORE = "2030-01-01T10:00:00Z"
DUE = "2030-01-01T11:00:00Z"
# Pin only the clock and OS identity lookup for isolated synthetic accounts.
ENTRY = """
import sys
from pathlib import Path
from types import SimpleNamespace
import publications
actor, now = sys.argv[1:3]
publications.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
publications._now = lambda: publications._instant(Path(now[1:]).read_text() if now.startswith('@') else now)
del sys.argv[1:3]
sys.exit(publications.main())
"""


class PublicationsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = secrets.token_hex(18)
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": digest.hex()}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("publication*.json"):
                shutil.copyfile(source, folder / source.name)
            self.configure(site, readers=["writer", "editor", "operator", "reader"], operators={
                "writer": {"grants": ["author", "review"], "credential": self.credential},
                "editor": {"grants": ["review"], "credential": self.credential},
                "operator": {"grants": ["schedule", "publish"], "credential": self.credential},
            })

    def config(self, site):
        return self.root / site / "publications.json"

    def configure(self, site, **changes):
        config = self.config(site)
        config.write_text(json.dumps(json.loads(config.read_text()) | changes))

    def journal(self, site="workshop"):
        return self.root / site / "publication-journal.json"

    def events(self, site="workshop"):
        return json.loads(self.journal(site).read_text())["events"]

    def assert_private(self, text):
        for private in (self.secret, *self.credential.values()):
            self.assertNotIn(private, text)

    def command(self, parts, actor, site, lang, now):
        return ([sys.executable, "-c", ENTRY, actor, now, str(self.config(site)), *parts],
                {**os.environ, "PUBLICATIONS_LANG": lang})

    def cli(self, *parts, actor="reader", site="workshop", lang="en", now=BEFORE, code=0):
        command, env = self.command(parts, actor, site, lang, now)
        result = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=5)
        text = result.stdout + result.stderr
        self.assert_private(text)
        self.assertEqual(result.returncode, code, text)
        return text

    @contextmanager
    def terminal(self, *parts, actor, site="workshop", lang="en", now=BEFORE):
        command, env = self.command(parts, actor, site, lang, now)
        pid, master = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
            os.execve(command[0], command, env)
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

        def send(answer):
            os.write(master, (answer + "\n").encode())

        def confirm(phrase=None):
            prompt, password, word = (("Typ BEVESTIG", "Voer de oefenwachtzin", "BEVESTIG") if lang == "nl"
                                      else ("Type CONFIRM", "Re-enter the exercise passphrase", "CONFIRM"))
            expect(prompt)
            send(word)
            expect(password)
            send(self.secret if phrase is None else phrase)

        def finish():
            nonlocal waited
            while read():
                pass
            _, status = os.waitpid(pid, 0)
            waited = True
            text = output.decode()
            self.assert_private(text)
            return os.waitstatus_to_exitcode(status), text

        try:
            yield expect, send, confirm, finish
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def decide(self, *parts, code=0, **options):
        with self.terminal(*parts, **options) as (_, _, confirm, finish):
            confirm()
            status, text = finish()
        self.assertEqual(status, code, text)
        return text

    def draft(self, key, channel, site):
        return ("draft", key, "--channel", channel, "--copy", str(self.root / site / "publication-copy.json"))

    def schedule_item(self, key, channel, *, site="workshop", lang="en"):
        opts = {"site": site, "lang": lang}
        self.decide(*self.draft(key, channel, site), actor="writer", **opts)
        self.decide("submit", key, "--revision", "1", actor="writer", **opts)
        reviewed = self.decide("approve", key, "--revision", "2", actor="editor", **opts)
        self.decide("schedule", key, "--revision", "3", "--at", DUE, actor="operator", **opts)
        return reviewed

    def test_bilingual_operator_paths_and_exact_due_boundary(self):
        for site, channel, lang, english, dutch, outcome, early in (
                ("workshop", "notice-board", "en", "Practice tools are ready", "Oefengereedschap staat klaar",
                 "Published locally", "has not arrived"),
                ("library", "catalog-board", "nl", "Practice reading shelf", "Oefenboekenplank",
                 "Lokaal gepubliceerd", "nog niet aangebroken")):
            with self.subTest(site=site):
                reviewed = self.schedule_item("practice", channel, site=site, lang=lang)
                self.assertIn(english, reviewed)
                self.assertIn(dutch, reviewed)
                dispatch = ("dispatch", "practice", "--revision", "4")
                self.assertIn(early, self.cli(*dispatch, actor="operator", site=site, lang=lang, code=1,
                                              now="2030-01-01T10:59:59Z"))
                self.assertEqual(len(self.events(site)), 4)
                self.assertIn(outcome, self.decide(*dispatch, actor="operator", site=site, lang=lang, now=DUE))
                shown = self.cli("show", "practice", site=site, lang=lang)
                self.assertIn(outcome, shown)
                self.assertIn(f"synthetic-{site}/{channel}/practice", shown)
                self.assertIn(DUE, shown)
                self.assertIn(english if lang == "en" else dutch, self.cli("list", site=site, lang=lang))
                self.assert_private(self.journal(site).read_text())
        self.journal("library").write_bytes(self.journal().read_bytes())
        self.assertIn("inconsistent", self.cli("list", site="library", code=1))

    def test_independent_review_permissions_refusals_and_credential_protection(self):
        draft = self.draft("practice", "notice-board", "workshop")
        self.assertIn("Access denied", self.cli("list", actor="outsider", code=1))
        self.assertIn("Access denied", self.cli(*draft, code=1))
        self.assertIn("interactive terminal", self.cli(*draft, actor="writer", code=1))
        with self.terminal(*draft, actor="writer") as (expect, send, _, finish):
            expect("Type CONFIRM")
            send("no")
            code, output = finish()
        self.assertEqual(code, 1, output)
        self.assertIn("Not confirmed", output)
        wrong = secrets.token_hex(18)
        with self.terminal(*draft, actor="writer", lang="nl") as (_, _, confirm, finish):
            confirm(wrong)
            code, output = finish()
        self.assertEqual(code, 1, output)
        self.assertIn("Authenticatie mislukt", output)
        self.assertNotIn(wrong, output)
        self.assertEqual(self.events(), [])
        self.decide(*draft, actor="writer")
        self.assertIn("already exists", self.cli(*draft, actor="writer", code=1))
        self.decide("submit", "practice", "--revision", "1", actor="writer")
        for action in ("approve", "reject"):
            self.assertIn("different operator", self.cli(action, "practice", "--revision", "2", actor="writer", code=1))
        self.decide("reject", "practice", "--revision", "2", actor="editor")
        self.assertIn("Rejected", self.cli("show", "practice"))
        self.assertIn("current state", self.cli("schedule", "practice", "--revision", "3", "--at", DUE,
                                                actor="operator", code=1))
        raw = self.journal().read_text()
        self.assert_private(raw)
        self.assertNotIn(wrong, raw)
        self.configure("workshop", channels={"notice-board": {"provider": "remote", "credential": self.secret}})
        self.assertIn("Only the local test provider", self.cli("list", code=2))
        self.assertEqual(raw, self.journal().read_text())

    def test_stale_revision_and_confirmation_conflict(self):
        self.decide(*self.draft("practice", "notice-board", "workshop"), actor="writer")
        submit = ("submit", "practice", "--revision", "1")
        copy = self.root / "library" / "publication-copy.json"
        with self.terminal(*submit, actor="writer") as (expect, _, confirm, finish):
            expect("Type CONFIRM")
            self.decide("edit", "practice", "--revision", "1", "--copy", str(copy), actor="writer")
            confirm()
            code, output = finish()
        self.assertEqual(code, 1, output)
        self.assertIn("changed", output)
        self.assertIn("changed", self.cli(*submit, actor="writer", code=1))
        self.decide("submit", "practice", "--revision", "2", actor="writer")
        approve = ("approve", "practice", "--revision", "3")
        with self.terminal(*approve, actor="editor") as (expect, _, confirm, finish):
            expect("Practice reading shelf")
            config = json.loads(self.config("workshop").read_text())
            config["operators"]["editor"]["grants"] = []
            self.configure("workshop", operators=config["operators"])
            confirm()
            code, output = finish()
        self.assertEqual(code, 1, output)
        self.assertIn("configuration changed", output)
        self.assertEqual([event["command"] for event in self.events()], ["draft", "edit", "submit"])

    def test_provider_failure_and_refusal_are_terminal_without_receipt(self):
        for channel, result, outcome in (("closed-board", "refused", "refused the publication"),
                                         ("offline-board", "failed", "could not publish")):
            self.schedule_item(channel, channel)
            dispatch = ("dispatch", channel, "--revision", "4")
            text = self.decide(*dispatch, actor="operator", now=DUE, code=1)
            self.assertIn(outcome if result == "refused" else "provider failed", text)
            self.assertEqual(self.events()[-1]["data"], {"result": result, "receipt": None})
            self.assertNotIn("Local receipt", self.cli("show", channel))
            self.assertIn("current state", self.cli("dispatch", channel, "--revision", "5", actor="operator",
                                                    now=DUE, code=1))

    def test_concurrent_dispatch_and_duplicate_copy_under_another_id(self):
        self.schedule_item("practice", "notice-board")
        self.schedule_item("alias", "notice-board")
        options = {"actor": "operator", "now": DUE}
        with (self.terminal("dispatch", "practice", "--revision", "4", **options) as first,
              self.terminal("dispatch", "alias", "--revision", "4", **options) as second):
            for expect, _, _, _ in (first, second):
                expect("Type CONFIRM")
            first[2]()
            second[2]()
            results = [terminal[3]() for terminal in (first, second)]
        self.assertEqual(sorted(code for code, _ in results), [0, 1], results)
        self.assertIn("already published", next(text for code, text in results if code))
        delivery, = (event for event in self.events() if event["command"] == "dispatch")
        self.assertIn("changed", self.cli("dispatch", delivery["key"], "--revision", "4", **options, code=1))
        self.assertIn("current state", self.cli("dispatch", delivery["key"], "--revision", "5", **options, code=1))

    def test_schedule_validation_and_deadline_expires_during_confirmation(self):
        self.decide(*self.draft("practice", "notice-board", "workshop"), actor="writer")
        self.decide("submit", "practice", "--revision", "1", actor="writer")
        self.decide("approve", "practice", "--revision", "2", actor="editor")
        args = ("schedule", "practice", "--revision", "3", "--at")
        self.assertIn("UTC timestamp", self.cli(*args, "2030-01-01T11:00:00+00:00", actor="operator", code=2))
        self.assertIn("future", self.cli(*args, BEFORE, actor="operator", code=1))
        clock = self.root / "clock"
        clock.write_text(BEFORE)
        with self.terminal(*args, DUE, actor="operator", now=f"@{clock}") as (expect, _, confirm, finish):
            expect("Type CONFIRM")
            clock.write_text(DUE)
            confirm()
            code, output = finish()
        self.assertEqual(code, 1, output)
        self.assertIn("future", output)
        self.assertEqual(len(self.events()), 3)
