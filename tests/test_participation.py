"""Acceptance for the participation workflows block (#138).

Synthetic participants and two independent solutions only. The same file
judges the Python CLI (default backend) and the isolated Rust addon
(``MN_BACKEND=rust`` remaps ``block_command`` to ``mn-participation``):
scoped access links shown once and journaled as digests, consent-gated
submission and calendar access, minimized exports, rate-limited reminders
through the local receiver, revocation, participant data rights and the
erasure ceremony. Denied, stale, duplicate, unavailable and cross-solution
paths are exercised locally; no live invitation or participant data.
"""

import hashlib
import json
import os
import pwd
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from string import Formatter
from socketserver import StreamRequestHandler, UnixStreamServer

from harness import block_command
from test_risks import pty_exchange


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
SCOPES = {"workshop": "synthetic-workshop", "library": "synthetic-library"}
GREETING = "Synthetic welcome: a fictional workshop series, no real data."
MESSAGE = "Synthetic participant message, private by default."
FEEDBACK = "Synthetic feedback answer."
SUBMISSION = "Synthetic content submission for the fictional workshop."


class Collector(StreamRequestHandler):
    """Local test receiver: acknowledge one JSON line, record it."""

    timeout = 3

    def handle(self):
        raw = self.rfile.readline(8192)
        if not raw.endswith(b"\n"):
            return
        try:
            message = json.loads(raw.decode("utf-8"))
        except ValueError:
            return
        self.server.collected.append(message)
        self.wfile.write(b"OK\n")


@contextmanager
def receiver(path):
    collected = []
    try:
        with UnixStreamServer(os.fspath(path), Collector) as server:
            server.collected = collected
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield collected
            finally:
                server.shutdown()
                thread.join(timeout=5)
    finally:
        path.unlink(missing_ok=True)


class ParticipationCatalogTest(unittest.TestCase):
    def test_catalog_parity(self):
        catalogs = {lang: json.loads((ROOT / "locales" / f"participation.{lang}.json")
                                     .read_text(encoding="utf-8")) for lang in ("en", "nl")}
        english, dutch = catalogs["en"], catalogs["nl"]
        self.assertEqual(english.keys(), dutch.keys())
        placeholders = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                self.assertEqual(placeholders(english[key]), placeholders(dutch[key]))


class ParticipationWorkflowTest(unittest.TestCase):
    VALID_DAYS = 30

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.today = datetime.now(timezone.utc).date()
        self.secret = secrets.token_hex(16)
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(self.secret.encode(), salt=salt, n=2**15, r=8, p=1,
                                  maxmem=64 * 1024**2)
        self.credential = {"salt": salt.hex(), "verifier": verifier.hex()}
        for name in SCOPES:
            folder = self.root / name
            (folder / "submissions").mkdir(parents=True)
            (folder / "participation-events.json").write_text("[]\n", encoding="utf-8")
            self.configure(name)

    # --- fixtures --------------------------------------------------------------

    def configure(self, solution, **updates):
        config = self.root / solution / "participation.json"
        if config.exists():
            base = json.loads(config.read_text(encoding="utf-8"))
        else:
            base = {
                "version": 1, "name": solution.capitalize(), "mode": "synthetic-test-only",
                "scope": SCOPES[solution], "events": "participation-events.json",
                "readers": [ACCOUNT], "organizers": [ACCOUNT],
                "credentials": {ACCOUNT: self.credential},
                "endpoint": "receive.sock", "submissions": "submissions",
                "valid_days": self.VALID_DAYS,
            }
        config.write_text(json.dumps({**base, **updates}), encoding="utf-8")

    def design(self, *extra, solution="workshop", lang="en", code=0):
        return self.cli(solution, "design", "--greeting", GREETING, "--reminder-days", "1",
                        *extra, lang=lang, code=code)

    def invite(self, participant, solution="workshop", days=7, lang="en", code=0):
        result = self.cli(solution, "invite", participant, "--days", str(days), lang=lang,
                          code=code)
        if code == 0:
            line = next(line for line in result.stdout.splitlines()
                        if line.startswith(("Access link", "Toegangslink")))
            return line.rsplit(" ", 1)[-1]
        return None

    def write_import(self, solution, entries, name="import.json"):
        path = self.root / solution / name
        path.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8")
        return name

    # --- launchers ---------------------------------------------------------------

    def command(self, solution, lang, options):
        return (block_command("participation", self.root / solution / "participation.json",
                              *options),
                {**os.environ, "PARTICIPATION_LANG": lang, "MN_ROOT": str(ROOT)})

    def cli(self, solution, *options, lang="en", code=0):
        command, env = self.command(solution, lang, options)
        result = subprocess.run(command, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=15)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def terminal(self, options, exchanges, *, code, lang="en", solution="workshop"):
        command, env = self.command(solution, lang, options)
        status, text = pty_exchange(command, env, exchanges, timeout=10)
        self.assertEqual(status, code, text)
        self.assertNotIn(self.secret, text)
        return text

    def prompts(self, word, lang="en"):
        if lang == "nl":
            return [(f"Typ {word}", word), ("Wachtzin: ", self.secret)]
        return [(f"Type {word}", word), ("Passphrase: ", self.secret)]

    def erase(self, participant, solution="workshop", lang="en", code=0):
        return self.terminal(("erase", participant),
                             self.prompts("VERWIJDEREN" if lang == "nl" else "ERASE", lang),
                             code=code, lang=lang, solution=solution)

    def export_content(self, solution="workshop", lang="en", code=0):
        return self.terminal(("export", "--content"),
                             self.prompts("EXPORTEREN" if lang == "nl" else "EXPORT", lang),
                             code=code, lang=lang, solution=solution)

    def journal(self, solution="workshop"):
        return self.root / solution / "participation-events.json"

    def events(self, solution="workshop"):
        return json.loads(self.journal(solution).read_text(encoding="utf-8"))

    def actions(self, solution="workshop"):
        return [event["action"] for event in self.events(solution)]

    def submissions_dir(self, solution="workshop", participant=None):
        path = self.root / solution / "submissions"
        return path if participant is None else path / participant

    # --- acceptance ----------------------------------------------------------------

    def test_scoped_grants_and_cross_solution_refusal(self):
        shown = self.cli("workshop", "show").stdout
        self.assertIn(f"Participation — Workshop (UTC: {self.today})", shown)
        self.assertIn("No invitation design recorded. Invitations stay closed.", shown)
        self.assertIn("No invitations issued.", shown)

        self.configure("library", readers=["different-synthetic-account"])
        denied = self.cli("library", "show", code=1, lang="nl")
        self.assertIn("Geen toegang voor deze oplossing en handeling.", denied.stderr)
        self.assertEqual(denied.stdout, "")
        self.configure("library", readers=[ACCOUNT])

        self.configure("workshop", organizers=[])
        original = self.journal().read_bytes()
        denied = self.cli("workshop", "design", "--greeting", "Niet toegestaan",
                          "--reminder-days", "1", code=1, lang="nl")
        self.assertIn("Geen toegang", denied.stderr)
        self.assertEqual(self.journal().read_bytes(), original)
        denied = self.cli("workshop", "export", code=1)
        self.assertIn("Access denied for this solution and action.", denied.stderr)
        self.configure("workshop", organizers=[ACCOUNT])

        self.design()
        token = self.invite("workshop-one")
        self.design(solution="library")
        self.invite("library-one", solution="library")
        foreign = self.cli("library", "respond", "--token", token, "--consent", code=1)
        self.assertIn("The access link is not valid for this solution.", foreign.stderr)
        self.assertEqual(self.actions("library"), ["participation.design.updated",
                                                   "participation.invitation.issued"])

        self.journal("library").write_bytes(self.journal().read_bytes())
        refused = self.cli("library", "show", code=1, lang="nl")
        self.assertIn("Het deelnemingslogboek van de oplossing is niet beschikbaar",
                      refused.stderr)
        self.assertEqual(refused.stdout, "")

    def test_design_gates_and_validation(self):
        blocked = self.cli("workshop", "invite", "workshop-one", "--days", "7", code=1)
        self.assertIn("Invitations are not configured.", blocked.stderr)
        self.cli("workshop", "import", "--source", "missing.json", code=1)
        self.cli("workshop", "remind", "workshop-one", code=1)

        self.design("--reminder-days", "0", code=2)
        self.design("--retention-days", "366", code=2)
        self.design("--greeting", "  padded  ", code=2)
        rejected = self.cli("workshop", "--as-of", str(self.today), "design", "--greeting",
                            GREETING, "--reminder-days", "1", code=2)
        self.assertIn("Invalid participation arguments.", rejected.stderr)

        saved = self.design("--feedback", "on", "--calendar", "on")
        self.assertIn("Invitation design saved. Saving does not invite anyone.", saved.stdout)
        event = self.events()[-1]
        self.assertEqual((event["scope"], event["actor"], event["action"], event["outcome"]),
                         ("synthetic-workshop", ACCOUNT, "participation.design.updated",
                          "success"))
        self.assertEqual(event["data"], {"greeting": GREETING, "feedback": True,
                                         "calendar": True, "reminder_days": 1,
                                         "retention_days": 90})
        shown = self.cli("workshop", "show").stdout
        self.assertIn("feedback on; calendar on; reminder interval 1 day(s); retention 90 day(s).",
                      shown)
        self.assertIn(GREETING, shown)
        dutch = self.cli("workshop", "show", lang="nl").stdout
        self.assertIn("feedback aan; agenda aan; herinneringsinterval 1 dag(en)", dutch)
        self.design("--feedback", "on", "--calendar", "on", code=1)
        self.assertIn("did not change",
                      self.cli("workshop", "design", "--greeting", GREETING,
                               "--reminder-days", "1", "--feedback", "on", "--calendar", "on",
                               code=1).stderr)

        token = self.invite("workshop-one")
        self.assertRegex(token, r"^[0-9a-f]{64}$")
        self.assertNotIn(token, self.journal().read_text(encoding="utf-8"))
        self.assertIn(hashlib.sha256(token.encode()).hexdigest(),
                      self.journal().read_text(encoding="utf-8"))
        over = self.cli("workshop", "invite", "workshop-two", "--days",
                        str(self.VALID_DAYS + 1), code=2)
        self.assertIn(f"between 1 and {self.VALID_DAYS}", over.stderr)
        bad = self.cli("workshop", "invite", "NotAnId", "--days", "7", code=2)
        self.assertIn("Invalid participant identifier.", bad.stderr)

    def test_invitation_lifecycle_expiry_and_duplicate_response(self):
        self.design()
        token = self.invite("workshop-one")
        issued = self.events()[-1]
        expires = (self.today + timedelta(days=7)).isoformat()
        self.assertEqual(issued["data"], {"participant": "workshop-one", "days": 7,
                                          "expires": expires,
                                          "token_digest": hashlib.sha256(token.encode())
                                          .hexdigest(), "origin": "invite"})

        duplicate = self.cli("workshop", "invite", "workshop-one", "--days", "7", code=1)
        self.assertIn("already has an open invitation", duplicate.stderr)

        stale = self.cli("workshop", "--as-of", str(self.today + timedelta(days=8)), "respond",
                         "--token", token, "--consent", code=1)
        self.assertIn(f"The access link expired on {expires} (UTC).", stale.stderr)
        stale_show = self.cli("workshop", "--as-of", str(self.today + timedelta(days=8)),
                              "show").stdout
        self.assertIn("workshop-one: expired;", stale_show)

        self.cli("workshop", "respond", "--token", secrets.token_hex(32), code=1)
        declined = self.cli("workshop", "respond", "--token", token, "--message", MESSAGE)
        self.assertIn("Response recorded for workshop-one.", declined.stdout)
        self.assertIn("the journal records no text", declined.stdout)
        self.assertNotIn(MESSAGE, self.journal().read_text(encoding="utf-8"))
        again = self.cli("workshop", "respond", "--token", token, "--consent", code=1)
        self.assertIn("A response is already recorded", again.stderr)

        blocked = self.cli("workshop", "submit", "--token", token, "--text", SUBMISSION,
                           code=1)
        self.assertIn("No consent recorded", blocked.stderr)
        self.assertIn("workshop-one: declined;", self.cli("workshop", "show").stdout)

        self.cli("workshop", "revoke", "workshop-one")
        revoked = self.cli("workshop", "rights", "--token", token, code=1)
        self.assertIn("not valid for this solution", revoked.stderr)
        self.assertIn("workshop-one: revoked;", self.cli("workshop", "show").stdout)

        fresh = self.invite("workshop-one")
        self.assertNotEqual(fresh, token)
        consented = self.cli("workshop", "respond", "--token", fresh, "--consent",
                             "--message", MESSAGE)
        self.assertIn("Response recorded for workshop-one.", consented.stdout)
        self.assertIn("workshop-one: consented;", self.cli("workshop", "show").stdout)

    def test_consent_gated_submission_calendar_and_feedback(self):
        self.design("--feedback", "off", "--calendar", "off")
        token = self.invite("workshop-one")
        no_response = self.cli("workshop", "submit", "--token", token, "--text", SUBMISSION,
                               code=1)
        self.assertIn("No response recorded", no_response.stderr)
        feedback_closed = self.cli("workshop", "respond", "--token", token, "--consent",
                                   "--feedback", FEEDBACK, code=1)
        self.assertIn("does not request feedback", feedback_closed.stderr)
        self.assertEqual(self.actions()[-1:], ["participation.invitation.issued"])
        self.cli("workshop", "respond", "--token", token, "--consent")

        calendar_closed = self.cli("workshop", "calendar", "--token", token, code=1)
        self.assertIn("does not offer calendar access", calendar_closed.stderr)

        submitted = self.cli("workshop", "submit", "--token", token, "--text", SUBMISSION)
        self.assertIn(f"Content submitted for workshop-one: {len(SUBMISSION)} characters.",
                      submitted.stdout)
        self.assertIn("private by default", submitted.stdout)
        event = self.events()[-1]
        self.assertEqual(event["action"], "participation.content.submitted")
        self.assertEqual(event["data"], {"participant": "workshop-one",
                                         "digest": hashlib.sha256(SUBMISSION.encode())
                                         .hexdigest(), "size": len(SUBMISSION)})
        self.assertNotIn(SUBMISSION, self.journal().read_text(encoding="utf-8"))
        stored = self.submissions_dir(participant="workshop-one") / "1.json"
        self.assertEqual(json.loads(stored.read_text(encoding="utf-8"))["text"], SUBMISSION)
        self.assertEqual(stored.stat().st_mode & 0o777, 0o600)
        self.cli("workshop", "submit", "--token", token, "--text", "Second synthetic entry")
        self.assertTrue((self.submissions_dir(participant="workshop-one") / "2.json").is_file())
        self.cli("workshop", "submit", "--token", token, "--text", "x" * 4001, code=2)

        self.design("--feedback", "on", "--calendar", "on")
        opened = self.cli("workshop", "calendar", "--token", token)
        self.assertIn("session 1 introduction", opened.stdout)
        self.assertIn("Calendar access recorded for workshop-one.", opened.stdout)
        self.assertEqual(self.events()[-1]["action"], "participation.calendar.accessed")
        self.assertEqual(self.events()[-1]["data"], {"participant": "workshop-one"})

        second = self.invite("workshop-two")
        self.cli("workshop", "respond", "--token", second, "--consent", "--message", MESSAGE,
                 "--feedback", FEEDBACK)
        folder = self.submissions_dir(participant="workshop-two")
        self.assertEqual(json.loads((folder / "message.json").read_text(encoding="utf-8"))
                         ["text"], MESSAGE)
        self.assertEqual(json.loads((folder / "feedback.json").read_text(encoding="utf-8"))
                         ["text"], FEEDBACK)
        self.assertNotIn(MESSAGE, self.journal().read_text(encoding="utf-8"))
        self.assertNotIn(FEEDBACK, self.journal().read_text(encoding="utf-8"))

    def test_import_is_all_or_nothing(self):
        self.design()
        source = self.write_import("workshop", [{"participant": "batch-one", "days": 5},
                                                {"participant": "batch-two", "days": 5}])
        imported = self.cli("workshop", "import", "--source", source)
        self.assertIn("Imported 2 invitations.", imported.stdout)
        tokens = [line.rsplit(" ", 1)[-1] for line in imported.stdout.splitlines()
                  if line.startswith("Access link")]
        self.assertEqual(len(tokens), 2)
        self.assertEqual(len(set(tokens)), 2)
        self.assertEqual(self.actions().count("participation.invitation.issued"), 2)
        self.assertEqual(self.events()[-1]["data"]["origin"], "import")

        self.cli("workshop", "respond", "--token", tokens[0], "--consent")
        conflicts = self.write_import("workshop", [{"participant": "batch-three", "days": 5},
                                                   {"participant": "batch-two", "days": 5}])
        refused = self.cli("workshop", "import", "--source", conflicts, code=1)
        self.assertIn("Nothing was imported.", refused.stderr)
        self.assertEqual(self.actions().count("participation.invitation.issued"), 2)

        duplicates = self.write_import("workshop", [{"participant": "batch-four", "days": 5},
                                                    {"participant": "batch-four", "days": 5}])
        self.cli("workshop", "import", "--source", duplicates, code=1)
        malformed = self.write_import("workshop", [{"participant": "batch-five"}])
        self.cli("workshop", "import", "--source", malformed, code=1)
        oversized = self.write_import(
            "workshop", [{"participant": f"batch-{index}", "days": 5}
                         for index in range(51)])
        self.cli("workshop", "import", "--source", oversized, code=1)
        outside = self.cli("workshop", "import", "--source", "../library/import.json", code=2)
        self.assertIn("Invalid participation arguments.", outside.stderr)
        self.assertEqual(self.actions().count("participation.invitation.issued"), 2)

    def test_reminders_rate_limited_through_local_receiver(self):
        self.design()
        self.invite("workshop-one")
        socket_path = self.root / "workshop" / "receive.sock"

        missing = self.cli("workshop", "remind", "workshop-one", code=1)
        self.assertIn("The local messaging receiver is unavailable.", missing.stderr)
        self.assertNotIn("participation.reminder.sent", self.actions())

        unknown = self.cli("workshop", "remind", "nobody-here", code=1)
        self.assertIn("No open invitation for nobody-here.", unknown.stderr)

        with receiver(socket_path) as collected:
            sent = self.cli("workshop", "remind", "workshop-one")
            self.assertIn("Reminder for workshop-one handed to the local receiver.",
                          sent.stdout)
            self.assertEqual(len(collected), 1)
            message = collected[0]
            self.assertEqual(message["version"], 1)
            self.assertEqual(message["kind"], "participation-reminder")
            self.assertEqual(message["scope"], "synthetic-workshop")
            self.assertEqual(message["participant"], "workshop-one")
            self.assertRegex(message["idempotency_key"], r"^[0-9a-f]{64}$")
            event = self.events()[-1]
            self.assertEqual(event["action"], "participation.reminder.sent")
            self.assertEqual(event["data"], {"participant": "workshop-one",
                                             "idempotency_key": message["idempotency_key"]})

            limited = self.cli("workshop", "remind", "workshop-one", code=1)
            self.assertIn("Reminder rate limit for workshop-one", limited.stderr)
            self.assertIn("The interval is 1 day(s).", limited.stderr)
            self.assertEqual(len(collected), 1)

            tomorrow = self.cli("workshop", "--as-of", str(self.today + timedelta(days=1)),
                                "remind", "workshop-one")
            self.assertIn("handed to the local receiver", tomorrow.stdout)
            self.assertEqual(len(collected), 2)
            self.assertNotEqual(collected[1]["idempotency_key"], message["idempotency_key"])

        gone = self.cli("workshop", "--as-of", str(self.today + timedelta(days=2)), "remind",
                        "workshop-one", code=1)
        self.assertIn("receiver is unavailable", gone.stderr)

        token = self.invite("workshop-two")
        with receiver(socket_path):
            self.cli("workshop", "remind", "workshop-two")
        self.cli("workshop", "respond", "--token", token, "--consent")
        answered = self.cli("workshop", "--as-of", str(self.today + timedelta(days=2)),
                            "remind", "workshop-two", code=1)
        self.assertIn("No open invitation for workshop-two.", answered.stderr)
        self.assertIn("reminders sent 1", self.cli("workshop", "show").stdout)

    def test_export_scoped_minimized_and_content_ceremony(self):
        self.design("--feedback", "on")
        token = self.invite("workshop-one")
        self.cli("workshop", "respond", "--token", token, "--consent", "--message", MESSAGE,
                 "--feedback", FEEDBACK)
        self.cli("workshop", "submit", "--token", token, "--text", SUBMISSION)

        self.configure("workshop", organizers=[])
        denied = self.cli("workshop", "export", code=1)
        self.assertIn("Access denied", denied.stderr)
        self.configure("workshop", organizers=[ACCOUNT])

        exported = json.loads(self.cli("workshop", "export").stdout)
        self.assertEqual(len(exported), 1)
        row = exported[0]
        self.assertEqual(row["participant"], "workshop-one")
        self.assertEqual(row["state"], "consented")
        self.assertEqual(row["response"]["consent"], True)
        self.assertNotIn("content", row)
        self.assertNotIn(MESSAGE, json.dumps(row))
        self.assertEqual(len(row["submissions"]), 1)
        self.assertNotIn("text", row["submissions"][0])
        self.assertEqual(self.events()[-1]["data"], {"content": False})

        no_tty = self.cli("workshop", "export", "--content", code=1)
        self.assertIn("interactive terminal", no_tty.stderr)
        original = self.journal().read_bytes()
        not_confirmed = self.terminal(("export", "--content"), [("Type EXPORT", "NO")],
                                      code=1)
        self.assertIn("Proposed register export including private participant content",
                      not_confirmed)
        self.assertIn("Action not confirmed.", not_confirmed)
        self.assertNotIn("Passphrase:", not_confirmed)
        wrong = self.terminal(("export", "--content"),
                              [("Type EXPORT", "EXPORT"), ("Passphrase: ", "wrong")], code=1)
        self.assertIn("Authentication failed.", wrong)
        self.assertEqual(self.journal().read_bytes(), original)

        full = self.export_content()
        rows = json.loads(full[full.index("["):full.rindex("]") + 1])
        content = rows[0]["content"]
        self.assertEqual(content["message"], MESSAGE)
        self.assertEqual(content["feedback"], FEEDBACK)
        self.assertEqual(content["submissions"], [SUBMISSION])
        self.assertEqual(self.events()[-1]["action"], "participation.register.exported")
        self.assertEqual(self.events()[-1]["data"], {"content": True})

        dutch = self.export_content(lang="nl")
        self.assertIn("Register geëxporteerd. Privéinhoud inbegrepen: aan.", dutch)

    def test_participant_rights_and_unauthorized_export(self):
        self.design()
        token = self.invite("workshop-one")
        other = self.invite("workshop-two")
        self.cli("workshop", "respond", "--token", token, "--consent", "--message", MESSAGE)
        self.cli("workshop", "submit", "--token", token, "--text", SUBMISSION)

        rights = json.loads(self.cli("workshop", "rights", "--token", token).stdout)
        self.assertEqual(rights["participant"], "workshop-one")
        self.assertEqual(rights["scope"], "synthetic-workshop")
        self.assertEqual(rights["content"]["message"], MESSAGE)
        self.assertEqual(rights["content"]["submissions"], [SUBMISSION])
        self.assertEqual(rights["invitation"]["origin"], "invite")
        before = len(self.events())
        self.cli("workshop", "rights", "--token", token)
        self.assertEqual(len(self.events()), before)

        foreign = self.cli("workshop", "rights", "--token", other, code=0)
        foreign_data = json.loads(foreign.stdout)
        self.assertEqual(foreign_data["participant"], "workshop-two")
        self.assertNotIn(MESSAGE, foreign.stdout)

        unknown = self.cli("workshop", "rights", "--token", secrets.token_hex(32), code=1)
        self.assertIn("not valid for this solution", unknown.stderr)
        self.cli("workshop", "revoke", "workshop-one")
        revoked = self.cli("workshop", "rights", "--token", token, code=1)
        self.assertIn("not valid for this solution", revoked.stderr)
        expired = self.cli("workshop", "--as-of", str(self.today + timedelta(days=8)),
                           "rights", "--token", other, code=1)
        self.assertIn("The access link expired", expired.stderr)

    def test_revocation_and_erasure_ceremony(self):
        self.design()
        token = self.invite("workshop-one")
        self.cli("workshop", "respond", "--token", token, "--consent", "--message", MESSAGE)
        self.cli("workshop", "submit", "--token", token, "--text", SUBMISSION)
        folder = self.submissions_dir(participant="workshop-one")
        self.assertTrue((folder / "message.json").is_file())

        unknown = self.cli("workshop", "revoke", "nobody-here", code=1)
        self.assertIn("No open invitation for nobody-here.", unknown.stderr)

        no_tty = self.cli("workshop", "erase", "workshop-one", code=1)
        self.assertIn("interactive terminal", no_tty.stderr)
        original = self.journal().read_bytes()
        not_confirmed = self.terminal(("erase", "workshop-one"), [("Type ERASE", "NO")],
                                      code=1)
        self.assertIn("Proposed erasure of all stored data for workshop-one", not_confirmed)
        self.assertIn("Action not confirmed.", not_confirmed)
        self.assertTrue(folder.is_dir())
        wrong = self.terminal(("erase", "workshop-one"),
                              [("Type ERASE", "ERASE"), ("Passphrase: ", "wrong")], code=1)
        self.assertIn("Authentication failed.", wrong)
        self.assertEqual(self.journal().read_bytes(), original)

        erased = self.erase("workshop-one")
        self.assertIn("Participant data erased: workshop-one.", erased)
        self.assertIn("the journal keeps the audit trail without content", erased)
        self.assertFalse(folder.exists())
        self.assertEqual(self.events()[-1]["action"], "participation.data.erased")
        self.assertEqual(self.events()[-1]["data"], {"participant": "workshop-one"})
        journal_text = self.journal().read_text(encoding="utf-8")
        self.assertNotIn(MESSAGE, journal_text)
        self.assertNotIn(SUBMISSION, journal_text)
        self.assertNotIn(token, journal_text)

        self.assertIn("workshop-one: erased.", self.cli("workshop", "show").stdout)
        already = self.cli("workshop", "erase", "workshop-one", code=1)
        self.assertIn("already erased", already.stderr)
        unknown = self.cli("workshop", "erase", "nobody-here", code=1)
        self.assertIn("No data for nobody-here", unknown.stderr)
        rows = json.loads(self.cli("workshop", "export").stdout)
        self.assertEqual(rows[0], {"participant": "workshop-one", "state": "erased"})
        refused = self.cli("workshop", "rights", "--token", token, code=1)
        self.assertIn("not valid for this solution", refused.stderr)

        fresh = self.invite("workshop-one")
        self.assertIn("workshop-one: invited;", self.cli("workshop", "show").stdout)
        self.cli("workshop", "respond", "--token", fresh, "--consent")

        self.cli("library", "design", "--greeting", GREETING, "--reminder-days", "2",
                 lang="nl")
        token_nl = self.invite("library-one", solution="library", lang="nl")
        self.assertIsNotNone(token_nl)
        ingetrokken = self.cli("library", "revoke", "library-one", lang="nl")
        self.assertIn("Uitnodiging ingetrokken: library-one.", ingetrokken.stdout)
        verwijderd = self.erase("library-one", solution="library", lang="nl")
        self.assertIn("Deelnemersgegevens verwijderd: library-one.", verwijderd)

    def test_conflict_and_unavailable_journal(self):
        self.design()
        token = self.invite("workshop-one")
        self.cli("workshop", "respond", "--token", token, "--consent", "--message", MESSAGE)

        def update_during_prompt():
            self.invite("workshop-two")
            return self.secret

        stale = self.terminal(("erase", "workshop-one"),
                              [("Type ERASE", "ERASE"), ("Passphrase: ", update_during_prompt)],
                              code=1)
        self.assertIn("The participation journal changed.", stale)
        self.assertTrue(self.submissions_dir(participant="workshop-one").is_dir())

        self.journal().unlink()
        missing = self.cli("workshop", "show", code=1)
        self.assertIn("The solution's participation journal is unavailable.", missing.stderr)
        self.journal().write_text("{not json", encoding="utf-8")
        self.cli("workshop", "show", code=1)
        self.journal().write_text(json.dumps([{"scope": "synthetic-library",
                                               "time": "2026-12-08T00:00:00Z",
                                               "actor": ACCOUNT,
                                               "action": "participation.design.updated",
                                               "outcome": "success",
                                               "data": {"greeting": "x", "feedback": False,
                                                        "calendar": False, "reminder_days": 1,
                                                        "retention_days": 90}}]),
                                  encoding="utf-8")
        foreign = self.cli("workshop", "show", code=1)
        self.assertIn("journal is unavailable", foreign.stderr)
        self.journal().write_text("[]\n", encoding="utf-8")
        reset = self.cli("workshop", "show").stdout
        self.assertIn("No invitation design recorded.", reset)

    def test_invalid_configuration_is_refused(self):
        self.configure("workshop", mode="production")
        self.cli("workshop", "show", code=2)
        self.configure("workshop", mode="synthetic-test-only", organizers=["outsider"])
        self.cli("workshop", "show", code=2)
        self.configure("workshop", organizers=[ACCOUNT], credentials={})
        self.cli("workshop", "show", code=2)
        self.configure("workshop", credentials={ACCOUNT: self.credential},
                       submissions="../library/submissions")
        refused = self.cli("workshop", "show", code=2)
        self.assertIn("Invalid participation configuration.", refused.stderr)
        self.configure("workshop", submissions="submissions", valid_days=0)
        self.cli("workshop", "show", code=2)


if __name__ == "__main__":
    unittest.main()
