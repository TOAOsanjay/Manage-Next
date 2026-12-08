"""Family acceptance path: risk decisions become audit events under least privilege and redaction.

Two independent solutions with synthetic identities witness the cross-block claims of the
security-policy, risk and audit family: grants and their denial twins, cross-solution refusal,
the four-field audit projection over a risk journal, verifier-only acceptance secrets, and
credential-free evidence links, in English and Dutch.
"""

import hashlib
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from test_auditlog import CATALOGS, Links, running
from test_risks import ACCOUNT, pty_exchange


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
READERS = {"workshop": "workshop-reader", "library": "catalog-reader"}
SNAPSHOTS = {"workshop": "events.json", "library": "register.json"}


class SecurityFamilyAcceptance(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for name in ("workshop", "library"):
            folder = self.root / name
            folder.mkdir()
            for source in (EXAMPLES / name).glob("risk*.json"):
                shutil.copyfile(source, folder / source.name)
            shutil.copyfile(EXAMPLES / name / "solution.json", folder / "solution.json")
            shutil.copyfile(EXAMPLES / name / SNAPSHOTS[name], folder / SNAPSHOTS[name])
            (folder / "journal-audit.json").write_text(json.dumps({
                "version": 1, "name": name.capitalize(), "events": "risk-events.json",
                "readers": [READERS[name]],
            }), encoding="utf-8")
        self.secret = secrets.token_hex(16)
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(self.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        self.credential = {"salt": salt.hex(), "verifier": verifier.hex()}
        self.configure("workshop", readers=[ACCOUNT], editors=[ACCOUNT], acceptors={ACCOUNT: self.credential})
        self.today = datetime.now(timezone.utc).date()
        self.until = str(self.today + timedelta(days=3))
        self.review = str(self.today + timedelta(days=2))
        self.accept = ("accept", "delivery", "--until", self.until, "--decision", "synthetic-decision-1",
                       "--reason", "Synthetic exercise only")

    def configure(self, solution, **updates):
        config = self.root / solution / "risks.json"
        data = json.loads(config.read_text(encoding="utf-8"))
        config.write_text(json.dumps({**data, **updates}), encoding="utf-8")

    def cli(self, solution, *options, lang="en", code=0):
        command = [sys.executable, str(ROOT / "risks.py"), str(self.root / solution / "risks.json"), *options]
        result = subprocess.run(command, env={**os.environ, "RISKS_LANG": lang}, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, start_new_session=True, timeout=4)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def terminal(self, solution, options, exchanges, *, code, lang="en"):
        command = [sys.executable, str(ROOT / "risks.py"), str(self.root / solution / "risks.json"), *options]
        status, text = pty_exchange(command, {**os.environ, "RISKS_LANG": lang}, exchanges)
        self.assertEqual(status, code, text)
        self.assertNotIn(self.secret, text)
        return text

    def journal(self, solution="workshop"):
        return self.root / solution / "risk-events.json"

    def journal_config(self, solution):
        return self.root / solution / "journal-audit.json"

    def test_risk_decisions_become_audit_events_under_grants_and_redaction(self):
        self.cli("workshop", "add", "packing", "--title", "Packing exercise", "--description", "Fictional delay",
                 "--level", "medium", "--review-on", self.review)
        self.cli("workshop", "reassess", "delivery", "--level", "high", "--review-on", self.review,
                 "--reason", "Fictieve trend beoordeeld", lang="nl")
        self.terminal("workshop", self.accept, [("Type ACCEPT", "ACCEPT"), ("Acceptance passphrase:", self.secret)],
                      code=0)
        journal = self.journal().read_text(encoding="utf-8")
        self.assertIn("synthetic-decision-1", journal)
        self.assertNotIn(self.secret, journal)

        with running(self.journal_config("workshop"), READERS["workshop"]) as get:
            status, home = get("/")
            self.assertEqual(status, 200)
            self.assertIn('<html lang="en">', home)
            for action in ("risks.registered", "risks.reassessed", "risks.acceptance.recorded"):
                self.assertIn(action, home)
            self.assertIn(ACCOUNT, home)
            self.assertIn("Exact snapshot count: 4 (failed: 0; succeeded: 4).", home)
            self.assertNotIn("synthetic-decision-1", home)
            self.assertNotIn(self.secret, home)

            status, api = get("/api/events")
            self.assertEqual(status, 200)
            rows = json.loads(api)
            self.assertEqual(len(rows), 4)
            for row in rows:
                self.assertEqual(set(row), {"time", "actor", "action", "outcome"})
            self.assertNotIn("synthetic-decision-1", api)
            self.assertNotIn(self.secret, api)
            self.assertNotIn('"scope"', api)
            self.assertNotIn('"risk"', api)
            self.assertNotIn('"data"', api)

            group = Links(home).targets["risks.acceptance.recorded"]
            status, grouped = get(group)
            self.assertEqual(status, 200)
            self.assertIn("risks.acceptance.recorded · All events", grouped)
            self.assertIn("Exact snapshot count: 1 (failed: 0; succeeded: 1).", grouped)
            self.assertNotIn("risks.reassessed", grouped)
            status, dutch = get(Links(grouped).targets["Nederlands"])
            self.assertEqual(status, 200)
            self.assertIn('<html lang="nl">', dutch)
            self.assertIn("risks.acceptance.recorded — Alle gebeurtenissen", dutch)
            self.assertIn("Exact aantal in de momentopname: 1 (mislukt: 0; geslaagd: 1).", dutch)
            self.assertIn(ACCOUNT, dutch)
            status, failed = get("/?outcome=failed")
            self.assertEqual(status, 200)
            self.assertIn("No failed attempts found.", failed)
            self.assertEqual(get("/api/events?outcome=failed"), (200, "[]"))
            self.assertEqual(get("/", method="POST")[0], 405)

        with running(self.journal_config("workshop"), "unlisted-synthetic-reader") as denied:
            self.assertEqual(denied("/"), (403, CATALOGS["en"]["forbidden"]))
            self.assertEqual(denied("/api/events")[0], 403)
            self.assertEqual(denied("/?lang=nl"), (403, CATALOGS["nl"]["forbidden"]))
            self.assertEqual(denied("/", authenticated=False)[0], 401)
        empty = self.root / "workshop" / "empty-audit.json"
        empty.write_text(json.dumps({"version": 1, "name": "Workshop", "events": "risk-events.json",
                                     "readers": []}), encoding="utf-8")
        with running(empty, READERS["workshop"]) as nobody:
            self.assertEqual(nobody("/")[0], 403)
        for solution, outsider in (("workshop", READERS["library"]), ("library", READERS["workshop"])):
            with self.subTest(solution=solution), running(self.journal_config(solution), outsider) as foreign:
                self.assertEqual(foreign("/"), (403, CATALOGS["en"]["forbidden"]))
                self.assertEqual(foreign("/api/events")[0], 403)

    def test_acceptance_secrets_stay_verifiers_in_both_languages(self):
        original = self.journal().read_bytes()
        wrong = self.terminal("workshop", self.accept,
                              [("Type ACCEPT", "ACCEPT"), ("Acceptance passphrase:", "wrong")], code=1)
        self.assertIn("Acceptance authentication failed", wrong)
        self.assertEqual(self.journal().read_bytes(), original)
        self.terminal("workshop", self.accept, [("Type ACCEPT", "ACCEPT"), ("Acceptance passphrase:", self.secret)],
                      code=0)
        config = (self.root / "workshop" / "risks.json").read_text(encoding="utf-8")
        self.assertIn(self.credential["verifier"], config)
        self.assertNotIn(self.secret, config)
        detail = self.cli("workshop", "show", "delivery").stdout
        self.assertIn("owner decision reference: synthetic-decision-1", detail)
        self.assertNotIn(self.secret, detail)

        self.configure("library", readers=[ACCOUNT], editors=[ACCOUNT], acceptors={ACCOUNT: self.credential})
        accepted = self.terminal("library", self.accept,
                                 [("Typ ACCEPTEREN", "ACCEPTEREN"), ("Acceptatiewachtzin:", self.secret)],
                                 code=0, lang="nl")
        self.assertIn("Tijdelijke risicoacceptatie vastgelegd: delivery", accepted)
        for solution in ("workshop", "library"):
            self.assertNotIn(self.secret, self.journal(solution).read_text(encoding="utf-8"))
            with running(self.journal_config(solution), READERS[solution]) as get:
                status, body = get("/api/events")
                self.assertEqual(status, 200)
                self.assertNotIn(self.secret, body)
                self.assertNotIn("synthetic-decision-1", body)
                status, page = get("/?lang=nl")
                self.assertEqual(status, 200)
                self.assertNotIn(self.secret, page)

    def test_read_only_grant_foreign_scope_and_credential_links_are_refused(self):
        denied = self.cli("library", "show", "delivery", code=1)
        self.assertIn("Access denied for this solution and action.", denied.stderr)
        self.assertEqual(denied.stdout, "")
        denied = self.cli("library", "show", "delivery", code=1, lang="nl")
        self.assertIn("Geen toegang voor deze oplossing en handeling.", denied.stderr)
        self.configure("library", readers=[ACCOUNT])
        self.assertIn("Risk register — Library", self.cli("library", "show", "delivery").stdout)
        original = self.journal("library").read_bytes()
        for options in (("update", "delivery", "--title", "Not allowed"), self.accept):
            refused = self.cli("library", *options, code=1)
            self.assertIn("Access denied for this solution and action.", refused.stderr)
            self.assertEqual(self.journal("library").read_bytes(), original)
        shutil.copyfile(self.journal(), self.journal("library"))
        foreign = self.cli("library", "show", "delivery", code=1)
        self.assertIn("risk journal is unavailable", foreign.stderr)
        foreign = self.cli("library", "show", "delivery", code=1, lang="nl")
        self.assertIn("risicologboek van de oplossing is niet beschikbaar", foreign.stderr)

        source = self.root / "workshop" / "risk-evidence.json"
        data = json.loads(source.read_text(encoding="utf-8"))
        data["records"]["delivery-trial"]["url"] = (
            "https://synthetic-user:synthetic-pass@workshop.example.invalid/observations/delivery-trial")
        source.write_text(json.dumps(data), encoding="utf-8")
        read = self.cli("workshop", "show", "delivery")
        self.assertIn("observations:delivery-trial: evidence source unavailable", read.stdout)
        self.assertNotIn("synthetic-pass", read.stdout + read.stderr)
        data["records"]["delivery-trial"]["url"] = "https://workshop.example.invalid/observations/delivery-trial"
        source.write_text(json.dumps(data), encoding="utf-8")
        self.assertIn("https://workshop.example.invalid/observations/delivery-trial",
                      self.cli("workshop", "show", "delivery").stdout)

    def test_failed_attempt_filter_stays_inside_each_solution(self):
        expected = {"workshop": ("Close work order", "Open work order", "Update title"),
                    "library": ("Update title", "Add edition", "Close work order")}
        for name, (failed, success, foreign) in expected.items():
            with self.subTest(solution=name), running(self.root / name / "solution.json", READERS[name]) as get:
                status, page = get("/?outcome=failed")
                self.assertEqual(status, 200)
                self.assertIn(failed, page)
                self.assertNotIn(success, page)
                self.assertNotIn(foreign, page)
                status, api = get("/api/events?outcome=failed")
                self.assertEqual(status, 200)
                self.assertEqual([(row["action"], row["outcome"]) for row in json.loads(api)], [(failed, "failed")])
                status, dutch = get("/?lang=nl&outcome=failed")
                self.assertEqual(status, 200)
                self.assertIn('<html lang="nl">', dutch)
                self.assertIn(CATALOGS["nl"]["failed_attempts"], dutch)
                self.assertIn(failed, dutch)
                self.assertNotIn(foreign, dutch)


if __name__ == "__main__":
    unittest.main()
