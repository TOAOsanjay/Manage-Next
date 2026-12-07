import errno
import hashlib
import json
import os
import pty
import pwd
import resource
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
        self.phrases = {site: secrets.token_hex(16) for site in ("workshop", "library")}
        for site in ("workshop", "library"):
            folder = self.root / site
            folder.mkdir()
            for source in (ROOT / "examples" / site).glob("change*.json"):
                shutil.copyfile(source, folder / source.name)
            salt = secrets.token_bytes(16)
            digest = hashlib.scrypt(self.phrases[site].encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
            self.update_config(site, readers=[ACCOUNT], operators={ACCOUNT: {
                "grants": ["review", "schedule", "outcome", "dossier", "post-review", "close", "rollback"],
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
    def terminal(self, *parts, site="workshop", lang="en", fail_write=False):
        command, env = self.command(parts, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            if fail_write:
                # The CLI can authenticate and read, but its snapshot write will raise EFBIG.
                signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
                resource.setrlimit(resource.RLIMIT_FSIZE, (1, 1))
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
            for phrase in self.phrases.values():
                self.assertNotIn(phrase, text)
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

    def decide(self, *parts, site="workshop", lang="en", confirm=None, phrase=None, code=0, fail_write=False):
        with self.terminal(*parts, site=site, lang=lang, fail_write=fail_write) as (expect, send, finish):
            password, word = self.confirm(expect, send, lang, confirm)
            if confirm is None or confirm == word:
                expect(password)
                send(self.phrases[site] if phrase is None else phrase)
            status, text = finish()
        self.assertEqual(status, code, text)
        return text

    def confirm(self, expect, send, lang, confirm=None):
        prompt, password, word = (("Typ BEVESTIG", "Voer de oefenwachtzin", "BEVESTIG") if lang == "nl"
                                  else ("Type CONFIRM", "Re-enter the exercise passphrase", "CONFIRM"))
        expect(prompt)
        send(word if confirm is None else confirm)
        return password, word

    def race(self, first_parts, second_parts, *, site, lang):
        with self.terminal(*first_parts, site=site, lang=lang) as first, \
                self.terminal(*second_parts, site=site, lang=lang) as second:
            for expect, send, _ in (first, second):
                password, _ = self.confirm(expect, send, lang)
                expect(password)
            for _, send, _ in (first, second):
                send(self.phrases[site])
            results = [finish() for _, _, finish in (first, second)]
        self.assertEqual(sorted(status for status, _ in results), [0, 1], results)
        return next(output for status, output in results if status == 1)

    def create(self, key, site):
        return ("create", key, "--target", "exercise-target",
                "--label-en", f"New {site} exercise", "--label-nl", f"Nieuwe oefening {site}")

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
                for private in ("synthetic-private", self.phrases[site], "verifier", "credential"):
                    self.assertNotIn(private, raw)
        shutil.copyfile(self.journal(), self.journal("library"))
        self.assertIn("inconsistent", self.cli("show", "maintenance", site="library", code=1).stderr)

    def test_schedule_conflicts_are_checked_again_after_concurrent_confirmation(self):
        keys = ("maintenance", "layout", "welcome")
        for key in keys:
            self.decide("approve", key, "--reason", "risk-mitigated")
        self.assertIn("start before end", self.cli(*self.schedule("maintenance", 2, 2), code=2).stderr)
        self.assertIn("future", self.cli(*self.schedule("maintenance", 0, 1), code=1).stderr)
        loser_output = self.race(self.schedule("maintenance"), self.schedule("layout"), site="workshop", lang="en")
        self.assertIn("overlaps", loser_output)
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
            send(self.phrases["workshop"])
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

    def test_scoped_dossier_lifecycle_and_write_failures_in_both_languages(self):
        key = "refresh"
        for site, other, lang, expected in (
            ("workshop", "library", "en", (
                "does not exist", "Access denied", "Fresh authentication failed", "unavailable",
                "already exists", "No overlap", "overlaps", "outcome before", "before closing", "Dossier closed",
                "Execution succeeded")),
            ("library", "workshop", "nl", (
                "bestaat niet", "Geen toegang", "Opnieuw aanmelden mislukt", "niet beschikbaar",
                "bestaat al", "Geen overlap", "overlapt", "uitkomst van de oefening", "voordat je", "Dossier afgesloten",
                "Uitvoering mislukt")),
        ):
            with self.subTest(site=site):
                (unknown, denied, bad_auth, unavailable, duplicate, clear, conflict, needs_outcome, needs_review,
                 closed, outcome) = expected
                context = {"site": site, "lang": lang}
                create = self.create(key, site)
                before = self.journal(site).read_bytes()
                reference = f"https://example.invalid/{site}/exercise"
                note = f"Synthetic note for {site}"
                summary = f"Synthetic review for {site}"
                post = ("post-review", key, "--summary", summary)

                operators = json.loads(self.config(site).read_text())["operators"]
                grants = operators[ACCOUNT]["grants"]
                grants.remove("dossier")
                self.update_config(site, operators=operators)
                self.assertIn(denied, self.cli(*create, code=1, **context).stderr)
                grants.append("dossier")
                self.update_config(site, operators=operators)
                self.assertIn(bad_auth, self.decide(*create, phrase=self.phrases[other], code=1, **context))
                self.assertIn(unavailable, self.decide(*create, fail_write=True, code=1, **context))
                self.assertEqual(self.journal(site).read_bytes(), before)
                self.assertIn(unknown, self.cli("show", key, code=1, **context).stderr)
                self.assertIn(duplicate, self.cli(*self.create("maintenance", site), code=1, **context).stderr)
                self.assertIn(duplicate, self.race(create, create, **context))
                self.assertIn(duplicate, self.cli(*create, code=1, **context).stderr)

                detail = self.cli("show", key, **context).stdout
                label, foreign_label = ((f"Nieuwe oefening {site}", f"Nieuwe oefening {other}") if lang == "nl"
                                        else (f"New {site} exercise", f"New {other} exercise"))
                self.assertIn(label, detail)
                self.assertNotIn(foreign_label, detail)
                for url in ("file:///tmp/plan", "https://user@example.invalid", "https:///missing-host"):
                    self.assertIn("HTTPS", self.cli("link", key, "--url", url, code=2, **context).stderr)
                self.decide("link", key, "--url", reference, **context)
                self.decide("note", key, "--text", note, **context)
                self.assertIn(needs_outcome, self.cli(*post, code=1, **context).stderr)
                self.assertIn(needs_review, self.cli("close", key, code=1, **context).stderr)
                check = ("check-window", key, *self.schedule(key)[2:-2])
                self.assertIn(clear, self.cli(*check, **context).stdout)
                self.decide("approve", key, "--reason", "ready", **context)
                self.decide(*self.schedule(key), **context)
                self.assertIn(conflict, self.cli(*check, code=1, **context).stderr)
                self.assertIn(needs_outcome, self.cli(*post, code=1, **context).stderr)
                command, reason = ("succeed", "checks-passed") if lang == "en" else ("fail", "checks-failed")
                self.decide(command, key, "--reason", reason, **context)
                rollback = ("decline-rollback",) if lang == "nl" else ()
                if rollback:
                    self.decide(*rollback, key, "--reason", "baseline-intact", **context)
                self.assertIn(needs_review, self.cli("close", key, code=1, **context).stderr)
                for grant, step in (("post-review", post), ("close", ("close", key))):
                    grants.remove(grant)
                    self.update_config(site, operators=operators)
                    self.assertIn(denied, self.cli(*step, code=1, **context).stderr)
                    grants.append(grant)
                    self.update_config(site, operators=operators)
                    self.assertIn(bad_auth, self.decide(*step, phrase=self.phrases[other], code=1, **context))
                    before = self.journal(site).read_bytes()
                    self.assertIn(unavailable, self.decide(*step, fail_write=True, code=1, **context))
                    self.assertEqual(self.journal(site).read_bytes(), before)
                    self.decide(*step, **context)
                    self.cli(*step, code=1, **context)

                final = self.cli("show", key, **context).stdout
                for text in (note, reference, summary, outcome, closed):
                    self.assertIn(text, final)
                self.cli("note", key, "--text", "No further edits", code=1, **context)
                self.assertIn(conflict, self.cli(*check, code=1, **context).stderr)
                self.assertFalse(list(self.journal(site).parent.glob("tmp*")))
                events = json.loads(self.journal(site).read_bytes())
                steps = ("create", "link", "note", "approve", "schedule", command, *rollback, "post-review", "close")
                self.assertEqual([event["action"] for event in events], [f"changes.{step}:{key}" for step in steps])
                self.assertEqual({event["scope"] for event in events}, {f"synthetic-{site}"})

                config = self.config(site).with_name("audit.json")
                config.write_text(json.dumps({"version": 1, "name": site, "readers": [ACCOUNT],
                                              "events": self.journal(site).name}))
                env = {"PATH_INFO": "/api/events", "REMOTE_USER": ACCOUNT, "QUERY_STRING": f"lang={lang}"}
                setup_testing_defaults(env)
                statuses = []
                body = b"".join(auditlog.create_app(config)(env, lambda status, headers: statuses.append(status)))
                self.assertEqual(statuses, ["200 OK"])
                self.assertCountEqual(json.loads(body), [
                    {field: event[field] for field in ("actor", "time", "action", "outcome")} for event in events
                ])
                for missing in (command, "post-review"):
                    self.journal(site).write_text(json.dumps([
                        event for event in events if event["action"] != f"changes.{missing}:{key}"
                    ]))
                    self.assertIn(unavailable, self.cli("show", key, code=1, **context).stderr)

    def test_competing_decisions_and_stale_preview_in_both_languages(self):
        for site, lang, changed in (("workshop", "en", "Review it again"), ("library", "nl", "Beoordeel het opnieuw")):
            with self.subTest(site=site):
                context = {"site": site, "lang": lang}
                approve = ("approve", "maintenance", "--reason", "ready")
                reject = ("reject", "maintenance", "--reason", "plan-incomplete")
                with self.terminal(*approve, **context) as (expect, send, finish):
                    password, _ = self.confirm(expect, send, lang)
                    expect(password)
                    self.decide("note", "maintenance", "--text", "New evidence during approval", **context)
                    send(self.phrases[site])
                    status, output = finish()
                self.assertEqual(status, 1, output)
                self.assertIn(changed, output)
                self.race(approve, reject, **context)
                actions = [event["action"] for event in json.loads(self.journal(site).read_bytes())]
                self.assertEqual(actions[0], "changes.note:maintenance")
                self.assertIn(actions[1:], [["changes.approve:maintenance"], ["changes.reject:maintenance"]])
