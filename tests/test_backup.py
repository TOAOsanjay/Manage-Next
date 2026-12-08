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
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import backup
import recovery
from test_service_status import request


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SITES = (("workshop", "en", "restore-records", "workshop-reader"),
         ("library", "nl", "restore-loans", "catalog-reader"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


class BackupExecutionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.phrase = secrets.token_hex(16)
        for site, _, _, _ in SITES:
            shutil.copytree(ROOT / "examples" / site, self.root / site)
            salt = secrets.token_bytes(16)
            verifier = hashlib.scrypt(self.phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
            self.update(site, readers=[ACCOUNT], operators={ACCOUNT: {
                "grants": ["backup", "restore"],
                "credential": {"salt": salt.hex(), "verifier": verifier.hex()},
            }})

    def config(self, site):
        return self.root / site / "backup.json"

    def journal(self, site="workshop"):
        return self.root / site / "backup-events.json"

    def store(self, site="workshop"):
        return self.root / site / "backup-store"

    def update(self, site, **fields):
        path = self.config(site)
        write_json(path, read_json(path) | fields)

    def command(self, parts, site, lang):
        return ([sys.executable, str(ROOT / "backup.py"), str(self.config(site)), *parts],
                {**os.environ, "BACKUP_LANG": lang})

    def cli(self, *parts, site="workshop", lang="en", code=0):
        cmd, env = self.command(parts, site, lang)
        result = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    @contextmanager
    def terminal(self, *parts, site="workshop", lang="en"):
        cmd, env = self.command(parts, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            os.execve(cmd[0], cmd, env)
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

        def finish():
            nonlocal waited
            while read():
                pass
            _, status = os.waitpid(pid, 0)
            waited = True
            text = output.decode()
            self.assertNotIn(self.phrase, text)
            return os.waitstatus_to_exitcode(status), text

        try:
            yield expect, send, finish
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def confirm(self, terminal, lang, *, yes=True):
        word, prompt, password = (("BEVESTIG", "Typ BEVESTIG", "Voer de oefenwachtzin") if lang == "nl"
                                  else ("CONFIRM", "Type CONFIRM", "Re-enter the exercise passphrase"))
        expect, send, _ = terminal
        expect(prompt)
        send(word if yes else "no")
        if yes:
            expect(password)

    def decide(self, *parts, site="workshop", lang="en", code=0, yes=True, phrase=None):
        with self.terminal(*parts, site=site, lang=lang) as terminal:
            self.confirm(terminal, lang, yes=yes)
            if yes:
                terminal[1](self.phrase if phrase is None else phrase)
            status, text = terminal[2]()
        self.assertEqual(status, code, text)
        return text

    def prepared_run(self, site="workshop", lang="en"):
        self.decide("prepare-store", site=site, lang=lang)
        self.decide("run", "--reason", "exercise", site=site, lang=lang)
        return "run-0001"

    def test_scoped_bilingual_lifecycle_preserves_integrity_and_access(self):
        for site, lang, scenario, reader in SITES:
            with self.subTest(site=site):
                scope = {"site": site, "lang": lang}
                source = read_json(self.root / site / "backup-dataset.json")
                operators = read_json(self.config(site))["operators"]
                self.update(site, operators={})
                denied = self.cli("run", "--reason", "exercise", code=1, **scope)
                self.assertIn("Access denied" if lang == "en" else "Geen toegang", denied)
                self.update(site, operators=operators)
                self.cli("prepare-store", code=1, **scope)  # No controlling terminal.
                self.decide("prepare-store", yes=False, code=1, **scope)
                self.decide("prepare-store", phrase="incorrect", code=1, **scope)
                self.assertEqual(read_json(self.journal(site)), [])
                self.decide("prepare-store", **scope)
                self.assertTrue((self.store(site) / "protection.key").is_file())
                self.assertEqual((self.store(site) / "protection.key").stat().st_mode & 0o777, 0o600)
                self.assertIn("already exists" if lang == "en" else "bestaat al",
                              self.cli("prepare-store", code=1, **scope))
                # Separate authority: a backup-only operator cannot restore.
                self.update(site, operators={ACCOUNT: operators[ACCOUNT] | {"grants": ["backup"]}})
                self.decide("run", "--reason", "exercise", **scope)
                self.assertIn("Access denied" if lang == "en" else "Geen toegang",
                              self.cli("restore", "run-0001", "--target", "drill", code=1, **scope))
                self.update(site, operators=operators)
                self.decide("restore", "run-0001", "--target", "drill", **scope)
                restored = read_json(self.root / site / "drill" / "dataset.json")
                self.assertEqual(restored["records"], source["records"])
                self.assertEqual(restored["access"], source["access"])
                self.assertEqual(restored["scope"], source["scope"])
                status = read_json(self.root / site / "recovery-status.json")
                self.assertEqual(status["backup_coverage"]["protected"], len(source["records"]))
                self.assertEqual(status["backup_coverage"]["expected"], len(source["records"]))
                self.assertEqual(status["recovery_test"]["result"], "passed")
                drills = read_json(self.root / site / "recovery-drills.json")
                self.assertEqual(drills["scope"], site)
                self.assertIn(scenario, drills["drills"])
                report = drills["drills"][scenario]["report"]
                self.assertIn("synthetic", report["en"].lower())
                self.assertIn("fictief", report["nl"].lower())
                # The existing read-only recovery block consumes the published drill.
                app = recovery.create_app(self.root / site / "recovery.json")
                code, body = request(app, reader, f"/api/status?lang={lang}")
                self.assertEqual(code, 200)
                self.assertEqual(json.loads(body)["scenarios"][scenario]["state"], "met")
                listing = self.cli("list", **scope)
                self.assertIn("run-0001", listing)
                self.assertIn("Succeeded" if lang == "en" else "Geslaagd", listing)
                self.assertIn("drill", self.cli("show", "run-0001", **scope))
                self.assertNotIn(self.phrase, self.journal(site).read_text())
        self.assertEqual(read_json(self.journal("workshop"))[0]["scope"], "workshop")
        self.assertEqual(read_json(self.journal("library"))[0]["scope"], "library")

    def test_interrupted_partial_and_failed_restores_leave_nothing_accepted(self):
        site = "workshop"
        config = self.config(site)
        solution = backup._load(config)
        self.assertIsNone(backup._execute_prepare(config, solution, ACCOUNT))
        failure, run_id = backup._execute_run(config, solution, ACCOUNT, "exercise")
        self.assertIsNone(failure)
        source = read_json(self.root / site / "backup-dataset.json")

        def interrupt(index, key, file):
            if index == 1:
                raise InterruptedError("synthetic interruption")

        def partial(index, key, file):
            if index == 1:
                file.truncate(15)

        def drift(index, key, file):
            if key is None:
                altered = dict(source, access={s: p[:-1] for s, p in source["access"].items() if len(p) > 1})
                file.seek(0)
                file.truncate()
                file.write(json.dumps(altered, ensure_ascii=False))
                file.flush()

        for name, adapter, expected in (("interrupted", interrupt, "interrupted"),
                                        ("partial", partial, "integrity_mismatch"),
                                        ("grants", drift, "grants_mismatch")):
            with self.subTest(name=name):
                target = f"restore-{name}"
                failure, drill = backup._execute_restore(config, solution, ACCOUNT, run_id, target,
                                                         write_record=adapter)
                self.assertEqual(failure, expected)
                self.assertIsNone(drill)
                self.assertFalse((self.root / site / target).exists())
                self.assertEqual(list((self.root / site).glob(f"{target}.staging-*")), [])
                events = read_json(self.journal(site))
                self.assertEqual(events[-1]["outcome"], "interrupted" if name == "interrupted" else "failed")
                self.assertEqual(events[-1]["data"]["failure"], expected)
                self.assertEqual(read_json(self.root / site / "recovery-status.json")["recovery_test"]["result"],
                                 "failed")
        # The last successful drill evidence survives a later failed attempt.
        self.decide("restore", run_id, "--target", "restore-good", site=site)
        drills = read_json(self.root / site / "recovery-drills.json")
        self.assertIn("restore-records", drills["drills"])

    def test_tampered_artifact_and_wrong_key_are_refused(self):
        site = "workshop"
        config = self.config(site)
        solution = backup._load(config)
        backup._execute_prepare(config, solution, ACCOUNT)
        _, run_id = backup._execute_run(config, solution, ACCOUNT, "exercise")
        artifact = self.store(site) / f"{run_id}.backup"
        original = read_json(artifact)
        tampered = dict(original)
        cipher = bytes.fromhex(tampered["ciphertext"])
        tampered["ciphertext"] = bytes([cipher[0] ^ 0xFF]) + cipher[1:]
        tampered["ciphertext"] = tampered["ciphertext"].hex()
        write_json(artifact, tampered)
        failure, _ = backup._execute_restore(config, solution, ACCOUNT, run_id, "restore-tamper")
        self.assertEqual(failure, "tampered")
        self.assertFalse((self.root / site / "restore-tamper").exists())
        write_json(artifact, original)
        keyfile = self.store(site) / "protection.key"
        good_key = keyfile.read_text()
        keyfile.write_text(secrets.token_bytes(32).hex())
        failure, _ = backup._execute_restore(config, solution, ACCOUNT, run_id, "restore-key")
        self.assertEqual(failure, "bad_key")
        keyfile.write_text(good_key)
        self.decide("restore", run_id, "--target", "restore-ok", site=site)
        self.assertTrue((self.root / site / "restore-ok" / "dataset.json").is_file())

    def test_cross_solution_denial_and_boundaries(self):
        self.prepared_run("workshop")
        self.prepared_run("library", "nl")
        # A foreign artifact copied into another solution's store is refused by scope.
        shutil.copyfile(self.store("workshop") / "run-0001.backup", self.store("library") / "run-0002.backup")
        config = self.config("library")
        solution = backup._load(config)
        events, runs, _ = backup._history(config, solution)
        events.append({"scope": "library", "time": "2026-12-08T00:00:00Z", "actor": ACCOUNT,
                       "action": "backup.run:run-0002", "outcome": "success", "revision": 1,
                       "data": {"reason": "exercise", "expected": 3, "protected": 3, "digest": "0" * 64}})
        write_json(self.journal("library"), events)
        self.assertIn("andere oplossing",
                      self.cli("restore", "run-0002", "--target", "foreign", site="library", lang="nl", code=1))
        self.assertFalse((self.root / "library" / "foreign").exists())
        # An unlisted identity is denied; the CLI authorizes the local OS account.
        self.update("library", readers=["unlisted"], operators={})
        self.assertIn("Geen toegang", self.cli("list", site="library", lang="nl", code=1))
        # Path boundaries are rejected at load.
        for field, value in (("dataset", "../foreign.json"), ("store", "../store"),
                             ("publish", {"status": "../foreign.json", "drills": "recovery-drills.json"})):
            with self.subTest(field=field):
                self.update("workshop", **{field: value})
                with self.assertRaises(ValueError):
                    backup._load(self.config("workshop"))

    def test_refusals_target_exists_unknown_and_unavailable(self):
        site = "workshop"
        self.prepared_run(site)
        self.assertIn("fresh empty name", self.cli("restore", "run-0001", "--target", "backup-store", code=1))
        self.assertIn("lowercase target", self.cli("restore", "run-0001", "--target", "Bad.Name", code=2, site=site))
        self.assertIn("No successful backup", self.cli("restore", "run-9999", "--target", "x", code=1))
        self.decide("restore", "run-0001", "--target", "restore-first")
        self.assertIn("already exists", self.cli("restore", "run-0001", "--target", "restore-first", code=1))
        # A foreign or corrupt journal fails closed without modification.
        journal = self.journal(site)
        original = journal.read_bytes()
        events = read_json(journal)
        events[0]["scope"] = "library"
        write_json(journal, events)
        self.assertIn("unavailable", self.cli("list", code=1))
        self.assertEqual(read_json(journal)[0]["scope"], "library")
        journal.write_bytes(original)
        for bad in (b"{", b"{}", b"[{}]"):
            journal.write_bytes(bad)
            self.cli("list", code=1)
            self.assertEqual(journal.read_bytes(), bad)
        journal.write_bytes(original)

    def test_run_failure_is_reported_and_coverage_unchanged(self):
        site = "workshop"
        config = self.config(site)
        solution = backup._load(config)
        backup._execute_prepare(config, solution, ACCOUNT)
        before = read_json(self.root / site / "recovery-status.json")
        real_write = backup.write_snapshot

        def fail_artifact(path, value, **kwargs):
            if str(path).endswith(".backup"):
                raise OSError("synthetic write failure")
            return real_write(path, value, **kwargs)

        with patch("backup.write_snapshot", side_effect=fail_artifact):
            failure, run_id = backup._execute_run(config, solution, ACCOUNT, "exercise")
        self.assertEqual(failure, "write_failed")
        self.assertIsNone(run_id)
        self.assertEqual(list(self.store(site).glob("*.backup")), [])
        events = read_json(self.journal(site))
        self.assertEqual(events[-1]["outcome"], "failed")
        self.assertEqual(events[-1]["data"]["protected"], 0)
        self.assertEqual(read_json(self.root / site / "recovery-status.json"), before)

    def test_launcher_help_and_invalid_config_in_both_languages(self):
        program = ROOT / "backup.py"
        for lang, help_word, invalid_word in (("en", "Usage:", "Invalid backup"), ("nl", "Gebruik:", "Ongeldige back-up")):
            with self.subTest(lang=lang):
                env = os.environ | {"BACKUP_LANG": lang}
                help_result = subprocess.run([sys.executable, program, "--help"], env=env, capture_output=True, text=True)
                self.assertEqual(help_result.returncode, 0)
                self.assertIn(help_word, help_result.stdout)
                invalid = subprocess.run([sys.executable, program, str(self.root / "missing.json"), "list"],
                                         env=env, capture_output=True, text=True)
                self.assertEqual(invalid.returncode, 2)
                self.assertIn(invalid_word, invalid.stderr)