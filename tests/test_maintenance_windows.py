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
from unittest.mock import patch

import auditlog
import service_status
from test_service_status import Forms, request


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SITES = (("workshop", "en", "bookings", "workshop", "booking-window"),
         ("library", "nl", "catalog-search", "catalog", "search-window"))
START_PROGRESS = ("--state", "in-progress", "--reason", "observation")
COMPLETE = ("--state", "completed", "--reason", "observation")
CANCEL = ("--reason", "capacity-unavailable")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


class MaintenanceWindowsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.phrase = secrets.token_hex(16)
        for site, _, _, _, _ in SITES:
            shutil.copytree(ROOT / "examples" / site, self.root / site)
            salt = secrets.token_bytes(16)
            verifier = hashlib.scrypt(self.phrase.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
            self.update(site, readers=[ACCOUNT], operators={ACCOUNT: {
                "grants": ["create", "progress", "cancel"],
                "credential": {"salt": salt.hex(), "verifier": verifier.hex()},
            }})
        now = datetime.now(timezone.utc)
        self.times = [(now + timedelta(hours=i)).strftime("%Y-%m-%dT%H:%M:%SZ") for i in (-1, 1, 2, 3)]

    def config(self, site):
        return self.root / site / "maintenance-windows.json"

    def journal(self, site="workshop"):
        return self.root / site / "maintenance-window-events.json"

    def update(self, site, **fields):
        path = self.config(site)
        write_json(path, read_json(path) | fields)

    def command(self, parts, site, lang):
        return ([sys.executable, str(ROOT / "maintenance_windows.py"), str(self.config(site)), *parts],
                {**os.environ, "MAINTENANCE_WINDOWS_LANG": lang})

    def cli(self, *parts, site="workshop", lang="en", code=0):
        cmd, env = self.command(parts, site, lang)
        result = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=4)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    @contextmanager
    def terminal(self, *parts, site="workshop", lang="en"):
        cmd, env = self.command(parts, site, lang)
        pid, master = pty.fork()
        if pid == 0:
            os.execve(cmd[0], cmd, env)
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

    def create(self, key, target="bookings", start=1, end=2):
        return ("create", key, "--target", target, "--start", self.times[start], "--end", self.times[end],
                "--reason", "exercise")

    def race(self, first, second, *, site, lang):
        with self.terminal(*first, site=site, lang=lang) as left, self.terminal(*second, site=site, lang=lang) as right:
            for terminal in (left, right):
                self.confirm(terminal, lang)
            for terminal in (left, right):
                terminal[1](self.phrase)
            results = [terminal[2]() for terminal in (left, right)]
        self.assertEqual(sorted(status for status, _ in results), [0, 1], results)
        return next(text for status, text in results if status == 1)

    def test_scoped_bilingual_lifecycle_and_audit(self):
        for site, lang, target, _, key in SITES:
            with self.subTest(site=site):
                select_site = {"site": site, "lang": lang}
                create = self.create(key, target)
                revision = "revision" if lang == "en" else "revisie"
                operators = read_json(self.config(site))["operators"]
                self.update(site, operators={})
                denied = self.cli(*create, code=1, **select_site)
                self.assertIn("Access denied" if lang == "en" else "Geen toegang", denied)
                self.assertNotIn(key, denied)
                self.update(site, operators=operators)
                self.cli(*create, code=1, **select_site)  # No controlling terminal.
                self.decide(*create, yes=False, code=1, **select_site)
                self.decide(*create, phrase="incorrect", code=1, **select_site)
                self.assertEqual(read_json(self.journal(site)), [])
                self.assertIn(f"{revision} 1", self.decide(*create, **select_site))
                self.cli(*create, code=1, **select_site)
                self.cli("progress", key, "--revision", "1", *COMPLETE, code=1, **select_site)
                self.decide("progress", key, "--revision", "1", *START_PROGRESS, **select_site)
                barred_grants = {ACCOUNT: operators[ACCOUNT] | {"grants": ["create", "progress"]}}
                self.update(site, operators=barred_grants)
                self.cli("cancel", key, "--revision", "2", *CANCEL, code=1, **select_site)
                self.update(site, operators=operators)
                self.decide("progress", key, "--revision", "2", *COMPLETE, **select_site)
                self.cli("cancel", key, "--revision", "3", *CANCEL, code=1, **select_site)
                result = self.cli("show", key, **select_site)
                for expected in (target, ACCOUNT, self.times[1], self.times[2], f"{revision} 3",
                                 "Completed (reported)" if lang == "en" else "Afgerond (gemeld)"):
                    self.assertIn(expected, result)
                self.assertNotIn(self.phrase, self.journal(site).read_text())
                config = self.root / site / "windows-audit.json"
                write_json(config, {"version": 1, "name": site, "readers": [ACCOUNT], "events": self.journal(site).name})
                app = auditlog.create_app(config)
                code, payload = request(app, ACCOUNT, f"/api/events?lang={lang}")
                self.assertEqual(code, 200)
                events = json.loads(payload)
                self.assertCountEqual([event["action"] for event in events],
                                      [f"windows.{action}:{key}" for action in ("create", "progress", "progress")])
                self.assertTrue(all(event.keys() == {"actor", "action", "outcome", "time"} for event in events))
                self.assertEqual(request(app, "unlisted", "/api/events")[0], 403)
        self.assertNotIn("booking-window", self.cli("list", site="library", lang="nl"))
        self.cli("show", "booking-window", site="library", lang="nl", code=1)
        self.update("library", readers=["unlisted"], operators={})
        self.assertIn("Geen toegang", self.cli("list", site="library", lang="nl", code=1))

    def test_overlapping_creates_and_conflicting_updates_are_serialized(self):
        for site, lang, target, _, _ in SITES:
            with self.subTest(site=site):
                scope = {"site": site, "lang": lang}
                overlap = "overlaps" if lang == "en" else "overlapt"
                changed = "changed" if lang == "en" else "gewijzigd"
                parallel = "workshop-display" if site == "workshop" else "returns"
                self.cli(*self.create("unknown", target="unknown"), code=1, **scope)
                self.cli(*self.create("past", target, start=0), code=1, **scope)
                self.cli(*self.create("empty", target, end=1), code=2, **scope)
                self.assertIn(overlap, self.race(self.create("first", target), self.create("second", target), **scope))
                winner, = read_json(self.journal(site))
                key = winner["action"].split(":")[1]
                self.assertIn(overlap, self.cli(*self.create("contains", target, end=3), code=1, **scope))
                self.decide(*self.create("adjacent", target, start=2, end=3), **scope)
                self.decide(*self.create("parallel-target", parallel), **scope)
                self.assertIn(changed, self.race(("progress", key, "--revision", "1", *START_PROGRESS),
                                                 ("cancel", key, "--revision", "1", *CANCEL), **scope))
                events = [event for event in read_json(self.journal(site)) if event["action"].endswith(":" + key)]
                self.assertEqual([event["revision"] for event in events], [1, 2])
                revision = 2
                if events[-1]["action"].startswith("windows.progress:"):
                    self.decide("cancel", key, "--revision", "2", *CANCEL, **scope)
                    revision = 3
                unavailable = "current state" if lang == "en" else "huidige status"
                for action, args in (("progress", START_PROGRESS), ("cancel", CANCEL)):
                    self.assertIn(unavailable, self.cli(action, key, "--revision", str(revision), *args, code=1, **scope))
                report = self.cli("show", key, **scope)
                self.assertIn("Cancelled" if lang == "en" else "Geannuleerd", report)
                self.assertIn("Capacity unavailable" if lang == "en" else "Onvoldoende capaciteit", report)
                self.decide(*self.create("replacement", target), **scope)
                self.cli(*self.create(key, target), code=1, **scope)

    def test_unavailable_and_changed_sources_fail_closed(self):
        cancel = ("cancel", "recorded", "--revision", "1", *CANCEL)
        for site, lang, target, _, _ in SITES:
            with self.subTest(site=site):
                scope = {"site": site, "lang": lang}
                self.decide(*self.create("recorded", target), **scope)
                journal = self.journal(site)
                original = journal.read_bytes()
                with self.terminal(*cancel, **scope) as terminal:
                    self.confirm(terminal, lang)
                    journal.unlink()
                    terminal[1](self.phrase)
                    code, result = terminal[2]()
                self.assertEqual(code, 1, result)
                self.assertIn("unavailable" if lang == "en" else "niet beschikbaar", result)
                self.assertFalse(journal.exists())
                for bad in (b"{", b"{}", b"[{}]"):
                    journal.write_bytes(bad)
                    self.cli("list", code=1, **scope)
                    self.cli(*cancel, code=1, **scope)
                    self.assertEqual(journal.read_bytes(), bad)
                journal.write_bytes(original)
        shutil.copyfile(self.journal(), self.journal("library"))
        self.assertIn("inconsistent", self.cli("list", site="library", lang="nl", code=1))
        journal = self.journal()
        original = journal.read_bytes()
        with self.terminal(*cancel) as terminal:
            self.confirm(terminal, "en")
            operators = read_json(self.config("workshop"))["operators"]
            self.update("workshop", operators={})
            terminal[1](self.phrase)
            code, result = terminal[2]()
        self.assertEqual(code, 1, result)
        self.assertIn("configuration changed", result)
        self.assertEqual(journal.read_bytes(), original)
        self.update("workshop", operators=operators)
        with self.terminal(*cancel) as terminal:
            self.confirm(terminal, "en")
            events = read_json(journal)
            events[0]["data"]["reason"] = "planned-upkeep"
            write_json(journal, events)
            terminal[1](self.phrase)
            code, result = terminal[2]()
        self.assertEqual(code, 1, result)
        self.assertIn("window or configuration changed", result)
        self.assertEqual(read_json(journal), events)

    def test_notice_failure_and_cancellation_remain_independent_and_private(self):
        for site, lang, target, prefix, key in SITES:
            with self.subTest(site=site):
                folder = self.root / site
                source = folder / "status-proposals.json"
                notices = folder / "status-journal.json"
                copy = {"kind": "maintenance",
                        "en": {"title": "Synthetic interruption", "body": "The demo service is unavailable for 30 minutes."},
                        "nl": {"title": "Fictieve onderbreking", "body": "De oefendienst is 30 minuten niet beschikbaar."}}
                private = "internal-only-window-coordination"
                write_json(source, {key: {"public": copy, "reason": private}})
                before_source = source.read_bytes()
                app = service_status.create_app(folder / "service-status.json")
                reader, publisher = prefix + "-reader", prefix + "-publisher"
                root, review = f"/?lang={lang}", f"/review?lang={lang}"
                self.decide(*self.create(key, target), site=site, lang=lang)
                before_window = self.journal(site).read_bytes()
                self.assertNotIn(copy[lang]["title"], request(app, reader, root)[1])
                code, preview = request(app, publisher, review)
                self.assertEqual(code, 200)
                for locale in ("en", "nl"):
                    self.assertIn(copy[locale]["body"], preview)
                form = Forms(preview).forms["publish"]
                self.assertEqual(request(app, reader, review, form)[0], 403)
                source.unlink()
                self.assertEqual(request(app, publisher, review, form)[0], 503)
                self.assertIn(key, self.cli("show", key, site=site, lang=lang))
                source.write_bytes(before_source)
                with patch("snapshot.Path.replace", side_effect=OSError("synthetic publication failure")):
                    code, response = request(app, publisher, review, form)
                self.assertEqual(code, 503)
                self.assertIn(service_status.MESSAGES[lang]["unavailable"], response)
                self.assertEqual(read_json(notices), [])
                self.assertNotIn(copy[lang]["title"], request(app, reader, root)[1])
                self.assertEqual(self.journal(site).read_bytes(), before_window)
                self.assertEqual(request(app, publisher, review, form)[0], 303)
                published = notices.read_bytes()
                self.assertEqual(self.journal(site).read_bytes(), before_window)
                self.decide("cancel", key, "--revision", "1", *CANCEL, site=site, lang=lang)
                window = self.cli("show", key, site=site, lang=lang)
                self.assertIn("Cancelled" if lang == "en" else "Geannuleerd", window)
                self.assertEqual(notices.read_bytes(), published)
                self.assertEqual(source.read_bytes(), before_source)
                for locale in ("en", "nl"):
                    code, public = request(app, reader, f"/?lang={locale}")
                    self.assertEqual(code, 200)
                    self.assertIn(copy[locale]["body"], public)
                    for reason in (private, "exercise", "Scheduling exercise", "Planningsoefening",
                                   "capacity-unavailable", "Capacity unavailable", "Onvoldoende capaciteit"):
                        self.assertNotIn(reason, public)
                        self.assertNotIn(reason, published.decode())
                _, current = request(app, publisher, review)
                for reason in (private, "Planningsoefening", "Capacity unavailable", "Onvoldoende capaciteit"):
                    self.assertNotIn(reason, current)
                self.assertEqual(request(app, publisher, review, Forms(current).forms["withdraw"])[0], 303)
                self.assertNotIn(copy[lang]["title"], request(app, reader, root)[1])
                self.assertEqual(read_json(self.journal(site))[-1]["data"]["reason"], "capacity-unavailable")
