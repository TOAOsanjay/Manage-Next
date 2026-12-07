import errno
import json
import os
import pwd
import stat
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from auditlog import create_app


ROOT = Path(__file__).resolve().parents[1]
USER = pwd.getpwuid(os.getuid()).pw_name
ANCHOR = "2020-01-01"
NEXT = "2020-01-02"
THIRD = "2020-01-03"
ORIGINAL_TIME = f"{ANCHOR}T09:00:00Z"
REASON = ("--reason", "Synthetic test")
OPEN = ("--open", "-500", *REASON)
MANUAL = ("--manual", "sale-1", ORIGINAL_TIME, "sales", "2000", *REASON)
SYNC = ("--sync", "local-export", *REASON)
REVERSE = ("--reverse", "sale-1", "undo-1", f"{NEXT}T00:00:00Z", "--confirm", "sale-1", *REASON)
CLOSE = ("--close", ANCHOR, "--confirm", ANCHOR, *REASON)


class LedgerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name, jurisdiction, currency, amount in (("workshop", "TEST-NL", "EUR", 300),
                                                     ("library", "TEST-US", "USD", 700)):
            (self.root / name).mkdir()
            preparation = {"anchor": ANCHOR, "period_days": 1,
                           "categories": {"sales": "income", "parts": "expense"},
                           "policy": {"mode": "synthetic-test-only", "id": "test-local", "jurisdiction": jurisdiction,
                                      "currency": currency, "basis_categories": ["sales", "parts"]}}
            self.write(name, "finance.json", {"version": 1, "name": name, "readers": [USER],
                       "ledger": "journal.json", **preparation, "policy_approval": "approval.json",
                       "exporters": [USER], "reviewers": [], "review_events": "review.json"})
            self.write(name, "approval.json", {"solution": name, **preparation})
            self.write(name, "ledger.json", {"version": 1, "name": name, "readers": [USER], "finance": "finance.json",
                       "posters": [USER], "synchronizers": [USER], "reversers": [USER], "closers": [USER],
                       "reconciliation": "reconciliation.json"})
            self.write(name, "reconciliation.json", {"version": 1, "name": name, "readers": [USER],
                       "finance": "finance.json", "sources": {"local-export": "package.json"},
                       "suppliers": {"sample-supplier": [USER]}, "journal": "reconciliation-events.json",
                       "importers": [USER], "correctors": [], "document_readers": []})
            self.write(name, "package.json", {"solution": name, "currency": currency, "jurisdiction": jurisdiction,
                       "mode": "synthetic-test-only", "source": "local-export", "records": [
                           {"id": "parts-1", "entry": "expense-1", "time": ORIGINAL_TIME, "category": "parts",
                            "amount_minor": amount, "supplier": "sample-supplier", "document": "Synthetic evidence"}]})

    def write(self, name, filename, data):
        (self.root / name / filename).write_text(json.dumps(data), encoding="utf-8")

    def read(self, name, filename):
        return json.loads((self.root / name / filename).read_bytes())

    def update(self, name, filename, **changes):
        self.write(name, filename, {**self.read(name, filename), **changes})

    def journal(self, name="workshop"):
        return self.root / name / "journal.json"

    def cli(self, *args, name="workshop", lang="en", code=0, module="ledger", fault=None):
        command = [sys.executable, ROOT / f"{module}.py"] if fault is None else [sys.executable, "-c", fault]
        env = {**os.environ, "FINANCE_LANG": lang}
        result = subprocess.run([*command, self.root / name / f"{module}.json", *args], cwd=ROOT, env=env,
                                text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout if code == 0 else result.stderr

    def test_operator_lifecycle_in_independent_english_and_dutch_solutions(self):
        for name, lang, currency, begin, link, closed, expense in (
                ("workshop", "en", "EUR", "Opening balance from", "Reverses:", "Period closed", 300),
                ("library", "nl", "USD", "Beginsaldo vanaf", "Boekt deze boeking tegen:", "Periode afgesloten", 700)):
            with self.subTest(solution=name):
                def run(*args, **kwargs):
                    return self.cli(*args, name=name, lang=lang, **kwargs)

                self.assertIn("--confirm", run("--help"))
                for operation in (OPEN, MANUAL, SYNC):
                    run(*operation)
                self.assertEqual(stat.S_IMODE(self.journal(name).stat().st_mode), 0o600)
                originals = json.loads(run("--audit"))
                run("--export", "--as-of", NEXT, module="finance", code=1)
                run(*CLOSE)
                run(*REVERSE)
                run("--close", NEXT, "--confirm", NEXT, *REASON)
                output = run()
                for part in (currency, begin, "-500", "sale-1", "undo-1", link, "-2000", closed, "parts-1"):
                    self.assertIn(part, output)
                self.assertNotIn("Synthetic evidence", output)
                events = json.loads(run("--audit"))
                self.assertEqual(events[:3], originals)
                self.assertEqual([event["action"].split(".")[-1] for event in events],
                                 ["open", "manual", "sync", "close", "reverse", "close"])
                self.assertTrue(all(event["scope"]["solution"] == name and event["actor"] == USER and
                                    event["outcome"] == "success" for event in events))
                self.assertEqual(events[4]["original"], "sale-1")
                early = json.loads(run("--export", "--as-of", NEXT, module="finance"))["financial_report"]
                self.assertEqual(early, {"income_minor": 2000, "expense_minor": expense, "net_minor": 2000 - expense})
                late = json.loads(run("--export", "--as-of", THIRD, module="finance"))["financial_report"]
                self.assertEqual(late, {"income_minor": -2000, "expense_minor": 0, "net_minor": -2000})
                run("--import", "local-export", *REASON, module="reconciliation")
                for operation in (OPEN, MANUAL, SYNC, CLOSE, REVERSE):
                    run(*operation)
                self.assertEqual(json.loads(run("--audit")), events)
                self.write(name, "audit.json", {"version": 1, "name": name, "events": "journal.json", "readers": [USER]})
                app = create_app(self.root / name / "audit.json")
                status = []
                page = b"".join(app({"PATH_INFO": "/", "QUERY_STRING": f"lang={lang}", "REQUEST_METHOD": "GET",
                                     "REMOTE_USER": USER}, lambda code, _: status.append(code)))
                self.assertEqual(status, ["200 OK"])
                self.assertIn(b"finance.ledger.reverse", page)
                self.assertIn(b"finance.ledger.close", page)

    def test_invalid_transitions_leave_existing_bytes_intact(self):
        self.cli(*MANUAL, code=1)
        self.assertFalse(self.journal().exists())
        self.cli(*OPEN)
        self.cli(*MANUAL)
        original = self.journal().read_bytes()
        for args, code in (
                (("--open", "123", *REASON), 1),
                (("--reverse", "sale-1", "undo-1", ORIGINAL_TIME, *REASON), 2),
                (("--reverse", "other", "undo-1", ORIGINAL_TIME, "--confirm", "sale-1", *REASON), 2),
                (("--reverse", "other", "undo-1", ORIGINAL_TIME, "--confirm", "other", *REASON), 1),
                (("--reverse", "sale-1", "undo-1", f"{ANCHOR}T08:59:59Z", "--confirm", "sale-1", *REASON), 1),
                (("--close", ANCHOR, "--confirm", NEXT, *REASON), 2),
                (("--close", NEXT, "--confirm", NEXT, *REASON), 1),
                (("--manual", "sale-1", ORIGINAL_TIME, "sales", "2001", *REASON), 1),
                (("--manual", "a", ORIGINAL_TIME, "unknown", "10", *REASON), 1),
                (("--manual", "a", ORIGINAL_TIME, "sales", "-1", *REASON), 1),
                (("--manual", "a", f"{ANCHOR}T12:00:00+00:00", "sales", "10", *REASON), 1)):
            with self.subTest(args=args):
                self.cli(*args, code=code)
                self.assertEqual(self.journal().read_bytes(), original)
        self.cli(*CLOSE)
        closed = self.journal().read_bytes()
        self.cli("--manual", "late", ORIGINAL_TIME, "sales", "40", *REASON, code=1)
        self.cli("--reverse", "sale-1", "undo-1", ORIGINAL_TIME, "--confirm", "sale-1", *REASON, code=1)
        self.assertEqual(self.journal().read_bytes(), closed)
        self.cli(*REVERSE)
        reversed_bytes = self.journal().read_bytes()
        self.cli("--reverse", "sale-1", "undo-2", f"{NEXT}T00:00:00Z", "--confirm", "sale-1", *REASON, code=1)
        self.cli("--reverse", "undo-1", "undo-2", f"{NEXT}T00:00:00Z", "--confirm", "undo-1", *REASON, code=1)
        self.assertEqual(self.journal().read_bytes(), reversed_bytes)
        self.update("library", "finance.json", anchor="9999-12-30")
        self.cli(*OPEN, name="library")
        self.assertIn("nog niet voorbij", self.cli("--close", "9999-12-30", "--confirm", "9999-12-30",
                                                   *REASON, name="library", lang="nl", code=1))

    def test_every_mutation_requires_scope_and_sync_respects_supplier_access(self):
        self.cli(*OPEN)
        for grant, operation in (("posters", MANUAL), ("synchronizers", SYNC), ("reversers", REVERSE), ("closers", CLOSE)):
            with self.subTest(grant=grant):
                self.update("workshop", "ledger.json", **{grant: []})
                self.assertIn("Geen toegang", self.cli(*operation, lang="nl", code=1))
                self.update("workshop", "ledger.json", **{grant: [USER]})
        self.update("workshop", "reconciliation.json", suppliers={"sample-supplier": []})
        self.assertIn("Access denied", self.cli(*SYNC, code=1))
        self.update("workshop", "finance.json", readers=[])
        self.assertIn("Access denied", self.cli("--audit", code=1))
        self.assertEqual(len(self.read("workshop", "journal.json")), 1)
        self.assertFalse(self.journal("library").exists())
        self.journal("library").write_bytes(self.journal().read_bytes())
        self.assertIn("could not be read", self.cli(name="library", code=1))

    def test_sync_conflict_never_partially_posts_and_cumulative_retry_adds_only_new_rows(self):
        self.cli(*OPEN)
        self.cli(*SYNC)
        original = self.journal().read_bytes()
        package = self.read("workshop", "package.json")
        first = package["records"][0]
        second = {**first, "id": "parts-2", "entry": "expense-2", "amount_minor": 900}
        self.update("workshop", "package.json", records=[second, {**first, "document": "Changed evidence"}])
        self.assertIn("conflicts", self.cli(*SYNC, code=1))
        self.assertEqual(self.journal().read_bytes(), original)
        self.update("workshop", "package.json", records=[first, second])
        self.cli(*SYNC)
        events = json.loads(self.cli("--audit"))
        self.assertEqual(events[:2], json.loads(original))
        self.assertEqual([row["id"] for row in events[-1]["records"]], ["expense-2"])
        self.update("workshop", "package.json", solution="library")
        self.assertIn("unavailable or invalid", self.cli(*SYNC, code=1))
        self.assertEqual(json.loads(self.cli("--audit")), events)
        self.update("workshop", "package.json", solution="workshop", records=[first, {**second, "id": "parts-3"}])
        self.assertIn("conflicts", self.cli(*SYNC, code=1))
        self.assertEqual(json.loads(self.cli("--audit")), events)

    def test_failed_replace_and_lost_acknowledgment_recover_without_audit_gaps(self):
        self.cli(*OPEN)
        original = self.journal().read_bytes()
        before_replace = f"""
from unittest.mock import patch
import ledger
with patch('pathlib.Path.replace', side_effect=OSError({errno.EIO}, 'injected replacement failure')):
    raise SystemExit(ledger.main())
"""
        self.assertIn("not confirmed", self.cli(*MANUAL, fault=before_replace, code=1))
        self.assertEqual(self.journal().read_bytes(), original)
        self.assertFalse(list(self.journal().parent.glob("tmp*")))
        self.cli(*MANUAL)
        self.cli(*REVERSE)
        after_replace = f"""
import os, stat
from unittest.mock import patch
import ledger
fsync = os.fsync
def fail_directory(fd):
    if stat.S_ISDIR(os.fstat(fd).st_mode):
        raise OSError({errno.EIO}, 'injected directory flush failure')
    return fsync(fd)
with patch('ledger.os.fsync', side_effect=fail_directory):
    raise SystemExit(ledger.main())
"""
        self.assertIn("niet bevestigd", self.cli(*CLOSE, fault=after_replace, code=1, lang="nl"))
        recorded = self.journal().read_bytes()
        self.assertEqual(json.loads(recorded)[-1]["action"], "finance.ledger.close")
        self.assertIn("Already recorded", self.cli(*CLOSE))
        self.assertEqual(self.journal().read_bytes(), recorded)
        self.cli("--manual", "late", ORIGINAL_TIME, "sales", "40", *REASON, code=1)
        self.cli("--export", "--as-of", NEXT, module="finance")

    def test_concurrent_retries_record_one_close_and_invalid_history_cannot_be_extended(self):
        self.cli(*OPEN)
        with ThreadPoolExecutor(max_workers=4) as pool:
            outputs = list(pool.map(lambda _: self.cli(*CLOSE), range(4)))
        self.assertEqual(sum("Recorded in the journal" in output for output in outputs), 1)
        events = self.read("workshop", "journal.json")
        self.assertEqual([event["action"] for event in events], ["finance.ledger.open", "finance.ledger.close"])
        self.update("workshop", "finance.json", period_days=2)
        self.update("workshop", "approval.json", period_days=2)
        refused = self.cli("--export", "--as-of", THIRD, module="finance", code=1)
        self.assertIn("could not be read or validated for this solution", refused)
        self.update("workshop", "finance.json", period_days=1)
        self.update("workshop", "approval.json", period_days=1)
        self.write("workshop", "journal.json", [*events, events[-1]])
        broken = self.journal().read_bytes()
        self.cli("--audit", code=1)
        self.cli("--close", NEXT, "--confirm", NEXT, *REASON, code=1)
        self.assertEqual(self.journal().read_bytes(), broken)


if __name__ == "__main__":
    unittest.main()
