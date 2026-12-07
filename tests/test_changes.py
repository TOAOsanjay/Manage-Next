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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from wsgiref.util import setup_testing_defaults

import auditlog


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name


class ChangeRegisterTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.phrase = secrets.token_hex(16)
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("change*.json"):
                shutil.copyfile(source, folder / source.name)
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(self.phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
            self.update_config(site, readers=[ACCOUNT], operators={ACCOUNT: {
                "grants": ["review", "schedule", "outcome", "rollback"],
                "credential": {"salt": salt.hex(), "verifier": digest.hex()},
            }})
        now = datetime.now(timezone.utc)
        self.times = [(now + timedelta(hours=offset)).strftime("%Y-%m-%dT%H:%M:%SZ") for offset in (-1, 1, 2, 3)]

    def config(self, site):
        return self.root / site / "changes.json"

    def update_config(self, site, **updates):
        path = self.config(site)
        path.write_text(json.dumps(json.loads(path.read_text()) | updates))

    def journal(self, site="workshop"):
        return self.root / site / "change-events.json"

    def command(self, parts, site, lang):
        return ([sys.executable, str(ROOT / "changes.py"), str(self.config(site)), *parts],
                {**os.environ, "CHANGES_LANG": lang})

    def cli(self, *parts, site="workshop", lang="en", code=0):
        command, env = self.command(parts, site, lang)
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=4)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    @contextmanager
    def terminal(self, *parts, site="workshop", lang="en"):
        command, env = self.command(parts, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            os.execve(command[0], command, env)
        output = bytearray()
        deadline = time.monotonic() + 6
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

    def decide(self, *parts, site="workshop", lang="en", confirm=None, phrase=None, code=0):
        prompt, password, word = (("Typ BEVESTIG", "Voer de oefenwachtzin", "BEVESTIG") if lang == "nl"
                                  else ("Type CONFIRM", "Re-enter the exercise passphrase", "CONFIRM"))
        with self.terminal(*parts, site=site, lang=lang) as (expect, send, finish):
            expect(prompt)
            send(word if confirm is None else confirm)
            if confirm is None or confirm == word:
                expect(password)
                send(self.phrase if phrase is None else phrase)
            status, text = finish()
        self.assertEqual(status, code, text)
        return text

    def schedule(self, key, start=1, end=2):
        return ("schedule", key, "--start", self.times[start], "--end", self.times[end],
                "--reason", "maintenance-window")

    def test_independent_english_and_dutch_review_execution_and_rollback(self):
        for site, lang, label, failure, rollback in (
            ("workshop", "en", "refresh of the booking board", "Execution failed", "Rollback approved (not performed)"),
            ("library", "nl", "opbouwen van de catalogusindex", "Uitvoering mislukt", "Terugdraaien afgewezen"),
        ):
            with self.subTest(site=site):
                before = self.cli("list", site=site, lang=lang).stdout
                self.assertIn(label, before)
                self.assertNotIn("synthetic-private", before)
                self.assertIn(label, self.decide("approve", "maintenance", "--reason", "ready", site=site, lang=lang))
                self.decide(*self.schedule("maintenance"), site=site, lang=lang)
                self.decide("fail", "maintenance", "--reason", "checks-failed", site=site, lang=lang)
                after = self.cli("show", "maintenance", site=site, lang=lang).stdout
                self.assertIn(failure, after)
                self.assertNotIn(rollback, after)
                decision, reason = (("approve-rollback", "restore-baseline") if site == "workshop"
                                    else ("decline-rollback", "rollback-risk"))
                choice = (decision, "maintenance", "--reason", reason)
                operators = json.loads(self.config(site).read_text())["operators"]
                grant = operators[ACCOUNT]["grants"].pop()
                self.update_config(site, operators=operators)
                self.assertEqual(self.cli(*choice, site=site, lang=lang, code=1).stdout, "")
                operators[ACCOUNT]["grants"].append(grant)
                self.update_config(site, operators=operators)
                self.decide(*choice, site=site, lang=lang, confirm="no", code=1)
                self.decide(*choice, site=site, lang=lang, phrase="wrong", code=1)
                self.decide(*choice, site=site, lang=lang)
                final = self.cli("show", "maintenance", site=site, lang=lang).stdout
                for item in (label, failure, rollback, self.times[1], ACCOUNT):
                    self.assertIn(item, final)
                self.assertNotIn("synthetic-private", final)
                self.cli(*choice, site=site, lang=lang, code=1)
                raw = self.journal(site).read_text()
                events = json.loads(raw)
                self.assertEqual([event["action"] for event in events],
                                 [f"changes.{verb}:maintenance" for verb in ("approve", "schedule", "fail", decision)])
                self.assertEqual({event["scope"] for event in events}, {f"synthetic-{site}"})
                self.assertEqual([event["outcome"] for event in events], ["success", "success", "failed", "success"])
                self.assertEqual([event["data"]["reason"] for event in events],
                                 ["ready", "maintenance-window", "checks-failed", reason])
                for private in ("synthetic-private", self.phrase, "verifier", "credential"):
                    self.assertNotIn(private, raw)
        shutil.copyfile(self.journal(), self.journal("library"))
        self.assertIn("inconsistent", self.cli("show", "maintenance", site="library", code=1).stderr)

    def test_schedule_conflicts_are_checked_again_after_concurrent_confirmation(self):
        keys = ("maintenance", "layout", "welcome")
        for key in keys:
            self.decide("approve", key, "--reason", "risk-mitigated")
        self.assertIn("start before end", self.cli(*self.schedule("maintenance", 2, 2), code=2).stderr)
        self.assertIn("future", self.cli(*self.schedule("maintenance", 0, 1), code=1).stderr)
        with self.terminal(*self.schedule("maintenance")) as first, self.terminal(*self.schedule("layout")) as second:
            for expect, send, _ in (first, second):
                expect("Type CONFIRM")
                send("CONFIRM")
                expect("Re-enter the exercise passphrase")
            for _, send, _ in (first, second):
                send(self.phrase)
            results = [finish() for _, _, finish in (first, second)]
        self.assertEqual(sorted(status for status, _ in results), [0, 1], results)
        self.assertIn("overlaps", next(output for status, output in results if status == 1))
        winner = next(event["action"].split(":")[1] for event in json.loads(self.journal().read_text())
                      if event["action"].startswith("changes.schedule:"))
        loser = next(key for key in keys[:2] if key != winner)
        self.assertIn("overlaps", self.cli(*self.schedule(loser), code=1).stderr)
        self.assertIn("overlaps", self.cli(*self.schedule(loser, 1, 3), code=1).stderr)
        self.decide(*self.schedule(loser, 2, 3))
        self.decide(*self.schedule("welcome"))
        self.assertIn("already been recorded", self.cli(*self.schedule(winner), code=1).stderr)
        self.decide("succeed", "welcome", "--reason", "checks-passed")
        self.assertIn("Execution succeeded", self.cli("show", "welcome").stdout)
        self.assertIn("current state", self.cli("fail", "welcome", "--reason", "checks-failed", code=1).stderr)

    def test_grants_reason_terminal_and_rejection_are_enforced(self):
        approve = ("approve", "maintenance", "--reason", "ready")
        self.update_config("library", readers=[ACCOUNT], operators={})
        denied = self.cli(*approve, site="library", lang="nl", code=1)
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(denied.stdout, "")
        self.update_config("library", readers=["different-operator"])
        self.assertIn("Access denied", self.cli("list", site="library", code=1).stderr)
        self.assertIn("Invalid command", self.cli("approve", "maintenance", code=2).stderr)
        result = self.cli("approve", "maintenance", "--reason", "secret-should-not-echo", code=2)
        self.assertNotIn("secret-should-not-echo", result.stderr)
        self.assertIn("interactive terminal", self.cli(*approve, code=1).stderr)
        self.assertIn("current state", self.cli(*self.schedule("maintenance"), code=1).stderr)
        self.assertIn("current state", self.cli("approve-rollback", "maintenance", "--reason", "restore-baseline", code=1).stderr)
        self.assertEqual(json.loads(self.journal().read_text()), [])
        self.assertEqual(json.loads(self.journal("library").read_text()), [])
        self.decide("reject", "maintenance", "--reason", "plan-incomplete")
        self.assertIn("Rejected", self.cli("show", "maintenance").stdout)
        self.assertIn("already been recorded", self.cli(*approve, code=1).stderr)
        self.assertIn("current state", self.cli(*self.schedule("maintenance"), code=1).stderr)

    def test_revised_proposal_is_not_approved_from_stale_preview(self):
        with self.terminal("approve", "maintenance", "--reason", "ready") as (expect, send, finish):
            expect("Type CONFIRM")
            source = self.root / "workshop" / "change-proposals.json"
            data = json.loads(source.read_text())
            data["proposals"]["maintenance"]["label"]["en"] = "Revised description"
            source.write_text(json.dumps(data))
            send("CONFIRM")
            expect("Re-enter the exercise passphrase")
            send(self.phrase)
            code, output = finish()
        self.assertEqual(code, 1, output)
        self.assertIn("Review it again", output)
        self.assertEqual(json.loads(self.journal().read_text()), [])

    def test_existing_audit_view_exposes_outcome_without_reason_or_proposal_copy(self):
        self.decide("approve", "maintenance", "--reason", "ready")
        self.decide(*self.schedule("maintenance"))
        self.decide("fail", "maintenance", "--reason", "checks-failed")
        config = self.root / "workshop" / "audit.json"
        config.write_text(json.dumps({"version": 1, "name": "Workshop", "readers": ["workshop-auditor"],
                                      "events": self.journal().name}))
        app = auditlog.create_app(config)
        env = {"PATH_INFO": "/api/events", "QUERY_STRING": "outcome=failed", "REMOTE_USER": "workshop-auditor"}
        setup_testing_defaults(env)
        statuses = []
        payload = b"".join(app(env, lambda status, headers: statuses.append(status)))
        self.assertEqual(statuses, ["200 OK"])
        event, = json.loads(payload)
        self.assertEqual(event, {"time": event["time"], "actor": ACCOUNT,
                                 "action": "changes.fail:maintenance", "outcome": "failed"})
