"""Acceptance for protected scoped content ingestion (#132).

Backend-agnostic through the harness launch seam: the default backend runs
``ingestion.py``; ``MN_BACKEND=rust python3 tests/harness.py discover -s
tests -p test_content_ingestion.py`` runs the isolated Rust addon with these
very same assertions unmodified.

Covers the issue's acceptance list with synthetic files and local state
only: per-solution roles, bounded resumable uploads, approved import
destinations and network targets, short-lived pairing and revocation,
resume, abort, completion, expired pairing, cross-scope denial, duplicate
requests, intake quarantine, watched-folder client actions with autostart
consent and duplicate-safe restart, local disconnect versus server-side
revocation, dependency failures and the integration activation gate. No
live upload, credential, watcher or device is touched.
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
import stat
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
PAIRED = "ingestion.pairing.paired"


def future(days=30):
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def combined_digest(chunks):
    joined = "\n".join(hashlib.sha256(chunk).hexdigest() for chunk in chunks)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


class ContentIngestionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        for name in ("workshop", "library"):
            path = self.base / name
            path.mkdir()
            for source in (ROOT / "examples" / name).glob("ingestion*.json"):
                shutil.copyfile(source, path / source.name)
        self.configure("workshop", role="custodian", review=True)

    def configure(self, solution, *, role=None, review=False, readers=None, **options):
        config = self.base / solution / "ingestion.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        data["readers"] = [ACCOUNT] if readers is None else readers
        if role is not None:
            data["operators"] = {ACCOUNT: role}
        data["custodians"] = {}
        if review:
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(SECRET.encode(), salt=salt, n=2**15, r=8, p=1,
                                    maxmem=64 * 1024**2)
            data["custodians"][ACCOUNT] = {"salt": salt.hex(), "verifier": digest.hex()}
        config.write_text(json.dumps({**data, **options}), encoding="utf-8")
        return config

    def config_path(self, solution):
        return self.base / solution / "ingestion.json"

    def command(self, solution, lang, *options):
        env = {**os.environ, "INGESTION_LANG": lang, "MN_ROOT": str(ROOT)}
        return (harness.block_command("ingestion", self.config_path(solution), *options), env)

    def read_cli(self, solution, *options, lang="en", code=None):
        command, env = self.command(solution, lang, *options)
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=10)
        if code is not None:
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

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
                time.sleep(0.05)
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

    def confirm(self, word="INGEST", secret=SECRET, lang="en"):
        if lang == "nl":
            return (("Typ INNAME om te bevestigen:", word), ("Beoordelingswachtzin: ", secret))
        return (("Type INGEST to confirm:", word), ("Review passphrase: ", secret))

    def events(self, solution):
        path = self.base / solution / "ingestion-events.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def write_events(self, solution, events):
        path = self.base / solution / "ingestion-events.json"
        path.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")

    def chunk_file(self, solution, name, content):
        path = self.base / solution / name
        path.write_bytes(content)
        return path

    def pair(self, solution, client, *, expires=None, lang="en", prompts=None):
        return self.change_cli(solution, lang, self.confirm(lang=lang) if prompts is None else prompts,
                               "--pair", client, "--expires", expires or future(),
                               "--reason", "Synthetic pairing")

    def credential(self, solution, client):
        return self.base / solution / "storage" / "clients" / f"{client}.json"

    def seed_credential(self, solution, client, token):
        """Give a seeded pairing a usable local credential (test-side seeding:
        the journal keeps the token digest, the client file keeps the token)."""
        events = self.events(solution)
        digest = hashlib.sha256(token.encode()).hexdigest()
        for event in reversed(events):
            if event["action"] == PAIRED and event["client"] == client:
                event["digest"] = digest
                break
        else:
            self.fail(f"no seeded pairing for {client}")
        self.write_events(solution, events)
        path = self.credential(solution, client)
        path.parent.mkdir(parents=True, exist_ok=True)
        scope = json.loads(self.config_path(solution).read_text(encoding="utf-8"))["scope"]
        path.write_text(json.dumps({"client": client, "scope": scope,
                                    "expires": future(), "token": token}), encoding="utf-8")

    # --- scoped reads and boundaries -------------------------------------

    def test_independent_solutions_never_leak_across_the_boundary(self):
        first = self.read_cli("workshop", code=0)
        self.assertIn("Content ingestion — Workshop", first.stdout)
        self.assertIn("Synthetic data only. A local receipt proves local finalization, never "
                      "remote retention.", first.stdout)
        self.assertIn("client-a: active until 2027-06-01T00:00:00Z (paired 2026-07-01T09:00:00Z "
                      "by workshop-lead: Synthetic onboarding pairing)", first.stdout)
        self.assertIn("client-old: expired 2026-07-10T00:00:00Z", first.stdout)
        self.assertIn("client-gone: revoked 2026-07-06T09:00:00Z by workshop-lead: Synthetic "
                      "allowance withdrawn (was active until 2027-01-01T00:00:00Z)", first.stdout)
        self.assertIn("up-resumable: in flight to imports/2026 (client-a, 2 of 3 chunks, "
                      "begun 2026-07-05T09:00:00Z)", first.stdout)
        self.assertIn("up-quar: quarantined 2026-07-06T10:00:00Z by workshop-ingest: "
                      "digest-mismatch", first.stdout)
        self.assertIn("up-done: completed 2026-07-04T10:00:00Z by workshop-ingest to "
                      "imports/2026", first.stdout)
        self.assertIn("inbox: watched for imports/2026 (running, autostart consent "
                      "2026-07-02T09:05:00Z)", first.stdout)
        self.assertIn("item-one: https://synthetic.example/imports into imports/2026",
                      first.stdout)
        self.assertNotIn("client-b", first.stdout)
        self.assertNotIn("wachtrij", first.stdout)

        denied = self.read_cli("library")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.assertEqual(denied.stdout, "")

        self.configure("library", role="custodian")
        second = self.read_cli("library", lang="nl", code=0)
        self.assertIn("Inhoudsinname — Library", second.stdout)
        self.assertIn("Uitsluitend fictieve gegevens. Een lokaal ontvangstbewijs bewijst lokale "
                      "afronding, nooit dat inhoud elders is bewaard.", second.stdout)
        self.assertIn("client-b: actief tot 2027-01-15T00:00:00Z (gekoppeld "
                      "2026-07-03T08:00:00Z door library-lead: Fictieve onboardingskoppeling)",
                      second.stdout)
        self.assertIn("wachtrij: bewaakt voor imports/2026 (rustend)", second.stdout)
        self.assertNotIn("client-a", second.stdout)
        self.assertNotIn("up-resumable", second.stdout)

        # Access follows the config's exact readers list, never the environment:
        # with the reader grant withdrawn, the same invocation is denied.
        self.configure("library", readers=["library-reader"])
        env_reader = self.read_cli("library", code=1)
        self.assertIn("Access denied", env_reader.stderr)

    def test_cross_scope_events_make_the_journal_fail_closed(self):
        events = self.events("workshop")
        events.append({**events[0], "scope": "synthetic-library"})
        self.write_events("workshop", events)
        result = self.read_cli("workshop")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Ingestion journal could not be read or recorded.", result.stderr)
        # A chunk recorded twice is an impossible history, also refused.
        events = self.events("workshop")
        received = next(event for event in events
                        if event["action"] == "ingestion.chunk.received")
        events.append(dict(received))
        self.write_events("workshop", events)
        self.assertIn("Ingestion journal could not be read or recorded.",
                      self.read_cli("workshop").stderr)

    def test_catalog_parity(self):
        catalogs = {lang: json.loads((ROOT / f"locales/ingestion.{lang}.json")
                                     .read_text(encoding="utf-8")) for lang in ("en", "nl")}
        self.assertEqual(catalogs["en"].keys(), catalogs["nl"].keys())
        placeholders = lambda text: sorted(n for _, n, _, _ in Formatter().parse(text) if n)
        for key in catalogs["en"]:
            with self.subTest(key=key):
                self.assertEqual(placeholders(catalogs["en"][key]),
                                 placeholders(catalogs["nl"][key]))

    # --- pairing: ceremony, expiry, revocation, disconnect ---------------

    def test_pairing_needs_confirmation_and_fresh_authentication(self):
        refused = self.pair("workshop", "client-x", prompts=self.confirm("WRONG")[:1])
        self.assertEqual(refused[0], 1)
        self.assertIn("Change not confirmed; nothing recorded.", refused[1])
        self.assertEqual(len(self.events("workshop")), 18)

        failed = self.pair("workshop", "client-x",
                           prompts=self.confirm(secret="not-the-passphrase"))
        self.assertEqual(failed[0], 1)
        self.assertIn("Review authentication failed; nothing recorded.", failed[1])
        self.assertEqual(len(self.events("workshop")), 18)
        self.assertFalse(self.credential("workshop", "client-x").exists())

        recorded = self.pair("workshop", "client-x", expires="2027-06-01T00:00:00Z")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Pair client-x until 2027-06-01T00:00:00Z; the token is written to the "
                      "client credential file and never to the journal.", recorded[1])
        self.assertIn("Pairing recorded", recorded[1])
        event = self.events("workshop")[18]
        self.assertEqual(event["action"], PAIRED)
        self.assertEqual(event["client"], "client-x")
        self.assertEqual(event["scope"], "synthetic-workshop")
        # The journal keeps only the token digest, never the token itself.
        credential = json.loads(self.credential("workshop", "client-x").read_text(encoding="utf-8"))
        self.assertEqual(credential["client"], "client-x")
        self.assertEqual(credential["scope"], "synthetic-workshop")
        self.assertEqual(hashlib.sha256(credential["token"].encode()).hexdigest(),
                         event["digest"])
        self.assertNotIn(credential["token"], json.dumps(self.events("workshop")))
        # The credential file is private.
        mode = stat.S_IMODE(self.credential("workshop", "client-x").stat().st_mode)
        self.assertEqual(mode, 0o600)
        # A second active pairing for the same client is refused (before any prompt).
        twice = self.read_cli("workshop", "--pair", "client-x", "--expires", future(),
                              "--reason", "Again")
        self.assertEqual(twice.returncode, 1)
        self.assertIn("That client already has an active pairing; revoke it first.",
                      twice.stderr)

    def test_expired_and_revoked_pairings_authorize_nothing(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        # Backdate the pairing expiry in the journal: expiry is enforced on read.
        events = self.events("workshop")
        events[18]["expires"] = "2026-07-10T00:00:00Z"
        self.write_events("workshop", events)
        shown = self.read_cli("workshop", code=0)
        self.assertIn("client-x: expired 2026-07-10T00:00:00Z", shown.stdout)
        self.configure("workshop", role="ingester", review=True)
        chunk = self.chunk_file("workshop", "chunk.bin", b"synthetic-chunk")
        expired = self.read_cli("workshop", "--begin", "up-x", "--client", "client-x",
                                "--destination", "imports/2026", "--chunks", "1",
                                "--reason", "Synthetic upload")
        self.assertEqual(expired.returncode, 1)
        self.assertIn("The client pairing has expired.", expired.stderr)
        # Revoking an expired pairing is refused; it already authorizes nothing.
        self.configure("workshop", role="custodian", review=True)
        revoked = self.change_cli("workshop", "en", (), "--revoke-pairing", "client-x",
                                  "--reason", "Revoke expired")
        self.assertEqual(revoked[0], 1)
        self.assertIn("The client pairing has expired.", revoked[1])

    def test_local_disconnect_is_not_server_side_revocation(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        disconnected = self.read_cli("workshop", "--disconnect", "client-x",
                                     "--reason", "Synthetic local clear", code=0)
        self.assertIn("Local client credential cleared; the server-side pairing stays active "
                      "until revoked.", disconnected.stdout)
        self.assertFalse(self.credential("workshop", "client-x").exists())
        # The server-side pairing is still active — disconnect did not revoke.
        shown = self.read_cli("workshop", code=0)
        self.assertIn("client-x: active until", shown.stdout)
        self.assertIn("local credential cleared", shown.stdout)
        # Without the local credential the client still cannot upload.
        refused = self.read_cli("workshop", "--begin", "up-x", "--client", "client-x",
                                "--destination", "imports/2026", "--chunks", "1",
                                "--reason", "Synthetic upload")
        self.assertEqual(refused.returncode, 1)
        self.assertIn("No local client credential for that client; pair the client first.",
                      refused.stderr)
        # Server-side revocation is a separate custodian act.
        self.configure("workshop", role="custodian", review=True)
        revoked = self.change_cli("workshop", "en", self.confirm(), "--revoke-pairing",
                                  "client-x", "--reason", "Synthetic revocation")
        self.assertEqual(revoked[0], 0, revoked[1])
        self.assertIn("Revoke the pairing of client-x", revoked[1])
        self.assertIn("client-x: revoked", self.read_cli("workshop", code=0).stdout)
        again = self.change_cli("workshop", "en", (), "--revoke-pairing", "client-x",
                                "--reason", "Twice")
        self.assertEqual(again[0], 1)
        self.assertIn("The client pairing was revoked.", again[1])

    def test_foreign_client_credential_is_denied(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        credential = self.credential("workshop", "client-x")
        data = json.loads(credential.read_text(encoding="utf-8"))
        data["scope"] = "synthetic-library"
        credential.write_text(json.dumps(data), encoding="utf-8")
        result = self.read_cli("workshop", "--begin", "up-x", "--client", "client-x",
                               "--destination", "imports/2026", "--chunks", "1",
                               "--reason", "Synthetic upload")
        self.assertEqual(result.returncode, 1)
        self.assertIn("No local client credential", result.stderr)

    # --- bounded resumable uploads ----------------------------------------

    def begin(self, upload="up-x", client="client-x", destination="imports/2026", chunks="2"):
        return self.read_cli("workshop", "--begin", upload, "--client", client,
                             "--destination", destination, "--chunks", chunks,
                             "--reason", "Synthetic upload")

    def send(self, upload, chunk, path, digest=None, client="client-x"):
        options = ["--send", upload, "--client", client, "--chunk", str(chunk),
                   "--file", str(path), "--reason", "Synthetic chunk"]
        if digest is not None:
            options += ["--digest", digest]
        return self.read_cli("workshop", *options)

    def test_upload_resume_abort_and_completion_are_bounded(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        started = self.begin()
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("Upload up-x is in flight to imports/2026 (2 chunks).", started.stdout)
        # A duplicate begin is refused while the upload is in flight.
        self.assertIn("That upload is already in flight", self.begin().stderr)

        chunk0 = self.chunk_file("workshop", "chunk0.bin", b"synthetic-chunk-0")
        chunk1 = self.chunk_file("workshop", "chunk1.bin", b"synthetic-chunk-1")
        sent = self.send("up-x", 0, chunk0)
        self.assertEqual(sent.returncode, 0, sent.stderr)
        self.assertIn("Chunk 0 of up-x received (17 bytes).", sent.stdout)
        # Each CLI run is a fresh process: the resume below is the restart recovery.
        resumed = self.read_cli("workshop", code=0)
        self.assertIn("up-x: in flight to imports/2026 (client-x, 1 of 2 chunks", resumed.stdout)
        # Duplicate request, same content: a no-op, nothing recorded.
        duplicate = self.send("up-x", 0, chunk0)
        self.assertEqual(duplicate.returncode, 0)
        self.assertIn("Chunk 0 of up-x was already received with the same content; nothing "
                      "recorded.", duplicate.stdout)
        # Duplicate request, different content: refused.
        self.chunk_file("workshop", "chunk0.bin", b"synthetic-chunk-X")
        conflicting = self.send("up-x", 0, chunk0)
        self.assertEqual(conflicting.returncode, 1)
        self.assertIn("That chunk was already received with different content.",
                      conflicting.stderr)
        self.chunk_file("workshop", "chunk0.bin", b"synthetic-chunk-0")
        # Bounds: chunk index outside the declared range, oversized chunk, missing file.
        ranged = self.send("up-x", 2, chunk1)
        self.assertEqual(ranged.returncode, 1)
        self.assertIn("That chunk index is outside the upload's declared range.", ranged.stderr)
        oversized = self.chunk_file("workshop", "big.bin", b"x" * 65)
        too_large = self.send("up-x", 1, oversized)
        self.assertEqual(too_large.returncode, 1)
        self.assertIn("The chunk exceeds the configured byte bound.", too_large.stderr)
        missing = self.send("up-x", 1, self.base / "workshop" / "absent.bin")
        self.assertEqual(missing.returncode, 1)
        self.assertIn("The chunk file could not be read.", missing.stderr)
        # Completion before all chunks arrived is refused.
        early = self.read_cli("workshop", "--complete", "up-x", "--client", "client-x",
                              "--reason", "Early")
        self.assertEqual(early.returncode, 1)
        self.assertIn("That upload has not received all declared chunks yet.", early.stderr)
        self.assertEqual(self.send("up-x", 1, chunk1).returncode, 0)
        completed = self.read_cli("workshop", "--complete", "up-x", "--client", "client-x",
                                  "--reason", "Synthetic completion", code=0)
        digest = combined_digest([b"synthetic-chunk-0", b"synthetic-chunk-1"])
        self.assertIn(f"Upload up-x completed: 2 chunks, digest {digest}.", completed.stdout)
        self.assertIn("Local finalization recorded; remote retention is not proven.",
                      completed.stdout)
        receipt = self.base / "workshop" / "storage" / "imports" / "2026" / "up-x.json"
        self.assertTrue(receipt.is_file())
        data = json.loads(receipt.read_text(encoding="utf-8"))
        self.assertEqual(data, {"upload": "up-x", "destination": "imports/2026", "chunks": "2",
                                "digest": digest, "scope": "synthetic-workshop",
                                "time": data["time"]})
        # A recorded completion is final.
        again = self.read_cli("workshop", "--complete", "up-x", "--client", "client-x",
                              "--reason", "Again")
        self.assertEqual(again.returncode, 1)
        self.assertIn("That upload is completed; a recorded completion is final.", again.stderr)

    def test_abort_discards_and_the_id_can_begin_again(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        self.assertEqual(self.begin().returncode, 0)
        chunk = self.chunk_file("workshop", "chunk0.bin", b"synthetic-chunk-0")
        self.assertEqual(self.send("up-x", 0, chunk).returncode, 0)
        aborted = self.read_cli("workshop", "--abort", "up-x", "--client", "client-x",
                                "--reason", "Synthetic cancellation", code=0)
        self.assertIn("Upload up-x aborted; the received chunks are discarded.", aborted.stdout)
        self.assertIn("up-x: aborted", self.read_cli("workshop", code=0).stdout)
        refused = self.send("up-x", 1, chunk)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("Only an in-flight upload accepts chunks, completion or abort",
                      refused.stderr)
        # An aborted ID starts a fresh upload (duplicate-safe restart).
        self.assertEqual(self.begin().returncode, 0)

    def test_unapproved_destination_and_unknown_client_are_refused(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        unapproved = self.begin(destination="evil/place")
        self.assertEqual(unapproved.returncode, 1)
        self.assertIn("That destination is not approved in this solution.", unapproved.stderr)
        unknown = self.begin(client="client-nobody")
        self.assertEqual(unknown.returncode, 1)
        self.assertIn("That client has no active pairing.", unknown.stderr)

    # --- intake validation and quarantine ---------------------------------

    def test_intake_validation_quarantines_and_custodians_dispose(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        self.assertEqual(self.begin().returncode, 0)
        chunk = self.chunk_file("workshop", "chunk0.bin", b"synthetic-chunk-0")
        corrupt = self.send("up-x", 0, chunk, digest="0" * 64)
        self.assertEqual(corrupt.returncode, 1)
        self.assertIn("Intake validation failed for up-x; the upload is quarantined.",
                      corrupt.stderr)
        event = self.events("workshop")[-1]
        self.assertEqual(event["action"], "ingestion.upload.quarantined")
        self.assertEqual(event["detail"], "digest-mismatch")
        shown = self.read_cli("workshop", code=0)
        self.assertIn("up-x: quarantined", shown.stdout)
        blocked = self.send("up-x", 1, chunk)
        self.assertEqual(blocked.returncode, 1)
        self.assertIn("Only an in-flight upload accepts chunks", blocked.stderr)
        # An ingester cannot release; a custodian can, with the ceremony.
        denied = self.read_cli("workshop", "--release", "up-x", "--reason", "Self release")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.configure("workshop", role="custodian", review=True)
        no_tty = self.read_cli("workshop", "--release", "up-x", "--reason", "No terminal")
        self.assertEqual(no_tty.returncode, 1)
        self.assertIn("Change cancelled. Confirm and authenticate in an interactive terminal.",
                      no_tty.stderr)
        released = self.change_cli("workshop", "en", self.confirm(), "--release", "up-x",
                                   "--reason", "Synthetic release")
        self.assertEqual(released[0], 0, released[1])
        self.assertIn("Release up-x from quarantine; the received chunks stay resumable.",
                      released[1])
        # Quarantine again, then dispose in Dutch.
        self.configure("workshop", role="ingester")
        self.assertEqual(self.send("up-x", 0, chunk, digest="0" * 64).returncode, 1)
        self.configure("workshop", role="custodian", review=True)
        disposed = self.change_cli("workshop", "nl",
                                   self.confirm(word="INNAME", lang="nl"), "--dispose", "up-x",
                                   "--reason", "Fictieve verwijdering")
        self.assertEqual(disposed[0], 0, disposed[1])
        self.assertIn("Verwijder de upload up-x in quarantaine; niets wordt afgerond.",
                      disposed[1])
        self.assertIn("Wijziging vastgelegd.", disposed[1])
        self.assertIn("up-x: verwijderd", self.read_cli("workshop", lang="nl", code=0).stdout)
        twice = self.change_cli("workshop", "nl", (), "--dispose", "up-x",
                                "--reason", "Opnieuw")
        self.assertEqual(twice[0], 1)
        self.assertIn("Alleen een upload in quarantaine", twice[1])

    # --- watched folders: the local ingestion client ----------------------

    def test_watched_folders_assign_start_pause_and_restart_safely(self):
        self.configure("workshop", role="ingester")
        added = self.read_cli("workshop", "--watch-add", "watch-x", "--destination",
                              "imports/2026", "--reason", "Synthetic watch", code=0)
        self.assertIn("Change recorded.", added.stdout)
        duplicate = self.read_cli("workshop", "--watch-add", "watch-x", "--destination",
                                  "imports/2026", "--reason", "Again")
        self.assertEqual(duplicate.returncode, 1)
        self.assertIn("That watched folder is already recorded; remove it first.",
                      duplicate.stderr)
        # A cross-scope (unapproved) destination change is refused.
        foreign = self.read_cli("workshop", "--watch-assign", "watch-x", "--destination",
                                "library/place", "--reason", "Foreign destination")
        self.assertEqual(foreign.returncode, 1)
        self.assertIn("That destination is not approved in this solution.", foreign.stderr)
        approved = self.read_cli("workshop", "--watch-assign", "watch-x", "--destination",
                                 "archive/raw", "--reason", "Synthetic reassign", code=0)
        self.assertIn("watch-x: watched for archive/raw", self.read_cli("workshop", code=0).stdout)
        self.assertEqual(self.read_cli("workshop", "--watch-start", "watch-x",
                                       "--reason", "Start", code=0).returncode, 0)
        # Duplicate-safe restart: starting a running watch is a no-op, not an error.
        restart = self.read_cli("workshop", "--watch-start", "watch-x", "--reason", "Restart",
                                code=0)
        self.assertIn("That watch is already in the requested state; nothing recorded.",
                      restart.stdout)
        self.assertEqual(len([e for e in self.events("workshop")
                              if e["action"] == "ingestion.watch.started"
                              and e["watch"] == "watch-x"]), 1)
        self.assertEqual(self.read_cli("workshop", "--watch-pause", "watch-x",
                                       "--reason", "Pause", code=0).returncode, 0)
        paused = self.read_cli("workshop", "--watch-pause", "watch-x", "--reason", "Again")
        self.assertEqual(paused.returncode, 1)
        self.assertIn("Only a running watch can pause.", paused.stderr)
        # Autostart needs explicit consent text.
        no_consent = self.read_cli("workshop", "--watch-autostart", "watch-x",
                                   "--reason", "Missing consent")
        self.assertEqual(no_consent.returncode, 2)
        self.assertIn("Supply exactly one change", no_consent.stderr)
        consented = self.read_cli("workshop", "--watch-autostart", "watch-x", "--consent",
                                  "Synthetic autostart consent", "--reason", "Consent", code=0)
        self.assertIn("autostart consent", self.read_cli("workshop", code=0).stdout)
        twice = self.read_cli("workshop", "--watch-autostart", "watch-x", "--consent",
                              "Again", "--reason", "Twice")
        self.assertEqual(twice.returncode, 1)
        self.assertIn("Autostart consent is already recorded for that watch.", twice.stderr)
        self.assertEqual(self.read_cli("workshop", "--watch-remove", "watch-x",
                                       "--reason", "Remove", code=0).returncode, 0)
        gone = self.read_cli("workshop", "--watch-start", "watch-x", "--reason", "Gone")
        self.assertEqual(gone.returncode, 1)
        self.assertIn("No watched folder with that name in this solution.", gone.stderr)
        self.assertNotIn("watch-x", self.read_cli("workshop", code=0).stdout)

    # --- imports, targets and the integration gate -------------------------

    def test_imports_need_approved_targets_and_the_gate_stays_closed(self):
        unapproved = self.change_cli("workshop", "en", (), "--import", "item-x", "--target",
                                     "https://evil.example/payload", "--destination",
                                     "imports/2026", "--reason", "Unapproved target")
        self.assertEqual(unapproved[0], 1)
        self.assertIn("That network target is not approved in this solution.", unapproved[1])
        bad_destination = self.change_cli("workshop", "en", (), "--import", "item-x", "--target",
                                          "https://synthetic.example/imports", "--destination",
                                          "evil/place", "--reason", "Unapproved destination")
        self.assertEqual(bad_destination[0], 1)
        self.assertIn("That destination is not approved in this solution.", bad_destination[1])
        # The integration gate: no policy reference in the solution, no enablement —
        # and the refusal happens before any confirmation prompt.
        gated = self.change_cli("workshop", "en", (), "--enable-integration", "editor-bridge",
                                "--reason", "No policy")
        self.assertEqual(gated[0], 1)
        self.assertIn("Integration credentials stay disabled until their policy is approved.",
                      gated[1])
        self.assertNotIn("Type INGEST", gated[1])
        recorded = self.change_cli("workshop", "en", self.confirm(), "--import", "item-x",
                                   "--target", "https://synthetic.example/imports",
                                   "--destination", "imports/2026", "--reason",
                                   "Synthetic approved import")
        self.assertEqual(recorded[0], 0, recorded[1])
        self.assertIn("Record the external import of item-x from "
                      "https://synthetic.example/imports into imports/2026.", recorded[1])
        self.assertIn("Import recorded locally; remote retention is not proven.", recorded[1])
        twice = self.change_cli("workshop", "en", (), "--import", "item-x", "--target",
                                "https://synthetic.example/imports", "--destination",
                                "imports/2026", "--reason", "Duplicate")
        self.assertEqual(twice[0], 1)
        self.assertIn("That import item is already recorded.", twice[1])
        # With an approved policy reference, enablement records the reference only.
        self.configure("workshop", role="custodian", review=True,
                       integration_policy="POL-SYNTHETIC-1")
        enabled = self.change_cli("workshop", "en", self.confirm(), "--enable-integration",
                                  "editor-bridge", "--reason", "Synthetic policy reference")
        self.assertEqual(enabled[0], 0, enabled[1])
        self.assertIn("Enable the integration editor-bridge under policy reference "
                      "POL-SYNTHETIC-1; no credential is accepted or recorded.", enabled[1])
        event = self.events("workshop")[-1]
        self.assertEqual(event["action"], "ingestion.integration.enabled")
        self.assertEqual(event["policy"], "POL-SYNTHETIC-1")
        again = self.change_cli("workshop", "en", (), "--enable-integration", "editor-bridge",
                                "--reason", "Twice")
        self.assertEqual(again[0], 1)
        self.assertIn("That integration is already enabled.", again[1])

    # --- roles, arguments, conflicts and dependency failures ---------------

    def test_roles_are_enforced_per_solution(self):
        # A custodian cannot run ingester operations and vice versa.
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        as_custodian = self.read_cli("workshop", "--watch-start", "inbox", "--reason", "Wrong role")
        self.assertEqual(as_custodian.returncode, 1)
        self.assertIn("Access denied for this solution or action.", as_custodian.stderr)
        self.configure("workshop", role="ingester")
        as_ingester = self.read_cli("workshop", "--revoke-pairing", "client-x",
                                    "--reason", "Wrong role")
        self.assertEqual(as_ingester.returncode, 1)
        self.assertIn("Access denied for this solution or action.", as_ingester.stderr)
        # A reader without an operator role may read but never change.
        self.configure("workshop", readers=[ACCOUNT, "someone-else"], role=None)
        config = self.config_path("workshop")
        data = json.loads(config.read_text(encoding="utf-8"))
        data["operators"] = {"someone-else": "ingester"}
        config.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.read_cli("workshop", code=0).returncode, 0)
        denied = self.read_cli("workshop", "--watch-start", "inbox", "--reason", "No role")
        self.assertEqual(denied.returncode, 1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        # The library solution denies the workshop identity by default.
        denied_library = self.read_cli("library")
        self.assertEqual(denied_library.returncode, 1)

    def test_invalid_arguments_fail_closed_with_exit_two(self):
        # The ingester role makes the config-bound chunk case reach its check;
        # every purely syntactic case answers exit 2 for any role.
        self.configure("workshop", role="ingester")
        for options in (("--pair", "Bad-ID", "--expires", future(), "--reason", "Bad ID"),
                        ("--pair", "client-x", "--reason", "Missing expiry"),
                        ("--pair", "client-x", "--expires", "tomorrow", "--reason", "Bad expiry"),
                        ("--begin", "up-x", "--client", "client-x", "--destination",
                         "imports/2026", "--chunks", "99", "--reason", "Too many chunks"),
                        ("--begin", "up-x", "--client", "client-x", "--destination",
                         "../escape", "--chunks", "1", "--reason", "Traversal"),
                        ("--send", "up-x", "--client", "client-x", "--chunk", "x", "--file",
                         "f.bin", "--reason", "Bad chunk"),
                        ("--watch-start", "inbox", "--chunks", "2", "--reason", "Stray option"),
                        ("--watch-start", "inbox", "--watch-pause", "inbox", "--reason",
                         "Two operations"),
                        ("--reason", "No operation at all")):
            with self.subTest(options=options):
                result = self.read_cli("workshop", *options)
                self.assertEqual(result.returncode, 2)
                self.assertIn("Supply exactly one change", result.stderr)
        help_result = self.read_cli("workshop", "--help", code=0)
        self.assertIn("Read a synthetic scoped content ingestion register", help_result.stdout)

    def test_conflicting_update_is_refused_and_the_artifact_removed(self):
        command, env = self.command("workshop", "en", "--pair", "client-x", "--expires",
                                    future(), "--reason", "Synthetic pairing")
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

            read_until(b"Type INGEST to confirm: ")
            os.write(master, b"INGEST\n")
            read_until(b"Review passphrase: ")
            # The journal grows during the ceremony: a conflicting update.
            events = self.events("workshop")
            events.append({"actor": "probe", "reason": "Conflict probe", "action": PAIRED,
                           "client": "probe-x", "expires": future(), "digest": "0" * 64,
                           "scope": "synthetic-workshop", "outcome": "success",
                           "time": "2026-08-01T00:00:00Z"})
            self.write_events("workshop", events)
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
            self.assertIn("The ingestion journal changed. Inspect it again before recording.",
                          transcript)
            # Only the probe event landed; the credential artifact was removed.
            self.assertEqual(len(self.events("workshop")), 19)
            self.assertFalse(self.credential("workshop", "client-x").exists())
        finally:
            os.close(master)
            if pid is not None:
                try:
                    os.kill(pid, 9)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def test_dependency_failures_are_honest_and_change_nothing(self):
        self.assertEqual(self.pair("workshop", "client-x")[0], 0)
        self.configure("workshop", role="ingester")
        self.assertEqual(self.begin().returncode, 0)
        chunk0 = self.chunk_file("workshop", "chunk0.bin", b"synthetic-chunk-0")
        chunk1 = self.chunk_file("workshop", "chunk1.bin", b"synthetic-chunk-1")
        self.assertEqual(self.send("up-x", 0, chunk0).returncode, 0)
        self.assertEqual(self.send("up-x", 1, chunk1).returncode, 0)
        # A read-only storage directory blocks the receipt: honest failure,
        # no journal change, and the upload stays resumable.
        storage = self.base / "workshop" / "storage"
        before = len(self.events("workshop"))
        storage.chmod(0o500)
        self.addCleanup(storage.chmod, 0o700)
        failed = self.read_cli("workshop", "--complete", "up-x", "--client", "client-x",
                               "--reason", "Blocked receipt")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("The finalization receipt could not be written.", failed.stderr)
        self.assertEqual(len(self.events("workshop")), before)
        self.assertFalse((storage / "imports").exists())
        storage.chmod(0o700)
        retried = self.read_cli("workshop", "--complete", "up-x", "--client", "client-x",
                                "--reason", "Synthetic completion", code=0)
        self.assertIn("Upload up-x completed", retried.stdout)
        self.assertTrue((storage / "imports" / "2026" / "up-x.json").is_file())

    def test_seeded_upload_resumes_across_a_restart(self):
        # The seeded up-resumable upload was begun before this process existed;
        # a fresh run continues it chunk by chunk (restart recovery).
        token = "0123456789abcdef0123456789abcdef"
        self.seed_credential("workshop", "client-a", token)
        self.configure("workshop", role="ingester")
        chunk = self.chunk_file("workshop", "chunk2.bin", b"synthetic-chunk-2")
        shown = self.read_cli("workshop", code=0)
        self.assertIn("up-resumable: in flight to imports/2026 (client-a, 2 of 3 chunks",
                      shown.stdout)
        sent = self.send("up-resumable", 2, chunk, client="client-a")
        self.assertEqual(sent.returncode, 0, sent.stderr)
        completed = self.read_cli("workshop", "--complete", "up-resumable", "--client",
                                  "client-a", "--reason", "Synthetic completion", code=0)
        digest = combined_digest([b"synthetic-chunk-0", b"synthetic-chunk-1",
                                  b"synthetic-chunk-2"])
        self.assertIn(f"Upload up-resumable completed: 3 chunks, digest {digest}.",
                      completed.stdout)


if __name__ == "__main__":
    unittest.main()
