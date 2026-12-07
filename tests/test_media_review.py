import errno
import hashlib
import json
import os
import pty
import secrets
import select
import shutil
import signal
import string
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from auditlog import create_app


ROOT = Path(__file__).resolve().parents[1]
# Substitute only OS account lookup; use the real CLI, scrypt and terminal confirmation.
ENTRY = """
import sys
from types import SimpleNamespace
import media_review
actor = sys.argv.pop(1)
media_review.pwd.getpwuid = lambda uid: SimpleNamespace(pw_name=actor)
sys.exit(media_review.main())
"""


class MediaReviewTest(unittest.TestCase):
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
        self.owner = {site: f"{site}-media-owner" for site in ("workshop", "library")}
        for site in self.owner:
            folder = self.root / site
            folder.mkdir()
            for name in ("media-review.json", "media-journal.json", f"{site}-mark.bitmap"):
                shutil.copyfile(ROOT / "examples" / site / name, folder / name)
            self.journal(site).chmod(0o660)
            grants = {self.owner[site]: ["preview", "consent", "review"], f"{site}-reviewer": ["preview", "review"],
                      "dispatcher": ["publish"], "auditor": ["audit"]}
            config = self.config(site)
            manifest = json.loads(config.read_text())
            manifest["readers"] = [*grants, "reader"]
            manifest["operators"] = {actor: {"grants": rights, "credential": self.credential}
                                     for actor, rights in grants.items()}
            config.write_text(json.dumps(manifest))

    def config(self, site):
        return self.root / site / "media-review.json"

    def journal(self, site):
        return self.root / site / "media-journal.json"

    def events(self, site):
        return json.loads(self.journal(site).read_text())["events"]

    def bitmap(self, site):
        return self.root / site / f"{site}-mark.bitmap"

    def command(self, parts, actor, site, lang):
        return ([sys.executable, "-B", "-c", ENTRY, actor, str(self.config(site)), *parts],
                {**os.environ, "MEDIA_REVIEW_LANG": lang})

    def cli(self, *parts, actor="reader", site="workshop", lang="en", code=0):
        command, env = self.command(parts, actor, site, lang)
        result = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, start_new_session=True, timeout=5)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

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
            return output.decode()

        def send(answer):
            os.write(master, (answer + "\n").encode())

        prompt, word, password = (("Typ BEVESTIG", "BEVESTIG", "Voer de oefenwachtzin") if lang == "nl"
                                  else ("Type CONFIRM", "CONFIRM", "Re-enter the exercise passphrase"))

        def confirm(phrase=None):
            expect(prompt)
            send(word)
            expect(password)
            send(self.secret if phrase is None else phrase)

        def finish():
            nonlocal waited
            while read():
                pass
            _, status = os.waitpid(pid, 0)
            waited = True
            text = output.decode().replace("\r\n", "\n")
            for private in (self.secret, *self.credential.values()):
                self.assertNotIn(private, text)
            return os.waitstatus_to_exitcode(status), text

        try:
            yield expect, send, confirm, finish
        finally:
            os.close(master)
            if not waited:
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)

    def decide(self, *parts, code=0, **options):
        with self.terminal(*parts, **options) as (_, _, confirm, finish):
            confirm()
            status, text = finish()
        self.assertEqual(status, code, text)
        return text

    def consent(self, site, destination, lang="en"):
        key = f"{site}-mark"
        self.decide("preview", key, actor=self.owner[site], site=site, lang=lang)
        return self.decide("consent", key, "--revision", "0", "--destination", destination,
                           actor=self.owner[site], site=site, lang=lang)

    def approve(self, site, destination, lang="en"):
        key = f"{site}-mark"
        self.decide("preview", key, actor=f"{site}-reviewer", site=site, lang=lang)
        return self.decide("approve", key, "--revision", "1", "--destination", destination,
                           actor=f"{site}-reviewer", site=site, lang=lang)

    def test_scoped_preview_and_publish_denials_before_storage(self):
        bitmap = self.bitmap("workshop").read_text()
        listing = self.cli("list")
        self.assertIn("workshop-mark", listing)
        self.assertNotIn(bitmap, listing)
        self.assertNotIn(bitmap, self.cli("preview", "workshop-mark", code=1))
        self.assertIn("not available in the current state", self.cli(
            "publish", "workshop-mark", "--revision", "0", actor="dispatcher", code=1))
        self.assertIn("Access denied", self.cli("publish", "workshop-mark", "--revision", "0", code=1))
        self.assertFalse(self.events("workshop"))
        self.journal("library").unlink()
        denied = self.cli("preview", "library-mark", actor="workshop-reviewer", site="library", lang="nl", code=1)
        self.assertIn("Toegang geweigerd", denied)
        self.assertIn("niet beschikbaar", self.cli("list", site="library", lang="nl", code=1))

    def test_preview_requires_confirmation_and_fresh_authentication(self):
        bitmap = self.bitmap("workshop").read_text()
        opts = {"actor": self.owner["workshop"]}
        self.assertNotIn(bitmap, self.cli("preview", "workshop-mark", code=1, **opts))
        with self.terminal("preview", "workshop-mark", **opts) as (expect, send, _, finish):
            self.assertNotIn(bitmap.splitlines()[0], expect("Type CONFIRM"))
            send("NO")
            status, text = finish()
        self.assertEqual(status, 1, text)
        self.assertIn("Not confirmed", text)
        self.assertNotIn(bitmap, text)
        with self.terminal("preview", "workshop-mark", **opts) as (_, _, confirm, finish):
            confirm("wrong passphrase")
            status, text = finish()
        self.assertEqual(status, 1, text)
        self.assertIn("Authentication failed", text)
        self.assertNotIn(bitmap, text)
        self.assertFalse(self.events("workshop"))
        self.assertIn(bitmap, self.decide("preview", "workshop-mark", **opts))

    def test_explicit_consent_independent_review_and_destination_in_both_languages(self):
        for site, dest, alternative, lang, receipt_label in (
            ("workshop", "notice-board", "offline-board", "en", "Local receipt"),
            ("library", "catalog-board", "closed-board", "nl", "Lokaal ontvangstbewijs"),
        ):
            with self.subTest(site=site):
                key = f"{site}-mark"
                owner, reviewer = self.owner[site], f"{site}-reviewer"
                opts = {"site": site, "lang": lang}
                self.assertIn(dest, self.cli("list", **opts))
                self.assertIn("preview" if lang == "en" else "voorbeeld", self.cli(
                    "consent", key, "--revision", "0", "--destination", dest, actor=owner, code=1, **opts))
                self.cli("consent", key, "--revision", "0", "--destination", dest, actor=reviewer, code=1, **opts)
                self.cli("approve", key, "--revision", "0", "--destination", dest, actor=reviewer, code=1, **opts)
                self.consent(site, dest, lang)
                self.cli("approve", key, "--revision", "1", "--destination", dest, actor=owner, code=1, **opts)
                self.cli("approve", key, "--revision", "1", "--destination", alternative,
                         actor=reviewer, code=1, **opts)
                self.cli("approve", key, "--revision", "1", "--destination", "unlisted", actor=reviewer, code=1, **opts)
                self.cli("approve", key, "--revision", "1", "--destination", dest, actor=reviewer, code=1, **opts)
                self.approve(site, dest, lang)
                self.cli("publish", key, "--revision", "2", actor=reviewer, code=1, **opts)
                text = self.decide("publish", key, "--revision", "2", actor="dispatcher", **opts)
                receipt = f"{site}-media/{dest}/{key}"
                self.assertIn(f"{receipt_label}: {receipt}", text)
                self.cli("publish", key, "--revision", "3", actor="dispatcher", code=1, **opts)
                self.assertEqual([e["command"] for e in self.events(site)],
                                 ["preview", "consent", "preview", "approve", "publish"])
                self.assertEqual(self.events(site)[-1]["data"]["receipt"], receipt)
                self.assertEqual(self.journal(site).stat().st_mode & 0o777, 0o660)
        self.journal("library").write_bytes(self.journal("workshop").read_bytes())
        self.assertIn("niet beschikbaar", self.cli("list", site="library", lang="nl", code=1))

    def test_withdrawal_wins_conflict_with_in_flight_dispatch(self):
        key = "library-mark"
        opts = {"site": "library", "lang": "nl"}
        self.consent("library", "catalog-board", "nl")
        self.approve("library", "catalog-board", "nl")
        with self.terminal("publish", key, "--revision", "2", actor="dispatcher", **opts) as (expect, _, confirm, finish):
            expect("Typ BEVESTIG")
            self.decide("withdraw", key, "--revision", "2", actor=self.owner["library"], **opts)
            confirm()
            status, text = finish()
        self.assertEqual(status, 1, text)
        self.assertIn("revisie of configuratie is gewijzigd", text)
        self.assertNotIn("Lokaal ontvangstbewijs", text)
        self.assertIn("Toestemming ingetrokken", self.cli("list", **opts))
        self.cli("publish", key, "--revision", "3", actor="dispatcher", code=1, **opts)
        self.assertIn(self.bitmap("library").read_text(), self.decide(
            "preview", key, actor="library-reviewer", **opts))
        self.assertNotIn("publish", [e["command"] for e in self.events("library")])

    def test_conflicting_review_decisions_do_not_overwrite_rejection(self):
        key, dest = "workshop-mark", "notice-board"
        self.consent("workshop", dest)
        self.decide("preview", key, actor="workshop-reviewer")
        approve = ("approve", key, "--revision", "1", "--destination", dest)
        with self.terminal(*approve, actor="workshop-reviewer") as (expect, _, confirm, finish):
            expect("Type CONFIRM")
            self.decide("reject", key, "--revision", "1", actor="workshop-reviewer")
            confirm()
            status, text = finish()
        self.assertEqual(status, 1, text)
        self.assertIn("revision or configuration changed", text)
        self.assertIn("Rejected · revision 2", self.cli("list"))
        self.assertNotIn("approve", [e["command"] for e in self.events("workshop")])

    def test_previewed_bytes_are_bound_at_consent_and_dispatch(self):
        key, dest = "workshop-mark", "notice-board"
        bitmap = self.bitmap("workshop")
        initial = bitmap.read_text()
        owner = self.owner["workshop"]
        self.decide("preview", key, actor=owner)
        with self.terminal("consent", key, "--revision", "0", "--destination", dest, actor=owner) as (
                expect, _, confirm, finish):
            expect("Type CONFIRM")
            bitmap.write_text("........\n" * 8)
            confirm()
            status, text = finish()
        self.assertEqual(status, 1, text)
        self.assertIn("bitmap changed", text)
        self.assertEqual([e["command"] for e in self.events("workshop")], ["preview"])
        bitmap.write_text(initial)
        self.consent("workshop", dest)
        self.approve("workshop", dest)
        bitmap.write_text("########\n" * 8)
        self.assertIn("bitmap changed", self.cli("publish", key, "--revision", "2", actor="dispatcher", code=1))
        self.assertEqual(self.events("workshop")[-1]["command"], "approve")

    def test_withdrawal_after_delivery_preserves_historical_receipt(self):
        key, dest = "workshop-mark", "notice-board"
        self.consent("workshop", dest)
        self.approve("workshop", dest)
        self.decide("publish", key, "--revision", "2", actor="dispatcher")
        self.cli("withdraw", key, "--revision", "3", actor="workshop-reviewer", code=1)
        self.decide("withdraw", key, "--revision", "3", actor=self.owner["workshop"])
        self.assertIn("Consent withdrawn · revision 4", self.cli("list"))
        delivered, withdrawn = self.events("workshop")[-2:]
        self.assertEqual(delivered["data"]["receipt"], "workshop-media/notice-board/workshop-mark")
        self.assertEqual(withdrawn["command"], "withdraw")

    def test_failed_or_refused_delivery_is_terminal_and_auditable(self):
        for site, dest, lang, outcome, text in (
            ("workshop", "offline-board", "en", "failed", "provider failed"),
            ("library", "closed-board", "nl", "refused", "heeft de bezorging geweigerd"),
        ):
            with self.subTest(site=site):
                key = f"{site}-mark"
                opts = {"site": site, "lang": lang}
                self.consent(site, dest, lang)
                self.approve(site, dest, lang)
                self.assertIn(text, self.decide("publish", key, "--revision", "2", actor="dispatcher", code=1, **opts))
                self.cli("publish", key, "--revision", "3", actor="dispatcher", code=1, **opts)
                self.assertEqual(self.events(site)[-1]["data"], {"result": outcome, "receipt": None})
                self.cli("audit", code=1, **opts)
                audit = self.cli("audit", actor="auditor", **opts)
                self.assertNotIn("receipt", audit)
                self.assertNotIn("digest", audit)
                self.assertNotIn("credential", audit)
                path = self.config(site).with_name("audit.json")
                path.write_text(json.dumps({"version": 1, "name": "Media", "readers": ["auditor"], "events": "events.json"}))
                path.with_name("events.json").write_text(audit)
                statuses = []
                app = create_app(path)
                payload = b"".join(app({"REMOTE_USER": "auditor", "PATH_INFO": "/api/events", "REQUEST_METHOD": "GET",
                                         "QUERY_STRING": "outcome=failed"}, lambda status, headers: statuses.append(status)))
                self.assertEqual(statuses, ["200 OK"])
                [delivery] = json.loads(payload)
                self.assertEqual((delivery["actor"], delivery["action"], delivery["outcome"]),
                                 ("dispatcher", f"media.publish.{key}", "failed"))

    def test_external_provider_and_out_of_scope_bitmap_fail_closed(self):
        manifest = json.loads(self.config("workshop").read_text())
        manifest["destinations"]["notice-board"]["provider"] = "external"
        self.config("workshop").write_text(json.dumps(manifest))
        self.assertIn("Invalid media configuration", self.cli("list", code=2))
        manifest["destinations"]["notice-board"]["provider"] = "local-test"
        self.config("workshop").write_text(json.dumps(manifest))
        bitmap = self.bitmap("workshop")
        bitmap.unlink()
        bitmap.symlink_to(self.bitmap("library"))
        preview = self.decide("preview", "workshop-mark", actor=self.owner["workshop"], code=1)
        self.assertNotIn(self.bitmap("library").read_text(), preview)
        self.assertFalse(self.events("workshop"))

    def test_language_help_catalog_and_document_links(self):
        formatter = string.Formatter()

        def fields(locale):
            def unique(pairs):
                result = dict(pairs)
                self.assertEqual(len(result), len(pairs))
                return result

            messages = json.loads((ROOT / "locales" / f"media-review.{locale}.json").read_text(),
                                  object_pairs_hook=unique)
            return {key: sorted(field for _, field, _, _ in formatter.parse(value) if field is not None)
                    for key, value in messages.items()}

        self.assertEqual(fields("en"), fields("nl"))
        for lang, help_label, error in (("en", "Usage:", "Invalid command"), ("nl", "Gebruik:", "Ongeldige opdracht")):
            self.assertIn(help_label, self.cli("--help", lang=lang))
            self.assertIn(error, self.cli("unknown-command", lang=lang, code=2))
        for suffix, counterpart in (("", ".nl"), (".nl", "")):
            name = f"media-review{suffix}.md"
            self.assertIn(f"(docs/{name})", (ROOT / f"README{suffix}.md").read_text())
            self.assertIn(f"(media-review{counterpart}.md)", (ROOT / "docs" / name).read_text())


if __name__ == "__main__":
    unittest.main()
