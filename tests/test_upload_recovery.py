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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
DIAGNOSTIC = "private adapter payload (must not be printed or persisted)"
ACTORS = {"recoverer": ["recover"], "archivist": ["dispose"], "keeper": ["recover", "dispose"]}
RESUMABLE = "0a1b2c3d4e5f60718293a4b5c6d7e8f0"
CORRUPT = "1b2c3d4e5f60718293a4b5c6d7e8f0a1"
COMPLETED = "2c3d4e5f60718293a4b5c6d7e8f0a1b2"
DISPOSED = "3d4e5f60718293a4b5c6d7e8f0a1b2c3"
LIBRARY_UPLOAD = "4e5f60718293a4b5c6d7e8f0a1b2c3d4"
# Supply synthetic OS identities and observe entry to the actual in-process adapter.
ENTRY = """
import sys
from pathlib import Path
from types import SimpleNamespace
import upload_recovery
actor, trace, diagnostic = sys.argv[1:4]
upload_recovery.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
resume_upload = upload_recovery.resume_upload
def traced_resume(kind):
    with Path(trace).open('a') as file:
        print(kind, file=file)
    return resume_upload(kind) | {'diagnostics': diagnostic, 'extra_check': 'passed'}
upload_recovery.resume_upload = traced_resume
del sys.argv[1:4]
sys.exit(upload_recovery.main())
"""


class UploadRecoveryTest(unittest.TestCase):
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
            for source in (ROOT / "examples" / site).glob("upload-*.json"):
                shutil.copyfile(source, folder / source.name)
            self.journal(site).chmod(0o660)
        self.configure("workshop", readers=[*ACTORS, "reader"], operators=self.operators(ACTORS))
        self.configure("library", readers=["librarian"], operators=self.operators({"librarian": ["recover", "dispose"]}))

    def operators(self, grants):
        return {actor: {"grants": items, "credential": self.credential} for actor, items in grants.items()}

    def manifest(self, site):
        return self.root / site / "upload-recovery.json"

    def journal(self, site="workshop"):
        return self.root / site / "upload-journal.json"

    def configure(self, site, **changes):
        path = self.manifest(site)
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def uploads(self, site="workshop"):
        return json.loads(self.journal(site).read_text())["uploads"]

    def seed(self, site, uploads):
        scope = json.loads(self.manifest(site).read_text())["scope"]
        self.journal(site).write_text(json.dumps({"scope": scope, "uploads": uploads}, indent=2) + "\n")
        self.journal(site).chmod(0o660)

    def intake(self, *, kind="sample-resumable", days_ago=40, name="batch.bin"):
        stalled = datetime.now(timezone.utc) - timedelta(days=days_ago)
        return [{"action": "intake", "actor": "platform-intake", "name": name, "kind": kind,
                 "bytes": 1024, "stalled_at": stalled.strftime("%Y-%m-%dT%H:%M:%SZ")}]

    def assert_redacted(self, text, *, output=True):
        for private in (self.secret, *self.credential.values(), DIAGNOSTIC, "extra_check"):
            self.assertNotIn(private, text)
        if output:
            self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", text))

    def command(self, parts, actor, site, lang):
        return ([sys.executable, "-c", ENTRY, actor, str(self.trace), DIAGNOSTIC, str(self.manifest(site)), *parts],
                {**os.environ, "UPLOAD_RECOVERY_LANG": lang})

    def cli(self, *parts, actor="reader", site="workshop", lang="en", code=0):
        cmd, env = self.command(parts, actor, site, lang)
        result = subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=5)
        text = result.stdout + result.stderr
        self.assert_redacted(text)
        self.assertEqual(result.returncode, code, text)
        for name in (*ACTORS, "librarian", "platform-intake", "operator-w", "operator-r"):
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

    def test_inspection_is_scoped_and_bilingual(self):
        listing = self.cli("list")
        for key, state in ((RESUMABLE, "Stalled"), (CORRUPT, "Stalled"),
                           (COMPLETED, "Completed"), (DISPOSED, "Disposed")):
            self.assertIn(f"{key} | ", listing)
            self.assertIn(state, listing.split(key)[1].splitlines()[0])
        self.assertIn("2025-11-01T09:00:00Z", self.cli("show", RESUMABLE))
        self.assertIn("no such upload", self.cli("show", uuid4().hex, code=1))
        self.assertIn("Access denied", self.cli("list", site="library", code=1))
        self.assertIn("no such upload", self.cli("show", RESUMABLE, site="library", actor="librarian", code=1))
        self.assertIn(LIBRARY_UPLOAD, self.cli("list", site="library", actor="librarian"))
        dutch = self.cli("list", lang="nl")
        self.assertIn("Vastgelopen uploads voor Workshop (workshop)", dutch)
        self.assertIn("Vastgelopen", dutch)
        self.assertIn("Afgevoerd", dutch)
        shutil.copyfile(self.journal("library"), self.journal())
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.journal().unlink()
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.configure("workshop", mode="live")
        self.assertIn("Invalid or unavailable solution", self.cli("list", code=2))

    def test_journal_validation_rejects_foreign_or_broken_records(self):
        uploads = self.uploads()
        broken = {uuid4().hex: [*uploads[COMPLETED],
                               {"action": "recover", "actor": "recoverer", "reason": "x", "outcome": "success"}]}
        self.seed("workshop", broken)
        self.assertIn("register is unavailable", self.cli("list", code=1))
        forged = {uuid4().hex: [{"action": "intake", "actor": "platform-intake", "name": "x",
                                 "kind": "sample-resumable", "bytes": 1, "stalled_at": "2025-11-01T09:00:00Z"},
                                {"action": "dispose", "actor": "archivist", "reason": "r"},
                                {"action": "dispose", "actor": "archivist", "reason": "r"}]}
        self.seed("workshop", forged)
        self.assertIn("register is unavailable", self.cli("list", code=1))

    def test_recover_requires_grant_confirmation_and_fresh_auth(self):
        self.assertIn("Access denied", self.cli("recover", f"{RESUMABLE}:1", "--reason", "r",
                                                actor="archivist", code=1))
        self.assertIn("interactive terminal", self.cli("recover", f"{RESUMABLE}:1", "--reason", "r",
                                                       actor="recoverer", code=1))
        before = self.journal().read_bytes()
        self.assertIn("not confirmed", self.decide("recover", f"{RESUMABLE}:1", "--reason", "r",
                                                   actor="recoverer", code=1, consent=False))
        self.assertIn("authentication failed", self.decide("recover", f"{RESUMABLE}:1", "--reason", "r",
                                                           actor="recoverer", code=1, phrase="wrong"))
        self.assertEqual(self.journal().read_bytes(), before)
        self.assertFalse(self.trace.exists())
        self.assertIn("Invalid upload recovery arguments",
                      self.cli("recover", RESUMABLE, "--reason", "r", actor="recoverer", code=2))
        self.assertIn("Invalid upload recovery arguments",
                      self.cli("recover", f"{RESUMABLE}:1", f"{RESUMABLE}:1", "--reason", "r",
                               actor="recoverer", code=2))
        self.assertIn("Invalid upload recovery arguments",
                      self.cli("recover", f"{RESUMABLE}:1", "--reason", " ", actor="recoverer", code=2))

    def test_recover_resumes_stalls_and_is_repeat_safe(self):
        text = self.decide("recover", f"{RESUMABLE}:1", "--reason", "Backup window closed; re-queue now.",
                           actor="recoverer")
        self.assertIn("recovered", text)
        self.assertIn("Completed", self.cli("show", RESUMABLE))
        record = self.uploads()[RESUMABLE]
        self.assertEqual(record[-1], {"action": "recover", "actor": "recoverer",
                                      "reason": "Backup window closed; re-queue now.", "outcome": "success"})
        self.assertEqual(self.trace.read_text().splitlines(), ["sample-resumable"])
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)
        # A repeated request is a safe no-op and reports the unchanged outcome.
        before = self.journal().read_bytes()
        self.assertIn("unchanged", self.cli("recover", f"{RESUMABLE}:2", "--reason", "repeat",
                                            actor="recoverer"))
        self.assertEqual(self.journal().read_bytes(), before)
        # A failed synthetic resume keeps the upload stalled, audited with outcome failed.
        failed = self.decide("recover", f"{CORRUPT}:1", "--reason", "Segment looks recoverable.",
                             actor="keeper", code=1)
        self.assertIn("resume failed; still stalled", failed)
        self.assertIn("Stalled", self.cli("show", CORRUPT))
        self.assertEqual(self.uploads()[CORRUPT][-1]["outcome"], "failed")
        self.decide("recover", f"{CORRUPT}:2", "--reason", "Second attempt after inspection.",
                    actor="keeper", code=1)
        self.assertEqual(len(self.uploads()[CORRUPT]), 3)
        self.assertEqual(self.trace.read_text().splitlines(),
                         ["sample-resumable", "sample-corrupt", "sample-corrupt"])
        # Recovery never disposes: a completed upload stays untouched, a disposed one is refused.
        self.assertIn("unchanged", self.cli("recover", f"{COMPLETED}:2", "--reason", "repeat",
                                            actor="recoverer"))
        self.assertIn("irreversible", self.cli("recover", f"{DISPOSED}:2", "--reason", "undo",
                                               actor="recoverer", code=1))

    def test_dispose_requires_approved_policy_and_is_irreversible(self):
        # The library solution has no approved retention policy: disposal is refused, recovery is not.
        self.assertIn("approved data retention policy",
                      self.cli("dispose", f"{LIBRARY_UPLOAD}:1", "--reason", "cleanup",
                               site="library", actor="librarian", code=1))
        self.decide("recover", f"{LIBRARY_UPLOAD}:1", "--reason", "Hervat de catalogusscan.",
                    site="library", actor="librarian", lang="nl")
        self.assertIn("Voltooid", self.cli("show", LIBRARY_UPLOAD, site="library", actor="librarian", lang="nl"))
        # A configured but unapproved policy invalidates the whole solution configuration.
        self.configure("workshop", retention={"scope": "workshop", "approval": "production", "days": 30})
        self.assertIn("Invalid or unavailable solution", self.cli("list", code=2))
        self.configure("workshop", retention={"scope": "library", "approval": "synthetic-test-only", "days": 30})
        self.assertIn("Invalid or unavailable solution", self.cli("dispose", f"{RESUMABLE}:1",
                                                                  "--reason", "r", actor="archivist", code=2))

    def test_dispose_window_neighbors_and_repeats(self):
        recent = uuid4().hex
        due = uuid4().hex
        uploads = self.uploads()
        uploads[recent] = self.intake(days_ago=1, name="recent-batch.bin")
        uploads[due] = self.intake(days_ago=40, name="old-batch.bin")
        self.seed("workshop", uploads)
        before_others = {key: uploads[key] for key in (RESUMABLE, CORRUPT, COMPLETED, DISPOSED)}
        library_before = self.journal("library").read_bytes()
        self.assertIn("retention period has not elapsed",
                      self.cli("dispose", f"{recent}:1", "--reason", "too early", actor="archivist", code=1))
        text = self.decide("dispose", f"{due}:1", "--reason", "Retention elapsed; free the capacity.",
                           actor="archivist")
        self.assertIn("disposed", text)
        self.assertIn("Disposed", self.cli("show", due))
        after = self.uploads()
        self.assertEqual(after[due][-1], {"action": "dispose", "actor": "archivist",
                                          "reason": "Retention elapsed; free the capacity."})
        self.assertEqual({key: after[key] for key in before_others}, before_others)
        self.assertEqual(after[recent], uploads[recent])
        self.assertEqual(self.journal("library").read_bytes(), library_before)
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)
        # Repeated disposal is a safe no-op; recovery of disposed data stays refused.
        before = self.journal().read_bytes()
        self.assertIn("unchanged", self.cli("dispose", f"{due}:2", "--reason", "repeat", actor="archivist"))
        self.assertEqual(self.journal().read_bytes(), before)
        self.assertIn("irreversible", self.cli("recover", f"{due}:2", "--reason", "undo",
                                               actor="recoverer", code=1))
        self.assertIn("only stalled uploads", self.cli("dispose", f"{COMPLETED}:2", "--reason", "clean",
                                                       actor="archivist", code=1))
        self.assertFalse(self.trace.exists())

    def test_bulk_reports_partial_results_accurately(self):
        second = uuid4().hex
        drifted = uuid4().hex
        uploads = self.uploads()
        uploads[second] = self.intake(name="second-batch.bin")
        uploads[drifted] = self.intake(name="drifted-batch.bin")
        self.seed("workshop", uploads)
        text = self.decide("recover", f"{second}:1", f"{CORRUPT}:1", f"{COMPLETED}:2", f"{drifted}:9",
                           "--reason", "Nightly bulk re-queue of the stalled batch.", actor="keeper", code=1)
        self.assertIn(f"{second}: recovered", text)
        self.assertIn(f"{CORRUPT}: resume failed; still stalled", text)
        self.assertIn(f"{COMPLETED}: already in its final state; unchanged", text)
        self.assertIn(f"{drifted}: changed since inspection", text)
        self.assertIn("recovered: 1", text)
        self.assertIn("failed: 1", text)
        self.assertIn("unchanged: 1", text)
        self.assertIn("changed: 1", text)
        after = self.uploads()
        self.assertEqual(after[second][-1]["outcome"], "success")
        self.assertEqual(after[CORRUPT][-1]["outcome"], "failed")
        self.assertEqual(len(after[COMPLETED]), 2)
        self.assertEqual(after[drifted], uploads[drifted])
        # A bulk disposal mixes a due item, a not-yet-due item and an unknown id.
        recent = uuid4().hex
        due = uuid4().hex
        uploads = self.uploads()
        uploads[recent] = self.intake(days_ago=2, name="recent-two.bin")
        uploads[due] = self.intake(days_ago=60, name="old-two.bin")
        self.seed("workshop", uploads)
        text = self.decide("dispose", f"{due}:1", f"{recent}:1", f"{uuid4().hex}:1",
                           "--reason", "Quarterly disposal under the approved policy.",
                           actor="archivist", code=1)
        self.assertIn(f"{due}: disposed", text)
        self.assertIn(f"{recent}: refused; the approved retention period has not elapsed", text)
        self.assertIn("no such upload", text)
        self.assertIn("disposed: 1", text)
        self.assertIn("refused (not due): 1", text)
        self.assertEqual(self.uploads()[recent], uploads[recent])

    def test_concurrent_confirmation_refuses_stale_state(self):
        with self.terminal("recover", f"{RESUMABLE}:1", "--reason", "first operator",
                           actor="recoverer") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.decide("recover", f"{RESUMABLE}:1", "--reason", "second operator", actor="keeper")
            confirm()
            self.assertIn("unchanged", finish())
        self.assertEqual(len(self.uploads()[RESUMABLE]), 2)
        race = uuid4().hex
        uploads = self.uploads()
        uploads[race] = self.intake(name="race-batch.bin")
        self.seed("workshop", uploads)
        with self.terminal("recover", f"{race}:1", "--reason", "before revocation",
                           actor="recoverer") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.configure("workshop", operators=self.operators({"archivist": ["dispose"],
                                                                 "keeper": ["recover", "dispose"]}))
            confirm()
            self.assertIn("changed since inspection", finish(1))
        self.assertEqual(self.uploads()[race], uploads[race])


if __name__ == "__main__":
    unittest.main()
