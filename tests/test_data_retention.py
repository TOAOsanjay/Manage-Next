"""Acceptance suite for the Rust-native data-retention addon (issue #114).

The block is delivered directly in Rust (`rust/crates/addon-retention`,
binary `mn-retention`); this suite is its judge and runs on every backend
because the harness command map resolves `retention` to the addon binary.
Synthetic identities are supplied through the debug-build-only
`MN_RETENTION_ACTOR` seam - the direct analogue of the `pwd.getpwuid` patch
the Python CLI suites use. Build the binary with `cargo build` in `rust/`.

Every acceptance line of the issue maps to a test:
- approved policy + legal-hold checks ............ test_disposal_boundaries...
- required financial records preserved ........... test_disposal_boundaries...
- preview and bound deletions .................... test_preview_requires...
- expiry boundaries .............................. test_disposal_boundaries...
- dependency failure ............................. test_dependency_failure...
- idempotency .................................... test_disposal_boundaries...
                                                  + test_dependency_failure...
- cross-scope isolation .......................... test_inspection_is_scoped...
- denied / stale / unavailable paths ............. test_dispose_requires...
                                                  + test_concurrent_confirmation...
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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Formatter
from uuid import uuid4

import harness

ROOT = Path(__file__).resolve().parents[1]
CATALOGS = {lang: json.loads((ROOT / "locales" / f"data-retention.{lang}.json").read_text(encoding="utf-8"))
            for lang in ("en", "nl")}

GRANTED = {"archivist": ["dispose"], "keeper": ["dispose"]}
# Record ids of the seeded workshop example (examples/workshop/retention-journal.json).
DUE_ANALYTICS = "0a1b2c3d4e5f60718293a4b5c6d7e8f0"
DUE_COMMUNICATION = "1b2c3d4e5f60718293a4b5c6d7e8f0a1"
REQUIRED_FINANCIAL = "2c3d4e5f60718293a4b5c6d7e8f0a1b2"
HELD_ANALYTICS = "3d4e5f60718293a4b5c6d7e8f0a1b2c3"
FUTURE_COMMUNICATION = "4e5f60718293a4b5c6d7e8f0a1b2c3d4"
PENDING_FINANCIAL = "5f60718293a4b5c6d7e8f0a1b2c3d4e5"
DISPOSED_ANALYTICS = "60718293a4b5c6d7e8f0a1b2c3d4e5f6"
LIBRARY_RECORD = "a1b2c3d4e5f60718293a4b5c6d7e8f01"
PAYLOAD_MARKERS = ("synthetic analytics rows for September",
                   "synthetic ledger export awaiting payload removal",
                   "synthetic invoice batch, financially required")


class DataRetentionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = secrets.token_hex(18)
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": digest.hex()}
        harness.rust_binary("mn-retention")  # fail fast with a build hint

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("*retention*.json"):
                shutil.copyfile(source, folder / source.name)
            self.journal(site).chmod(0o660)
            self.store(site).chmod(0o660)
        self.configure("workshop", readers=[*GRANTED, "reader"], operators=self.operators(GRANTED))
        self.configure("library", readers=["librarian"], operators=self.operators({"librarian": ["dispose"]}))

    # --- fixtures -------------------------------------------------------

    def operators(self, grants):
        return {actor: {"grants": items, "credential": self.credential} for actor, items in grants.items()}

    def manifest(self, site):
        return self.root / site / "data-retention.json"

    def journal(self, site="workshop"):
        return self.root / site / "retention-journal.json"

    def store(self, site="workshop"):
        return self.root / site / "retention-store.json"

    def configure(self, site, **changes):
        path = self.manifest(site)
        path.write_text(json.dumps(json.loads(path.read_text()) | changes))

    def records(self, site="workshop"):
        return json.loads(self.journal(site).read_text())["records"]

    def payloads(self, site="workshop"):
        return json.loads(self.store(site).read_text())["payloads"]

    def write_store(self, payloads, site="workshop"):
        scope = json.loads(self.manifest(site).read_text())["scope"]
        self.store(site).write_text(json.dumps({"scope": scope, "payloads": payloads}, indent=2) + "\n")
        self.store(site).chmod(0o660)

    def seed_record(self, record_id, *, category="analytics", days_ago=400, required=False,
                    payload="synthetic seeded rows", site="workshop", name="seeded-batch.json"):
        closed = datetime.now(timezone.utc) - timedelta(days=days_ago)
        records = self.records(site)
        records[record_id] = [{"action": "intake", "actor": "platform-intake", "category": category,
                               "name": name, "bytes": 1024,
                               "closed_at": closed.strftime("%Y-%m-%dT%H:%M:%SZ"), "required": required}]
        scope = json.loads(self.manifest(site).read_text())["scope"]
        self.journal(site).write_text(json.dumps({"scope": scope, "records": records}, indent=2) + "\n")
        self.journal(site).chmod(0o660)
        payloads = self.payloads(site)
        payloads[record_id] = payload
        self.write_store(payloads, site)

    # --- invocation -----------------------------------------------------

    def command(self, parts, actor, site, lang):
        return (harness.block_command("retention", self.manifest(site), *parts),
                {**os.environ, "MN_RETENTION_ACTOR": actor, "DATA_RETENTION_LANG": lang,
                 "MN_ROOT": str(ROOT)})

    def assert_redacted(self, text):
        for private in (self.secret, *self.credential.values(), *PAYLOAD_MARKERS,
                        "synthetic seeded rows", "synthetic library visit aggregates"):
            self.assertNotIn(private, text)
        self.assertIsNone(re.search(r"\b[0-9a-f]{64}\b", text))

    def cli(self, *parts, actor="reader", site="workshop", lang="en", code=0):
        cmd, env = self.command(parts, actor, site, lang)
        result = subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=10)
        text = result.stdout + result.stderr
        self.assert_redacted(text)
        self.assertEqual(result.returncode, code, text)
        for name in (*GRANTED, "librarian", "reader", "platform-intake", "operator-w", "stranger"):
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
        self.assertIn("Data retention for Workshop (workshop)", listing)
        for key, category, state in ((DUE_ANALYTICS, "Analytics", "Open"),
                                     (REQUIRED_FINANCIAL, "Financial", "Open"),
                                     (PENDING_FINANCIAL, "Financial", "Pending disposal"),
                                     (DISPOSED_ANALYTICS, "Analytics", "Disposed")):
            self.assertIn(f"{key} | ", listing)
            line = listing.split(key)[1].splitlines()[0]
            self.assertIn(category, line)
            self.assertIn(state, line)
            self.assertIn("revision", line)
        detail = self.cli("show", DUE_ANALYTICS)
        self.assertIn("2025-09-01T09:00:00Z", detail)
        self.assertIn("Declared size: 20480 bytes", detail)
        self.assertIn("Registered as closed record", detail)
        self.assertIn("Required financial record: preserved", self.cli("show", REQUIRED_FINANCIAL))
        finished = self.cli("show", DISPOSED_ANALYTICS)
        self.assertIn("payload removed", finished)
        self.assertIn("Reason: Scheduled disposal under the approved policy.", finished)
        # Inspection never reads the payload store: a broken store stays invisible here.
        self.write_store_payload_corrupt()
        self.assertIn(DUE_ANALYTICS, self.cli("list"))
        self.restore_store()
        # Denied, unknown and unavailable paths.
        self.assertIn("no such record", self.cli("show", uuid4().hex, code=1))
        self.assertIn("Access denied", self.cli("list", actor="stranger", code=1))
        self.assertIn("Access denied", self.cli("list", site="library", code=1))
        self.assertIn(LIBRARY_RECORD, self.cli("list", site="library", actor="librarian"))
        # Cross-scope isolation: a foreign journal is refused, never read.
        library_before = self.journal("library").read_bytes()
        shutil.copyfile(self.journal("library"), self.journal())
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.journal().unlink()
        self.assertIn("register is unavailable", self.cli("list", code=1))
        self.assertEqual(self.journal("library").read_bytes(), library_before)
        # A non-synthetic mode invalidates the whole configuration.
        self.restore_workshop()
        self.configure("workshop", mode="live")
        self.assertIn("Invalid or unavailable solution configuration", self.cli("list", code=2))
        self.restore_workshop()
        # Bilingual listing.
        dutch = self.cli("list", lang="nl")
        self.assertIn("Gegevensbewaring voor Workshop (workshop)", dutch)
        self.assertIn("Afgevoerd", dutch)
        self.assertIn("Afvoer in behandeling", dutch)

    def write_store_payload_corrupt(self):
        self.store().write_text("{ not json")

    def restore_store(self):
        shutil.copyfile(ROOT / "examples" / "workshop" / "retention-store.json", self.store())
        self.store().chmod(0o660)

    def restore_workshop(self):
        for name in ("data-retention.json", "retention-journal.json", "retention-store.json"):
            shutil.copyfile(ROOT / "examples" / "workshop" / name, self.root / "workshop" / name)
        self.journal().chmod(0o660)
        self.store().chmod(0o660)
        self.configure("workshop", readers=[*GRANTED, "reader"], operators=self.operators(GRANTED))

    # --- preview ---------------------------------------------------------

    def test_preview_requires_grant_and_policy_and_is_bounded(self):
        self.assertIn("Access denied", self.cli("preview", code=1))
        self.assertIn("Access denied", self.cli("preview", site="library", code=1))
        # The library solution has no approved policy: preview and disposal are
        # refused while inspection stays available.
        self.assertIn("approved data retention policy",
                      self.cli("preview", site="library", actor="librarian", code=1))
        self.assertIn(LIBRARY_RECORD, self.cli("list", site="library", actor="librarian"))
        preview = self.cli("preview", actor="archivist")
        self.assertIn(DUE_ANALYTICS, preview)
        self.assertIn(DUE_COMMUNICATION, preview)
        for excluded in (REQUIRED_FINANCIAL, HELD_ANALYTICS, FUTURE_COMMUNICATION,
                         PENDING_FINANCIAL, DISPOSED_ANALYTICS):
            self.assertNotIn(excluded, preview.split("Excluded:")[0])
        self.assertIn("Excluded: 1 on legal hold, 1 required, 1 not yet due.", preview)
        # Oldest first and bounded by the limit.
        old, mid = uuid4().hex, uuid4().hex
        self.seed_record(old, days_ago=900, payload="synthetic oldest rows")
        self.seed_record(mid, days_ago=800, payload="synthetic middle rows")
        bounded = self.cli("preview", "--limit", "2", actor="keeper")
        body = bounded.split("Excluded:")[0]
        self.assertIn(old, body)
        self.assertIn(mid, body)
        self.assertNotIn(DUE_ANALYTICS, body)
        self.assertIn("limit 2", bounded)
        for bad in ("0", "101", "-3", "x"):
            self.assertIn("Invalid data retention arguments",
                          self.cli("preview", "--limit", bad, actor="archivist", code=2))
        # Preview never writes.
        before = self.journal().read_bytes()
        self.cli("preview", actor="archivist")
        self.assertEqual(self.journal().read_bytes(), before)

    # --- authorization, confirmation, fresh authentication ----------------

    def test_dispose_requires_grant_confirmation_and_fresh_auth(self):
        target = f"{DUE_ANALYTICS}:1"
        self.assertIn("Access denied", self.cli("dispose", target, "--reason", "r", code=1))
        self.assertIn("Access denied",
                      self.cli("dispose", target, "--reason", "r", actor="stranger", code=1))
        self.assertIn("Access denied",
                      self.cli("dispose", target, "--reason", "r", site="library", code=1))
        before = self.journal().read_bytes()
        # No trusted terminal: refused before any confirmation is read.
        self.assertIn("interactive terminal",
                      self.cli("dispose", target, "--reason", "r", actor="archivist", code=1))
        self.assertIn("not confirmed",
                      self.decide("dispose", target, "--reason", "r", actor="archivist",
                                  code=1, consent=False))
        self.assertIn("authentication failed",
                      self.decide("dispose", target, "--reason", "r", actor="archivist",
                                  code=1, phrase="wrong"))
        self.assertEqual(self.journal().read_bytes(), before)
        self.assertIn(DUE_ANALYTICS, self.payloads())
        # Argument grammar (argparse parity): exit 2 without touching the journal.
        for parts in ((DUE_ANALYTICS, "--reason", "r"),
                      (target, target, "--reason", "r"),
                      (target, "--reason", " "),
                      (target, "--reason", "x" * 241),
                      (target,),
                      (f"{uuid4().hex.upper()}:1", "--reason", "r"),
                      (f"{DUE_ANALYTICS}:0", "--reason", "r"),
                      (target, "--reason", "r", "--limit", "2")):
            self.assertIn("Invalid data retention arguments",
                          self.cli("dispose", *parts, actor="archivist", code=2))
        self.assertEqual(self.journal().read_bytes(), before)

    # --- boundaries, holds, required records, idempotency -----------------

    def test_disposal_honors_schedule_holds_and_required_records(self):
        library_before = self.journal("library").read_bytes()
        # Not yet due: just inside the 30-day analytics window.
        recent = uuid4().hex
        self.seed_record(recent, days_ago=0, payload="synthetic recent rows")
        self.assertIn("retention period has not elapsed",
                      self.cli("dispose", f"{recent}:1", "--reason", "too early",
                               actor="archivist", code=1))
        self.assertIn(recent, self.payloads())
        # Due: just outside the window. Disposal is two-phase in the journal
        # and removes the payload from the store.
        due = uuid4().hex
        self.seed_record(due, days_ago=31, payload="synthetic due rows")
        text = self.decide("dispose", f"{due}:1", "--reason", "Retention elapsed; free the capacity.",
                           actor="archivist")
        self.assertIn("disposed", text)
        self.assertIn("Disposed", self.cli("show", due))
        record = self.records()[due]
        self.assertEqual(record[-2], {"action": "dispose", "actor": "archivist",
                                      "reason": "Retention elapsed; free the capacity.",
                                      "outcome": "pending"})
        self.assertEqual(record[-1], {"action": "dispose", "actor": "archivist",
                                      "reason": "Retention elapsed; free the capacity.",
                                      "outcome": "disposed"})
        self.assertNotIn(due, self.payloads())
        self.assertEqual(self.journal().stat().st_mode & 0o777, 0o660)
        self.assertEqual(self.store().stat().st_mode & 0o777, 0o660)
        # Idempotency: repeating at the new revision is a safe no-op.
        before = self.journal().read_bytes()
        self.assertIn("unchanged",
                      self.cli("dispose", f"{due}:3", "--reason", "repeat", actor="archivist"))
        self.assertEqual(self.journal().read_bytes(), before)
        # Required financial records are preserved even when due.
        self.assertIn("required financial records are preserved",
                      self.cli("dispose", f"{REQUIRED_FINANCIAL}:1", "--reason", "clean",
                               actor="archivist", code=1))
        self.assertIn(REQUIRED_FINANCIAL, self.payloads())
        # Legal holds refuse disposal.
        self.assertIn("legal hold",
                      self.cli("dispose", f"{HELD_ANALYTICS}:1", "--reason", "clean",
                               actor="archivist", code=1))
        self.assertIn(HELD_ANALYTICS, self.payloads())
        # Adding a hold between inspection and disposal refuses the target:
        # the policy is part of the configuration, re-checked under the lock.
        held_now = uuid4().hex
        self.seed_record(held_now, days_ago=400, payload="synthetic held rows")
        self.configure("workshop", retention={"scope": "workshop", "approval": "synthetic-test-only",
                                              "schedule": {"analytics": 30, "communications": 60,
                                                           "financial": 90},
                                              "holds": [held_now]})
        self.assertIn("legal hold",
                      self.cli("dispose", f"{held_now}:1", "--reason", "clean",
                               actor="archivist", code=1))
        # Stale revisions and unknown ids.
        self.assertIn("changed since inspection",
                      self.cli("dispose", f"{DUE_ANALYTICS}:9", "--reason", "stale",
                               actor="archivist", code=1))
        self.assertIn("no such record",
                      self.cli("dispose", f"{uuid4().hex}:1", "--reason", "ghost",
                               actor="archivist", code=1))
        # The neighbouring solution was never touched.
        self.assertEqual(self.journal("library").read_bytes(), library_before)

    # --- dependency failure and idempotent finish -------------------------

    def test_dependency_failure_keeps_a_durable_intent_and_retry_finishes(self):
        # The seeded pending record finishes idempotently at its own revision.
        text = self.decide("dispose", f"{PENDING_FINANCIAL}:2",
                           "--reason", "Finish the interrupted disposal.", actor="keeper", lang="nl")
        self.assertIn("afgevoerd", text)
        self.assertNotIn(PENDING_FINANCIAL, self.payloads())
        self.assertEqual(self.records()[PENDING_FINANCIAL][-1]["outcome"], "disposed")
        # A broken payload store is a dependency failure: the intent stays
        # durable, the command reports unfinished, nothing is lost.
        self.write_store_payload_corrupt()
        text = self.decide("dispose", f"{DUE_ANALYTICS}:1", "--reason", "Quarterly disposal.",
                           actor="archivist", code=1)
        self.assertIn("payload store is unavailable", text)
        record = self.records()[DUE_ANALYTICS]
        self.assertEqual(record[-1]["outcome"], "pending")
        self.assertIn("Pending disposal", self.cli("show", DUE_ANALYTICS))
        # Repair the store; the same command at the new revision finishes it.
        self.restore_store()
        self.assertIn("disposed",
                      self.decide("dispose", f"{DUE_ANALYTICS}:2", "--reason", "Quarterly disposal.",
                                  actor="archivist"))
        self.assertNotIn(DUE_ANALYTICS, self.payloads())
        self.assertEqual(self.records()[DUE_ANALYTICS][-1]["outcome"], "disposed")
        # A missing store behaves the same way.
        self.store().unlink()
        self.decide("dispose", f"{DUE_COMMUNICATION}:1", "--reason", "Store lost.",
                    actor="archivist", code=1)
        self.assertEqual(self.records()[DUE_COMMUNICATION][-1]["outcome"], "pending")
        seeded = json.loads((ROOT / "examples" / "workshop" / "retention-store.json")
                            .read_text())["payloads"]
        self.write_store(seeded)
        self.assertIn("disposed",
                      self.decide("dispose", f"{DUE_COMMUNICATION}:2", "--reason", "Store restored.",
                                  actor="archivist"))

    # --- bulk semantics ----------------------------------------------------

    def test_bulk_reports_partial_results_accurately(self):
        ghost = uuid4().hex
        text = self.decide("dispose", f"{DUE_ANALYTICS}:1", f"{FUTURE_COMMUNICATION}:1",
                           f"{REQUIRED_FINANCIAL}:1", f"{ghost}:1", f"{DISPOSED_ANALYTICS}:3",
                           "--reason", "Quarterly disposal under the approved policy.",
                           actor="archivist", code=1)
        self.assertIn(f"{DUE_ANALYTICS}: disposed", text)
        self.assertIn(f"{FUTURE_COMMUNICATION}: refused; the approved retention period has not elapsed", text)
        self.assertIn(f"{REQUIRED_FINANCIAL}: refused; required financial records are preserved", text)
        self.assertIn(f"{ghost}: no such record", text)
        self.assertIn(f"{DISPOSED_ANALYTICS}: already disposed; unchanged", text)
        self.assertIn("disposed: 1", text)
        self.assertIn("refused (not due): 1", text)
        self.assertIn("refused (required record): 1", text)
        self.assertIn("unknown: 1", text)
        self.assertIn("unchanged: 1", text)
        self.assertNotIn(DUE_ANALYTICS, self.payloads())
        self.assertIn(FUTURE_COMMUNICATION, self.payloads())
        self.assertIn(REQUIRED_FINANCIAL, self.payloads())
        # Overlong bulk commands are bounded before anything else happens.
        targets = [f"{uuid4().hex}:1" for _ in range(101)]
        before = self.journal().read_bytes()
        self.assertIn("Invalid data retention arguments",
                      self.cli("dispose", *targets, "--reason", "too many", actor="archivist", code=2))
        self.assertEqual(self.journal().read_bytes(), before)

    # --- concurrency -------------------------------------------------------

    def test_concurrent_confirmation_refuses_stale_state(self):
        # A competing disposal completes first; the waiting command re-plans
        # under the lock and reports the safe no-op instead of writing twice.
        with self.terminal("dispose", f"{DUE_ANALYTICS}:1", "--reason", "first operator",
                           actor="archivist") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.decide("dispose", f"{DUE_ANALYTICS}:1", "--reason", "second operator",
                        actor="keeper")
            confirm()
            self.assertIn("unchanged", finish())
        self.assertEqual(len(self.records()[DUE_ANALYTICS]), 3)
        # Revoking the grant while confirming refuses the action after
        # reauthentication: the configuration is reloaded under the lock.
        with self.terminal("dispose", f"{DUE_COMMUNICATION}:1", "--reason", "before revocation",
                           actor="archivist") as (expect, confirm, finish):
            expect("Type CONFIRM")
            self.configure("workshop", operators=self.operators({"keeper": ["dispose"]}))
            confirm()
            self.assertIn("changed since inspection", finish(1))
        self.assertEqual(len(self.records()[DUE_COMMUNICATION]), 1)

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
