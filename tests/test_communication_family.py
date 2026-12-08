"""Family acceptance path: delivery, publication, moderation and feedback with synthetic recipients.

Two independent solution configurations (copies of examples/workshop and examples/library plus
purpose-built campaign solutions) witness the cross-block claims of the communication and
moderation family: consent-gated delivery that excludes unconfirmed and opted-out recipients,
duplicate-delivery refusal in the campaign journal, the publication workflow and the messaging
receiver, withheld moderated content, redacted feedback with independent evidence, and
cross-solution denial at every layer, in English and Dutch.
"""

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from socketserver import UnixStreamServer

import auditlog
import feedback
import messaging
import notifications
from incident_receiver import Receiver
from test_feedback import PASSWORD, Forms, request
from test_notifications import client
from test_risks import pty_exchange


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
NOW = "2030-01-01T10:00:00Z"
DUE = "2030-01-01T11:00:00Z"
INBOX_NOW = datetime(2026, 3, 5, 12, tzinfo=timezone.utc)

PUBLICATIONS_ENTRY = """
import os, sys
os.chdir(%r)
from types import SimpleNamespace
import publications
actor, now = sys.argv[1:3]
publications.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
publications._now = lambda: publications._instant(now)
del sys.argv[1:3]
sys.exit(publications.main())
""" % str(ROOT)

CAMPAIGNS_ENTRY = """
import os, sys
os.chdir(%r)
from types import SimpleNamespace
import campaigns
actor, now = sys.argv[1:3]
campaigns.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
campaigns.now_utc = lambda: campaigns._instant(now)
del sys.argv[1:3]
sys.exit(campaigns.main())
""" % str(ROOT)

MEDIA_ENTRY = """
import os, sys
os.chdir(%r)
from types import SimpleNamespace
import media_review
actor = sys.argv[1]
media_review.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
del sys.argv[1]
sys.exit(media_review.main())
""" % str(ROOT)

PROMPTS = {
    "en": (("Type CONFIRM", "CONFIRM"), ("Re-enter the exercise passphrase", None)),
    "nl": (("Typ BEVESTIG", "BEVESTIG"), ("Voer de oefenwachtzin", None)),
}
CODE_PROMPT = {"en": "Enter the local confirmation code", "nl": "Voer de lokale bevestigingscode in"}


class CommunicationFamilyAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.secret = secrets.token_hex(18)
        salt = secrets.token_bytes(16)
        digest = hashlib.scrypt(cls.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        cls.credential = {"salt": salt.hex(), "verifier": digest.hex()}

    # ---------------------------------------------------------------- fixtures

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for site in ("workshop", "library"):
            shutil.copytree(EXAMPLES / site, self.root / site)
        self.configure_publications()
        self.configure_media()
        self.build_campaigns()

    def write_json(self, path, data):
        path.write_text(json.dumps(data), encoding="utf-8")

    def read_json(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def configure_publications(self):
        for site, people in (("workshop", ("writer", "editor", "operator")),
                             ("library", ("catalog-editor", "catalog-operator"))):
            config = self.root / site / "publications.json"
            manifest = self.read_json(config)
            manifest["readers"] = [*people, "reader"]
            grants = {"writer": ["author", "review"], "editor": ["review"], "operator": ["schedule", "publish"],
                      "catalog-editor": ["author", "review"], "catalog-operator": ["schedule", "publish"]}
            manifest["operators"] = {name: {"grants": grants[name], "credential": self.credential}
                                     for name in people}
            self.write_json(config, manifest)

    def configure_media(self):
        for site in ("workshop", "library"):
            folder = self.root / site
            config = folder / "media-review.json"
            manifest = self.read_json(config)
            owner, reviewer = f"{site}-media-owner", f"{site}-reviewer"
            grants = {owner: ["preview", "consent", "review"], reviewer: ["preview", "review"],
                      f"{site}-dispatcher": ["publish"], f"{site}-auditor": ["audit"]}
            manifest["readers"] = [*grants, f"{site}-reader"]
            manifest["operators"] = {actor: {"grants": rights, "credential": self.credential}
                                     for actor, rights in grants.items()}
            if site == "workshop":
                shutil.copyfile(folder / "workshop-mark.bitmap", folder / "workshop-spare.bitmap")
                shutil.copyfile(folder / "workshop-mark.bitmap", folder / "workshop-extra.bitmap")
                for key, bitmap in (("workshop-spare", "workshop-spare.bitmap"),
                                    ("workshop-extra", "workshop-extra.bitmap")):
                    manifest["items"][key] = {"owner": owner, "bitmap": bitmap,
                                              "destinations": ["notice-board", "offline-board"]}
            self.write_json(config, manifest)

    def build_campaigns(self):
        copy = {"en": {"title": "Open evening", "body": "Join the practice open evening."},
                "nl": {"title": "Open avond", "body": "Kom naar de oefenopen avond."}}
        plans = {
            "campaigns-workshop": dict(
                scope="workshop", audience=["test-amber", "test-bee", "test-coral"], language="en",
                operators={"writer": ["author", "preview", "review"], "reviewer": ["review", "preview"],
                           "dispatcher": ["deliver"], "reporter": ["results", "audit"]},
                campaign=("open-evening", "campaign")),
            "campaigns-library": dict(
                scope="library", audience=["test-dove"], language="nl",
                operators={"library-writer": ["author", "preview", "review"],
                           "library-reviewer": ["review", "preview"], "library-dispatcher": ["deliver"],
                           "library-reporter": ["results", "audit"]},
                campaign=("open-avond", "campaign")),
        }
        self.campaigns = {}
        for name, plan in plans.items():
            folder = self.root / name
            folder.mkdir()
            author = next(actor for actor, grants in plan["operators"].items() if "author" in grants)
            settings = {
                "version": 1, "name": plan["scope"].title(), "journal": "journal.json",
                "readers": list(plan["operators"]), "mode": "synthetic-test-only", "scope": plan["scope"],
                "operators": {actor: {"grants": grants, "credential": self.credential}
                              for actor, grants in plan["operators"].items()},
                "recipients": {subject: {"actor": subject.removeprefix("test-"),
                                         "language": plan["language"], "credential": self.credential}
                               for subject in plan["audience"]},
                "confirmation_seconds": 600, "erasure_policy": "rights.json", "measurements": "measurements.json",
                "campaigns": {plan["campaign"][0]: {
                    "kind": plan["campaign"][1], "author": author, "channel": "notice-board", "copy": copy,
                    "audience": plan["audience"], "provider": {"type": "local-test", "behavior": "accept"}}},
            }
            self.write_json(folder / "solution.json", settings)
            self.write_json(folder / "journal.json", {"scope": plan["scope"], "events": []})
            self.write_json(folder / "rights.json", {"synthetic_erasures": ["test-coral"]})
            self.campaigns[plan["scope"]] = {"folder": folder, "language": plan["language"],
                                             "campaign": plan["campaign"][0]}

    # ---------------------------------------------------------------- helpers

    def assert_private(self, text):
        for private in (self.secret, *self.credential.values()):
            self.assertNotIn(private, text)

    def exchanges(self, lang, code=None):
        pairs = [(prompt, self.secret if answer is None else answer) for prompt, answer in PROMPTS[lang]]
        if code is not None:
            pairs.append((CODE_PROMPT[lang], code))
        return pairs

    def run_cli(self, entry, extra_argv, parts, actor, lang_var, lang, code=0):
        command = [sys.executable, "-c", entry, actor, *extra_argv, *parts]
        env = {**os.environ, lang_var: lang}
        result = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=8)
        text = result.stdout + result.stderr
        self.assert_private(text)
        self.assertEqual(result.returncode, code, text)
        return text

    def publications_cli(self, *parts, actor="reader", site="workshop", lang="en", now=NOW, code=0):
        return self.run_cli(PUBLICATIONS_ENTRY, [now, str(self.root / site / "publications.json")],
                            parts, actor, "PUBLICATIONS_LANG", lang, code)

    def publications_write(self, *parts, actor, site="workshop", lang="en", now=NOW, code=0):
        command = [sys.executable, "-c", PUBLICATIONS_ENTRY, actor, now,
                   str(self.root / site / "publications.json"), *parts]
        env = {**os.environ, "PUBLICATIONS_LANG": lang}
        status, transcript = pty_exchange(command, env, self.exchanges(lang), timeout=10)
        transcript = transcript.replace("\r\n", "\n")
        self.assert_private(transcript)
        self.assertEqual(status, code, transcript)
        return transcript

    def campaigns_solution(self, site):
        return str(self.campaigns[site]["folder"] / "solution.json")

    def campaigns_lang(self, site):
        return self.campaigns[site]["language"]

    def campaigns_cli(self, site, *parts, actor, lang=None, code=0):
        language = lang or self.campaigns_lang(site)
        return self.run_cli(CAMPAIGNS_ENTRY, [NOW, self.campaigns_solution(site)],
                            parts, actor, "CAMPAIGNS_LANG", language, code)

    def campaigns_write(self, site, *parts, actor, code=0, token=None):
        language = self.campaigns_lang(site)
        command = [sys.executable, "-c", CAMPAIGNS_ENTRY, actor, NOW, self.campaigns_solution(site), *parts]
        env = {**os.environ, "CAMPAIGNS_LANG": language}
        status, transcript = pty_exchange(command, env, self.exchanges(language, token), timeout=10)
        transcript = transcript.replace("\r\n", "\n")
        self.assert_private(transcript)
        self.assertEqual(status, code, transcript)
        return transcript

    def campaigns_journal(self, site):
        return self.campaigns[site]["folder"] / "journal.json"

    def media_cli(self, *parts, actor=None, site="workshop", lang="en", code=0):
        actor = actor or f"{site}-reader"
        return self.run_cli(MEDIA_ENTRY, [str(self.root / site / "media-review.json")],
                            parts, actor, "MEDIA_REVIEW_LANG", lang, code)

    def media_write(self, *parts, actor, site="workshop", lang="en", code=0):
        command = [sys.executable, "-c", MEDIA_ENTRY, actor, str(self.root / site / "media-review.json"), *parts]
        env = {**os.environ, "MEDIA_REVIEW_LANG": lang}
        status, transcript = pty_exchange(command, env, self.exchanges(lang), timeout=10)
        transcript = transcript.replace("\r\n", "\n")
        self.assert_private(transcript)
        self.assertEqual(status, code, transcript)
        return transcript

    def media_revision(self, key, site="workshop"):
        events = self.read_json(self.root / site / "media-journal.json")["events"]
        return len([event for event in events if event["key"] == key and event["command"] != "preview"])

    def media_events(self, site="workshop"):
        return self.read_json(self.root / site / "media-journal.json")["events"]

    # ---------------------------------------------------------------- delivery leg

    def test_delivery_requires_confirmed_consent_and_refuses_duplicates(self):
        # Workshop (English): approve independently, then deliver only to a confirmed recipient.
        preview = self.campaigns_cli("workshop", "preview", "open-evening", actor="writer")
        self.assertIn("[en] Open evening", preview)
        self.assertIn("[nl] Open avond", preview)
        revision = re.search(r"[a-f0-9]{64}", preview)[0]
        args = ("open-evening", "--revision", revision)
        self.assertIn("approval", self.campaigns_cli("workshop", "dispatch", *args,
                                                     actor="dispatcher", code=1))
        self.campaigns_write("workshop", "submit", *args, actor="writer")
        self.assertIn("cannot approve their own",
                      self.campaigns_cli("workshop", "approve", *args, actor="writer", code=1))
        self.campaigns_write("workshop", "approve", *args, actor="reviewer")

        # Consent: amber confirms, bee never confirms, coral confirms then opts out.
        challenge = self.campaigns_write("workshop", "subscribe", "open-evening", actor="amber")
        token = re.search(r"code: ([a-f0-9]{32})", challenge, re.IGNORECASE)[1]
        self.assertIn("Awaiting subscription",
                      self.campaigns_cli("workshop", "subscription", "open-evening", actor="amber"))
        self.campaigns_write("workshop", "confirm", "open-evening", actor="amber", token=token)
        self.assertIn("Subscription confirmed",
                      self.campaigns_cli("workshop", "subscription", "open-evening", actor="amber"))
        self.assertNotIn(token, self.campaigns_journal("workshop").read_text(encoding="utf-8"))
        self.campaigns_write("workshop", "subscribe", "open-evening", actor="bee")
        coral = re.search(r"code: ([a-f0-9]{32})",
                          self.campaigns_write("workshop", "subscribe", "open-evening", actor="coral"),
                          re.IGNORECASE)[1]
        self.campaigns_write("workshop", "confirm", "open-evening", actor="coral", token=coral)
        self.assertIn("Opted out", self.campaigns_write("workshop", "opt-out", "open-evening", actor="coral"))

        # Dispatch reaches the confirmed recipient only; a repeat dispatch is a recorded duplicate.
        self.campaigns_write("workshop", "dispatch", *args, actor="dispatcher")
        attempts = [event["data"]["results"] for event in self.read_json(self.campaigns_journal("workshop"))["events"]
                    if event["command"] == "dispatch"]
        self.assertEqual(attempts, [{"test-amber": "accepted"}])
        self.assertIn("already have a recorded attempt",
                      self.campaigns_cli("workshop", "dispatch", *args, actor="dispatcher", code=1))
        report = self.campaigns_cli("workshop", "results", "open-evening", actor="reporter")
        self.assertIn("1 accepted, 0 refused, 0 failed", report)
        self.assertIn("measurement missing; not zero", report)
        self.assertIn("Rewards are not authorized",
                      self.campaigns_cli("workshop", "reward", "open-evening", actor="writer", code=1))
        self.assertIn("does not authorize this handoff",
                      self.campaigns_cli("workshop", "erase", actor="bee", code=1))

        # Library (Dutch): the same consent-gated path with Dutch prompts and totals.
        preview = self.campaigns_cli("library", "preview", "open-avond", actor="library-writer")
        revision = re.search(r"[a-f0-9]{64}", preview)[0]
        args = ("open-avond", "--revision", revision)
        self.campaigns_write("library", "submit", *args, actor="library-writer")
        self.campaigns_write("library", "approve", *args, actor="library-reviewer")
        token = re.search(r"code: ([a-f0-9]{32})",
                          self.campaigns_write("library", "subscribe", "open-avond", actor="dove"),
                          re.IGNORECASE)[1]
        self.assertIn("Aanmelding bevestigd",
                      self.campaigns_write("library", "confirm", "open-avond", actor="dove", token=token))
        self.assertNotIn(token, self.campaigns_journal("library").read_text(encoding="utf-8"))
        self.campaigns_write("library", "dispatch", *args, actor="library-dispatcher")
        self.assertIn("1 geaccepteerd, 0 geweigerd, 0 mislukt",
                      self.campaigns_cli("library", "results", "open-avond", actor="library-reporter"))

        # Cross-solution: the workshop author is nobody in the library solution.
        self.assertIn("niet bevoegd",
                      self.campaigns_cli("library", "preview", "open-avond", actor="writer", code=1))

    # ---------------------------------------------------------------- publication leg

    def test_publication_review_dispatch_and_duplicate_copy_are_scoped(self):
        copy = str(self.root / "workshop" / "publication-copy.json")
        self.publications_write("draft", "practice", "--channel", "notice-board", "--copy", copy, actor="writer")
        self.publications_write("submit", "practice", "--revision", "1", actor="writer")
        self.assertIn("A different operator must review",
                      self.publications_cli("approve", "practice", "--revision", "2", actor="writer", code=1))
        self.publications_write("approve", "practice", "--revision", "2", actor="editor")
        self.publications_write("schedule", "practice", "--revision", "3", "--at", DUE, actor="operator")
        self.assertIn("scheduled time has not arrived",
                      self.publications_cli("dispatch", "practice", "--revision", "4",
                                            actor="operator", now=NOW, code=1))
        transcript = self.publications_write("dispatch", "practice", "--revision", "4",
                                             actor="operator", now=DUE)
        self.assertIn("practice: Published locally recorded.", transcript)
        events = self.read_json(self.root / "workshop" / "publication-journal.json")["events"]
        self.assertEqual(events[-1]["data"]["receipt"], "synthetic-workshop/notice-board/practice")
        # Re-delivery is refused twice over: the dispatched record cannot dispatch again, and the
        # same bilingual copy driven through a full second review is refused at dispatch.
        self.assertIn("not available in the current state",
                      self.publications_cli("dispatch", "practice", "--revision", "5",
                                            actor="operator", now=DUE, code=1))
        self.publications_write("draft", "practice-2", "--channel", "notice-board", "--copy", copy,
                                actor="writer")
        self.publications_write("submit", "practice-2", "--revision", "1", actor="writer")
        self.publications_write("approve", "practice-2", "--revision", "2", actor="editor")
        self.publications_write("schedule", "practice-2", "--revision", "3", "--at", DUE, actor="operator")
        self.assertIn("already published on this channel",
                      self.publications_cli("dispatch", "practice-2", "--revision", "4",
                                            actor="operator", now=DUE, code=1))
        shown = self.publications_cli("show", "practice")
        self.assertIn("Oefengereedschap staat klaar", shown)
        self.assertIn("synthetic-workshop/notice-board/practice", shown)
        # Cross-solution: a workshop identity is denied on the library configuration, in Dutch.
        self.assertIn("Geen toegang",
                      self.publications_cli("list", actor="writer", site="library", lang="nl", code=1))

    # ---------------------------------------------------------------- moderation leg

    def test_moderation_publishes_approved_and_withholds_rejected_content(self):
        owner, reviewer, dispatcher = "workshop-media-owner", "workshop-reviewer", "workshop-dispatcher"
        # Approved item: owner consent binds the previewed bitmap and one destination.
        bitmap = (self.root / "workshop" / "workshop-mark.bitmap").read_text(encoding="utf-8")
        self.assertIn(bitmap, self.media_write("preview", "workshop-mark", actor=owner))
        self.media_write("consent", "workshop-mark", "--revision", "0", "--destination", "notice-board",
                         actor=owner)
        self.media_write("preview", "workshop-mark", actor=reviewer)
        self.assertIn("Someone other than the media owner must review",
                      self.media_cli("approve", "workshop-mark", "--revision", "1",
                                     "--destination", "notice-board", actor=owner, code=1))
        self.media_write("approve", "workshop-mark", "--revision", "1", "--destination", "notice-board",
                         actor=reviewer)
        transcript = self.media_write("publish", "workshop-mark", "--revision", "2", actor=dispatcher)
        self.assertIn("Local receipt: workshop-media/notice-board/workshop-mark", transcript)

        # Rejected item: an independent rejection withholds the content from publication.
        self.media_write("preview", "workshop-spare", actor=owner)
        self.media_write("consent", "workshop-spare", "--revision", str(self.media_revision("workshop-spare")),
                         "--destination", "notice-board", actor=owner)
        self.media_write("preview", "workshop-spare", actor=reviewer)
        self.media_write("reject", "workshop-spare", "--revision", str(self.media_revision("workshop-spare")),
                         actor=reviewer)
        self.assertIn("not available in the current state",
                      self.media_cli("publish", "workshop-spare",
                                     "--revision", str(self.media_revision("workshop-spare")),
                                     actor=dispatcher, code=1))
        self.assertIn("Rejected", self.media_cli("list"))

        # Withdrawn consent: the owner ends consent and dispatch is blocked.
        self.media_write("preview", "workshop-extra", actor=owner)
        self.media_write("consent", "workshop-extra", "--revision", str(self.media_revision("workshop-extra")),
                         "--destination", "notice-board", actor=owner)
        self.media_write("withdraw", "workshop-extra", "--revision", str(self.media_revision("workshop-extra")),
                         actor=owner)
        self.assertIn("Consent withdrawn", self.media_cli("list"))
        self.media_cli("publish", "workshop-extra", "--revision", str(self.media_revision("workshop-extra")),
                       actor=dispatcher, code=1)
        self.assertNotIn("workshop-extra", [event["key"] for event in self.media_events()
                                            if event["command"] == "publish"])

        # The audit projection stays four fields wide and carries no bitmap bytes.
        audit = self.media_cli("audit", actor="workshop-auditor")
        rows = json.loads(audit)
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(set(row), {"time", "actor", "action", "outcome"})
        self.assertNotIn(bitmap, audit)

        # Cross-solution: a workshop reviewer is denied on the library queue, in Dutch.
        self.assertIn("Toegang geweigerd",
                      self.media_cli("preview", "library-mark", actor="workshop-reviewer",
                                     site="library", lang="nl", code=1))

    # ---------------------------------------------------------------- feedback leg

    def test_feedback_redacts_attachments_and_links_independent_evidence(self):
        now = 1800000000
        workshop = feedback.create_app(self.root / "workshop" / "feedback.json", clock=lambda: now)
        library = feedback.create_app(self.root / "library" / "feedback.json", clock=lambda: now)

        def form(app, action, user, route):
            code, body = request(app, user, route)
            self.assertEqual(code, 200)
            fields = Forms(body).forms[action]
            if action != "submit":
                fields.update(password=PASSWORD, confirm="yes")
            return fields

        # A member submits; the attachment name is discarded, never stored or echoed.
        fields = form(workshop, "submit", "workshop-member", "/")
        fields.update(message="Synthetic family note", proposal="Print the shelf number.",
                      attachment="family-private-sample.txt")
        code, receipt = request(workshop, "workshop-member", "/", fields)
        self.assertEqual(code, 201)
        journal = (self.root / "workshop" / "feedback-journal.json").read_text(encoding="utf-8")
        self.assertNotIn("family-private-sample", receipt + journal)
        record = json.loads(journal)[-1]
        rid = record["action"].split(":")[1]
        self.assertTrue(record["attachment_redacted"])

        # Only reviewers reach the inbox; the member is denied on the review surface.
        detail = "/inbox/" + rid
        self.assertEqual(request(workshop, "workshop-member", detail)[0], 403)
        decision = form(workshop, "decide", "workshop-reviewer", detail)
        decision.update(classification="idea", decision="accept")
        self.assertEqual(request(workshop, "workshop-reviewer", detail, decision)[0], 303)

        # The content-free audit projection shows the decision without the message body.
        audit_app = auditlog.create_app(self.root / "workshop" / "feedback-audit.json")
        code, rows = request(audit_app, "workshop-auditor", "/api/events")
        self.assertEqual(code, 200)
        self.assertIn("feedback.decide:" + rid, rows)
        self.assertNotIn("Synthetic family note", rows)

        # Cross-solution: the library reviewer is denied on the workshop inbox, and Dutch renders.
        self.assertEqual(request(workshop, "catalog-reviewer", detail)[0], 403)
        code, body = request(workshop, "workshop-reviewer", detail + "?lang=nl")
        self.assertEqual(code, 200)
        self.assertIn(feedback.MESSAGES["nl"]["redacted"], body)

        # The library's pre-seeded accepted decision links only to independent passing evidence.
        code, body = request(library, "catalog-reviewer", "/inbox/library-index")
        self.assertEqual(code, 200)
        link = form(library, "link", "catalog-reviewer", "/inbox/library-index")
        self.assertEqual(request(library, "catalog-reviewer", "/inbox/library-index", link)[0], 303)
        self.assertIn("catalog-check-01", request(library, "catalog-reviewer", "/inbox/library-index")[1])

    # ---------------------------------------------------------------- messaging and notification legs

    def test_messaging_delivery_is_idempotent_and_notifications_stay_scoped(self):
        socket_path = self.root / "workshop" / "notices.sock"
        database = self.root / "workshop" / "notices.sqlite3"
        server = UnixStreamServer(str(socket_path), Receiver)
        server.recipient = ("workshop", "synthetic-studio", "en")
        server.database = database
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        self.addCleanup(lambda: (server.shutdown(), thread.join(timeout=5), server.server_close(),
                                 socket_path.unlink(missing_ok=True)))

        config = self.root / "workshop" / "feedback.json"
        message = {"version": 1, "kind": "incident-notice", "scope": "workshop", "incident": "ws-14",
                   "party": "synthetic-studio", "lang": "en", "text": "Synthetic family notice",
                   "idempotency_key": "a1" * 32}
        messaging.deliver_local(config, "notices.sock", message)
        messaging.deliver_local(config, "notices.sock", dict(message))
        with sqlite3.connect(database) as connection:
            stored, = connection.execute("SELECT count(*) FROM notices").fetchone()
        self.assertEqual(stored, 1)
        # A same-key payload conflict is never acknowledged, and the endpoint cannot escape the solution.
        with self.assertRaises(ValueError):
            messaging.deliver_local(config, "notices.sock", dict(message, text="Conflicting notice"))
        with self.assertRaises(ValueError):
            messaging.deliver_local(config, "../library/notices.sock", message)

        # The notification inbox serves each granted account bilingually and denies foreign identities.
        app = notifications.create_app(self.root / "workshop" / "notification-inbox.json",
                                        clock=lambda: INBOX_NOW)
        member = client(app, "workshop-member")
        foreign = client(app, "catalog-member")
        code, html, _ = member("/")
        self.assertEqual(code, 200)
        self.assertIn("2 notifications · 2 unread", html)
        self.assertEqual(foreign("/")[0], 403)
        code, html, _ = member("/?notice=workbench-check")
        self.assertEqual(code, 200)
        self.assertIn("The practice workbench passed", html)
        code, html, _ = member("/?lang=nl&notice=workbench-check")
        self.assertEqual(code, 200)
        self.assertIn("gereedschapscontrole", html)
        self.assertIn("Markeren als gelezen", html)
        self.assertEqual(member("/?notice=guest-intro")[0], 404)


if __name__ == "__main__":
    unittest.main()
