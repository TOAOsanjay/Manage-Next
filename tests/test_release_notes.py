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
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from auditlog import _read_snapshot


ROOT = Path(__file__).resolve().parents[1]
# Substitute only OS account lookup for isolated synthetic identities.
ENTRY = """
import sys
from types import SimpleNamespace
import release_notes
actor = sys.argv.pop(1)
release_notes.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
sys.exit(release_notes.main())
"""


class ReleaseNotesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = secrets.token_hex(18)
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": verifier.hex()}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir(mode=0o700)
            for path in (ROOT / "examples" / site).glob("release-note*.json"):
                shutil.copyfile(path, folder / path.name)
            shutil.copyfile(ROOT / "examples" / site / "release-note-artifact.txt", self.artifact(site))
            self.journal(site).chmod(0o600)
            config = self.config(site)
            data = json.loads(config.read_text())
            data.update(readers=["writer", "reviewer", "publisher", "withdrawer", "reader"], operators={
                name: {"grants": grants, "credential": self.credential} for name, grants in {
                    "writer": ["author", "review"], "reviewer": ["review"], "publisher": ["publish"],
                    "withdrawer": ["withdraw"],
                }.items()
            })
            config.write_text(json.dumps(data))

    def config(self, site):
        return self.root / site / "release-notes.json"

    def journal(self, site="workshop"):
        return self.root / site / "release-note-journal.json"

    def artifact(self, site):
        return self.root / site / "release-note-artifact.txt"

    def command(self, parts, actor, site, lang):
        program = [sys.executable, str(ROOT / "release_notes.py")] if actor is None else [sys.executable, "-c", ENTRY, actor]
        return [*program, str(self.config(site)), *parts], {**os.environ, "RELEASE_NOTES_LANG": lang}

    def assert_private(self, output):
        for value in (self.secret, *self.credential.values()):
            self.assertNotIn(value, output)

    def cli(self, *parts, actor="reader", site="workshop", lang="en", code=0):
        command, env = self.command(parts, actor, site, lang)
        result = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=5)
        text = result.stdout + result.stderr
        self.assert_private(text)
        self.assertEqual(result.returncode, code, text)
        return text

    @contextmanager
    def terminal(self, *parts, actor, site="workshop", lang="en"):
        command, env = self.command(parts, actor, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            os.chdir(ROOT)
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

        def expect(text):
            while text.encode() not in output:
                self.assertTrue(read(), output.decode(errors="replace"))

        def send(answer):
            os.write(master, (answer + "\n").encode())

        def decide(code=0, *, phrase=None, confirmed=True):
            nonlocal waited
            word, password = (("BEVESTIG", "Voer de oefenwachtzin") if lang == "nl"
                              else ("CONFIRM", "Re-enter the exercise passphrase"))
            expect(("Typ " if lang == "nl" else "Type ") + word)
            send(word if confirmed else "no")
            if confirmed:
                expect(password)
                send(self.secret if phrase is None else phrase)
            while read():
                pass
            _, status = os.waitpid(pid, 0)
            waited = True
            text = output.decode()
            self.assert_private(text)
            self.assertEqual(os.waitstatus_to_exitcode(status), code, text)
            return text

        try:
            yield expect, decide
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def decide(self, *parts, **options):
        with self.terminal(*parts, **options) as (_, decide):
            return decide()

    def copy_args(self, site="workshop", *, release=None, name="release-note-copy.json"):
        return ("--release", release or ("tools-v1" if site == "workshop" else "shelf-v2"),
                "--copy", str(self.root / site / name))

    def approve(self):
        self.decide("draft", "practice", *self.copy_args(), actor="writer")
        self.decide("submit", "practice", "--revision", "1", actor="writer")
        self.decide("approve", "practice", "--revision", "2", actor="reviewer")

    def test_operator_paths_in_english_and_dutch(self):
        for site, lang, english, dutch, published, withdrawn in (
                ("workshop", "en", "Practice tool cards", "Oefenkaarten voor gereedschap", "Published locally", "Withdrawn"),
                ("library", "nl", "Practice shelf labels", "Oefenlabels voor boekenplanken", "Lokaal gepubliceerd", "Ingetrokken")):
            with self.subTest(site=site):
                options = {"site": site, "lang": lang}
                self.decide("draft", "practice", *self.copy_args(site), actor="writer", **options)
                self.assertNotIn("practice", self.cli("list", **options))
                self.assertNotIn("practice", self.cli("review-list", actor="reviewer", **options))
                for actor, command in (("reader", "show"), ("reviewer", "review-show")):
                    text = self.cli(command, "practice", actor=actor, code=1, **options)
                    self.assertNotIn(english, text)
                    self.assertNotIn(dutch, text)
                self.decide("submit", "practice", "--revision", "1", actor="writer", **options)
                self.assertNotIn("practice", self.cli("list", **options))
                preview = self.decide("approve", "practice", "--revision", "2", actor="reviewer", **options)
                self.assertIn(english, preview)
                self.assertIn(dutch, preview)
                digest = hashlib.sha256(self.artifact(site).read_bytes()).hexdigest()
                self.assertIn(digest, preview)
                self.assertNotIn("practice", self.cli("list", **options))
                self.assertIn(published, self.decide("publish", "practice", "--revision", "3", actor="publisher", **options))
                for locale, present, absent, boundary in (
                        ("en", english, dutch, "does not prove deployment"),
                        ("nl", dutch, english, "bewijst geen uitrol")):
                    output = self.cli("show", "practice", site=site, lang=locale)
                    self.assertIn(present, output)
                    self.assertIn(boundary, output)
                    self.assertIn(digest, output)
                    self.assertNotIn(absent, output)
                    self.assertNotIn("publisher", output)
                self.artifact(site).unlink()
                self.assertIn(withdrawn, self.decide("withdraw", "practice", "--revision", "4", actor="withdrawer", **options))
                for locale, content in (("en", english), ("nl", dutch)):
                    self.assertNotIn("practice", self.cli("list", site=site, lang=locale))
                    self.assertNotIn(content, self.cli("show", "practice", site=site, lang=locale, code=1))
                self.assertIn(withdrawn, self.cli("review-show", "practice", actor="reviewer", **options))
                rows, _, raw = _read_snapshot(self.journal(site))
                self.assertEqual([(r["actor"], r["action"]) for r in rows], [
                    ("writer", "release-notes.draft:practice"), ("writer", "release-notes.submit:practice"),
                    ("reviewer", "release-notes.approve:practice"), ("publisher", "release-notes.publish:practice"),
                    ("withdrawer", "release-notes.withdraw:practice"),
                ])
                self.assertNotIn(english, repr(rows))
                self.assert_private(raw.decode())
        self.journal("library").write_bytes(self.journal().read_bytes())
        self.assertIn("inconsistent", self.cli("list", site="library", code=1))

    def test_human_authorization_decline_reject_and_replay(self):
        draft = ("draft", "practice", *self.copy_args())
        self.assertIn("Access denied", self.cli("list", actor="outsider", code=1))
        self.assertIn("Access denied", self.cli("review-list", code=1))
        self.assertIn("interactive terminal", self.cli(*draft, actor="writer", code=1))
        with self.terminal(*draft, actor="writer") as (_, decide):
            self.assertIn("Not confirmed", decide(1, confirmed=False))
        with self.terminal(*draft, actor="writer", lang="nl") as (_, decide):
            self.assertIn("Authenticatie mislukt", decide(1, phrase="wrong"))
        self.assertEqual(json.loads(self.journal().read_text()), [])
        self.decide(*draft, actor="writer")
        self.decide("submit", "practice", "--revision", "1", actor="writer")
        approve = ("approve", "practice", "--revision", "2")
        self.assertIn("different reviewer", self.cli(*approve, actor="writer", code=1))
        self.assertIn("Access denied", self.cli(*approve, actor="publisher", code=1))
        self.assertIn("current state", self.cli("publish", "practice", "--revision", "2", actor="publisher", code=1))
        self.decide("reject", "practice", "--revision", "2", actor="reviewer")
        self.assertIn("changed", self.cli(*approve, actor="reviewer", code=1))
        self.assertIn("current state", self.cli("publish", "practice", "--revision", "3", actor="publisher", code=1))
        self.assertNotIn("practice", self.cli("list"))

    def test_concurrent_edit_invalidates_confirmation(self):
        self.decide("draft", "practice", *self.copy_args(), actor="writer")
        copy = self.root / "workshop" / "changed.json"
        copy.write_text(json.dumps({"en": {"title": "Revised title", "body": "Updated"},
                                    "nl": {"title": "Aangepaste titel", "body": "Bijgewerkt"}}))
        with self.terminal("submit", "practice", "--revision", "1", actor="writer") as (expect, decide):
            expect("Type CONFIRM")
            self.decide("edit", "practice", "--revision", "1", *self.copy_args(name=copy.name), actor="writer")
            self.assertIn("changed", decide(1))
        output = self.cli("review-show", "practice", actor="writer")
        self.assertIn("revision 2", output)
        self.assertIn("Aangepaste titel", output)
        self.assertNotIn("Awaiting review", output)
        self.assertNotIn("practice", self.cli("list"))

    def test_missing_foreign_or_changed_evidence_cannot_authorize_publication(self):
        self.decide("draft", "unknown", *self.copy_args(release="missing"), actor="writer")
        self.assertIn("missing or invalid", self.cli("submit", "unknown", "--revision", "1", actor="writer", code=1))
        self.approve()
        publish = ("publish", "practice", "--revision", "3")
        artifact = self.artifact("workshop")
        original = artifact.read_bytes()
        source = self.root / "workshop" / "release-note-evidence.json"
        evidence = source.read_text()
        raw = self.journal().read_bytes()
        for payload in (None, b"other artifact"):
            if payload is None:
                artifact.unlink()
            else:
                artifact.write_bytes(payload)
            self.assertIn("missing or invalid", self.cli(*publish, actor="publisher", code=1))
        artifact.write_bytes(original)
        source.write_text((self.root / "library" / source.name).read_text())
        self.assertIn("missing or invalid", self.cli(*publish, actor="publisher", code=1))
        source.write_text(evidence)
        changed = json.loads(evidence)
        changed["releases"]["tools-v1"]["commit"] = "d" * 40
        with self.terminal(*publish, actor="publisher") as (expect, decide):
            expect("Type CONFIRM")
            source.write_text(json.dumps(changed))
            self.assertIn("Release evidence changed", decide(1))
        self.assertIn("Release evidence changed", self.cli(*publish, actor="publisher", code=1))
        self.assertEqual(self.journal().read_bytes(), raw)
        self.assertNotIn("practice", self.cli("list"))

    def test_both_translations_required_and_group_journal_mode_preserved(self):
        path = self.root / "workshop" / "incomplete.json"
        path.write_text(json.dumps({"en": {"title": "English only", "body": "Not enough"}}))
        self.assertIn("English and Dutch", self.cli("draft", "practice", *self.copy_args(name=path.name),
                                                    actor="writer", code=2))
        self.journal().chmod(0o644)
        self.assertIn("inconsistent", self.cli("list", code=1))
        self.journal().parent.chmod(0o2770)
        self.journal().chmod(0o660)
        self.decide("draft", "practice", *self.copy_args(), actor="writer")
        self.assertEqual(stat.S_IMODE(self.journal().stat().st_mode), 0o660)
        self.assertEqual(self.journal().stat().st_gid, self.journal().parent.stat().st_gid)
        config = self.config("workshop")
        data = json.loads(config.read_text())
        data["readers"].append(pwd.getpwuid(os.getuid()).pw_name)
        config.write_text(json.dumps(data))
        self.assertIn("No visible release notes", self.cli("list", actor=None))
        self.assertIn("Geen zichtbare releasenotities", self.cli("list", actor=None, lang="nl"))
