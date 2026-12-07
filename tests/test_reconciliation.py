import json
import os
import pwd
import shutil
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
SOURCE = "local-export"
INVOICE = "example-parts"
IMPORT = ("--import", SOURCE, "--reason", "Compared to ledger")
VOID = ("--void", SOURCE, INVOICE, "--reason", "Wrong supporting document")


class ReconciliationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("workshop", "library"):
            folder = self.root / name
            shutil.copytree(ROOT / "examples" / name, folder)
            self.update(name, "finance.json", readers=[USER])
            self.update(name, "reconciliation.json", readers=[USER], importers=[USER], correctors=[USER],
                        document_readers=[USER], suppliers={"practice-supplier": [USER]})
        self.update("workshop", "finance.json", costs={"source": "workshop-costs.json",
                                                       "budget_events": "cost-budget-events.json",
                                                       "budget_editors": [USER], "max_age_days": 2})

    def read(self, name, file):
        return json.loads((self.root / name / file).read_text(encoding="utf-8"))

    def write(self, name, file, value):
        (self.root / name / file).write_text(json.dumps(value), encoding="utf-8")

    def update(self, name, file, **changes):
        self.write(name, file, {**self.read(name, file), **changes})

    def command(self, name, args, lang, fault=None):
        command = [sys.executable, ROOT / "reconciliation.py"] if fault is None else [sys.executable, "-c", fault]
        return [*command, self.root / name / "reconciliation.json", *args], {**os.environ, "FINANCE_LANG": lang}

    def cli(self, name, *args, lang="en", code=0, fault=None):
        command, env = self.command(name, args, lang, fault)
        result = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout if code == 0 else result.stderr

    def journal(self, name="workshop"):
        return self.root / name / "reconciliation-events.json"

    def test_operator_workflow_in_both_languages_and_audit_projection(self):
        for name, lang, title, currency, document, imported, voided in (
                ("workshop", "en", "Supplier invoice", "2500 EUR", "Synthetic workshop parts invoice\n",
                 "Imported by", "Voided by"),
                ("library", "nl", "Leveranciersfactuur", "1500 kleinste eenheden USD", "Fictieve bibliotheekfactuur\n",
                 "Geïmporteerd door", "Ongeldig verklaard door")):
            with self.subTest(solution=name):
                self.assertIn("--preview", self.cli(name, "--help", lang=lang))
                report = self.cli(name, "--preview", SOURCE, lang=lang)
                self.assertIn(title, report)
                self.assertIn(currency, report)
                self.assertNotIn(document.strip(), report)
                self.assertFalse(self.journal(name).exists())
                self.cli(name, "--inspect", SOURCE, INVOICE, lang=lang, code=1)
                self.cli(name, *IMPORT, lang=lang)
                self.assertEqual(stat.S_IMODE(self.journal(name).stat().st_mode), 0o600)
                self.assertIn(title, self.cli(name, lang=lang))
                self.assertEqual(self.cli(name, "--document", SOURCE, INVOICE, lang=lang), document)
                # Inspection and corrections do not depend on the input or ledger remaining available.
                (self.root / name / "reconciliation-source.json").unlink()
                (self.root / name / f"{name}-finance.json").unlink()
                self.cli(name, *VOID, lang=lang)
                report = self.cli(name, "--inspect", SOURCE, INVOICE, lang=lang)
                for part in (imported, voided, USER, "Compared to ledger", "Wrong supporting document", currency):
                    self.assertIn(part, report)
                self.assertNotIn(document.strip(), report)
                self.assertEqual(self.cli(name, "--document", SOURCE, INVOICE, lang=lang), document)
                self.write(name, "audit.json", {"version": 1, "name": name, "readers": [USER],
                                                "events": self.journal(name).name})
                app = create_app(self.root / name / "audit.json")
                envelope = []
                page = b"".join(app({"PATH_INFO": "/", "QUERY_STRING": f"lang={lang}", "REQUEST_METHOD": "GET",
                                     "REMOTE_USER": USER}, lambda status, _: envelope.append(status))).decode()
                self.assertEqual(envelope, ["200 OK"])
                self.assertIn("finance.reconciliation.imported", page)
                self.assertIn("finance.reconciliation.voided", page)
                self.assertNotIn(document.strip(), page)

    def test_action_grants_supplier_visibility_and_finance_reader_scope(self):
        self.cli("workshop", *IMPORT)
        journal = self.journal().read_bytes()
        self.update("workshop", "reconciliation.json", importers=[], correctors=[], document_readers=[])
        for args in (IMPORT, VOID, ("--document", SOURCE, INVOICE)):
            self.assertIn("Access denied", self.cli("workshop", *args, code=1))
        self.assertIn("Supplier invoice", self.cli("workshop", "--inspect", SOURCE, INVOICE))
        self.update("workshop", "reconciliation.json", importers=[USER], correctors=[USER], document_readers=[USER],
                    suppliers={"practice-supplier": []})
        for args in (("--inspect", SOURCE, INVOICE), ("--document", SOURCE, INVOICE), VOID):
            result = self.cli("workshop", *args, code=1, lang="nl")
            self.assertIn("Geen zichtbare import", result)
            self.assertNotIn(INVOICE, result)
        for args in ((), ("--preview", SOURCE)):
            visible = self.cli("workshop", *args)
            self.assertIn("example-sales", visible)
            self.assertNotIn(INVOICE, visible)
        self.assertIn("Access denied", self.cli("workshop", *IMPORT, code=1))
        self.update("workshop", "finance.json", readers=[])
        self.assertIn("Access denied", self.cli("workshop", code=1))
        self.update("workshop", "reconciliation.json", readers=[], importers=[], correctors=[], document_readers=[],
                    suppliers={"practice-supplier": []})
        self.assertIn("Access denied", self.cli("workshop", "--preview", SOURCE, code=1))
        self.assertEqual(self.journal().read_bytes(), journal)

    def test_malformed_packages_and_unmatched_record_never_partially_import(self):
        name = "workshop"
        path = self.root / name / "reconciliation-source.json"
        original = path.read_bytes()
        for changes in ({"amount_minor": True}, {"time": "2026-07-06T12:00:00+00:00"}, {"document": "\x1b[2J"},
                        {"supplier": ["practice-supplier"]}, {"supplier": "not-configured"}, {"id": "example-sales"},
                        {"entry": "sample-start"}, {"document": "x" * 16385}):
            with self.subTest(changes=list(changes)):
                package = json.loads(original)
                package["records"][1].update(changes)
                self.write(name, path.name, package)
                self.assertIn("source package is missing or invalid", self.cli(name, *IMPORT, code=1))
                self.assertFalse(self.journal().exists())
        for data in (b'{"records":[],"records":[]}', b'{"solution":', b'\xff', b' ' * (2 * 1024 * 1024 + 1),
                     (self.root / "library" / path.name).read_bytes()):
            path.write_bytes(data)
            self.assertIn("source package is missing or invalid", self.cli(name, *IMPORT, code=1))
            self.assertFalse(self.journal().exists())
        path.unlink()
        self.cli(name, *IMPORT, code=1)
        path.symlink_to(self.root / "library" / path.name)
        self.cli(name, *IMPORT, code=2)
        path.unlink()
        path.write_bytes(original)
        package = json.loads(original)
        for field, altered in (("amount_minor", 2501), ("category", "rent"), ("time", "2026-07-06T12:00:01Z"),
                               ("entry", "unknown-entry")):
            with self.subTest(mismatch=field):
                package["records"][1][field] = altered
                self.write(name, path.name, package)
                preview = self.cli(name, "--preview", SOURCE)
                self.assertIn("Matches the ledger", preview)
                self.assertIn("No exact ledger match", preview)
                self.cli(name, *IMPORT, code=1)
                self.assertFalse(self.journal().exists())
                package["records"][1][field] = json.loads(original)["records"][1][field]
        path.write_bytes(original)
        ledger = self.root / name / "workshop-finance.json"
        ledger_data = ledger.read_bytes()
        ledger.write_text("{}", encoding="utf-8")
        self.assertIn("ledger is missing or invalid", self.cli(name, *IMPORT, code=1))
        self.assertFalse(self.journal().exists())
        ledger.write_bytes(ledger_data)
        self.cli(name, *IMPORT)

    def test_duplicate_identity_conflicts_and_replacement_after_void(self):
        name = "workshop"
        self.cli(name, *IMPORT)
        journal = self.journal().read_bytes()
        self.assertIn("Already imported", self.cli(name, *IMPORT))
        self.assertEqual(self.journal().read_bytes(), journal)
        package = self.read(name, "reconciliation-source.json")
        invoice = package["records"][1]
        self.write(name, "reconciliation-source.json", {**package, "records": [{**invoice, "document": "Changed"}]})
        self.assertIn("Conflicts", self.cli(name, *IMPORT, code=1))
        self.update(name, "reconciliation.json", sources={SOURCE: "reconciliation-source.json", "second": "second.json"})
        self.write(name, "second.json", {**package, "source": "second", "records": [{**invoice, "id": "new-id"}]})
        second = ("--import", "second", "--reason", "Replacement document")
        self.assertIn("Conflicts", self.cli(name, *second, code=1))
        self.assertEqual(self.journal().read_bytes(), journal)
        self.cli(name, *VOID)
        voided = self.journal().read_bytes()
        self.assertIn("Already voided", self.cli(name, *VOID))
        self.assertIn("Conflicts", self.cli(name, *VOID[:-1], "Changed reason", code=1))
        self.write(name, "second.json", {**package, "source": "second", "records": [invoice]})
        self.assertIn("Conflicts", self.cli(name, *second, code=1))
        self.assertEqual(self.journal().read_bytes(), voided)
        self.write(name, "second.json", {**package, "source": "second", "records": [{**invoice, "id": "new-id"}]})
        self.cli(name, *second)
        self.assertIn("Voided by", self.cli(name, "--inspect", SOURCE, INVOICE))
        self.assertIn("Replacement document", self.cli(name, "--inspect", "second", "new-id"))

    def test_existing_rows_can_accompany_new_matches_without_being_recorded_again(self):
        name = "workshop"
        package = self.read(name, "reconciliation-source.json")
        self.write(name, "reconciliation-source.json", {**package, "records": package["records"][:1]})
        ledger = (self.root / name / "workshop-finance.json").read_bytes()
        self.cli(name, *IMPORT)
        self.write(name, "reconciliation-source.json", package)
        self.cli(name, "--import", SOURCE, "--reason", "Second reason")
        sales = self.cli(name, "--inspect", SOURCE, "example-sales")
        self.assertIn("Compared to ledger", sales)
        self.assertNotIn("Second reason", sales)
        self.assertIn("Second reason", self.cli(name, "--inspect", SOURCE, INVOICE))
        self.assertEqual((self.root / name / "workshop-finance.json").read_bytes(), ledger)

    def test_corrupt_or_other_solution_journal_fails_closed(self):
        self.cli("workshop", *IMPORT)
        self.journal("library").write_bytes(self.journal().read_bytes())
        self.assertIn("logboek", self.cli("library", "--document", SOURCE, INVOICE, lang="nl", code=1))
        self.journal().write_text("{", encoding="utf-8")
        self.assertIn("journal could not", self.cli("workshop", *VOID, code=1))
        self.assertEqual(self.journal().read_text(encoding="utf-8"), "{")

    def test_write_failures_and_lost_acknowledgment_are_safe_to_retry(self):
        before_replace = """
from unittest.mock import patch
import reconciliation
with patch('pathlib.Path.replace', side_effect=OSError('synthetic write failure')):
    raise SystemExit(reconciliation.main())
"""
        after_replace = """
import os, stat
from unittest.mock import patch
import reconciliation
sync = os.fsync
def fsync(fd):
    if stat.S_ISDIR(os.fstat(fd).st_mode):
        raise OSError('synthetic lost acknowledgment')
    sync(fd)
with patch('os.fsync', fsync):
    raise SystemExit(reconciliation.main())
"""
        self.cli("workshop", *IMPORT, code=1, fault=before_replace)
        self.assertFalse(self.journal().exists())
        self.assertIn("No visible records", self.cli("workshop"))
        self.cli("workshop", *IMPORT, code=1, fault=after_replace)
        recorded = self.journal().read_bytes()
        self.assertIn("Already imported", self.cli("workshop", *IMPORT))
        self.assertEqual(self.journal().read_bytes(), recorded)
        self.cli("workshop", *VOID, code=1, fault=before_replace)
        self.assertEqual(self.journal().read_bytes(), recorded)
        self.cli("workshop", *VOID, code=1, fault=after_replace)
        corrected = self.journal().read_bytes()
        self.assertIn("Already voided", self.cli("workshop", *VOID))
        self.assertEqual(self.journal().read_bytes(), corrected)
        self.assertEqual(len(json.loads(corrected)), 2)

    def test_concurrent_retries_record_only_one_decision(self):
        command, env = self.command("workshop", IMPORT, "en")
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: subprocess.run(command, cwd=ROOT, env=env, text=True,
                                                             capture_output=True, timeout=5), range(4)))
        self.assertEqual([result.returncode for result in results], [0] * 4)
        self.assertEqual(sum(result.stdout.startswith("Import recorded") for result in results), 1)
        self.assertEqual(len(json.loads(self.journal().read_bytes())), 1)

    def test_invalid_cli_usage_is_localized_and_does_not_create_journal(self):
        for args in (("--void", SOURCE, INVOICE), ("--import", SOURCE, "--reason", "bad\nreason"),
                     ("--reason", "unexpected"), ("--inspect", "../outside", INVOICE)):
            self.assertIn("Ongeldige argumenten", self.cli("workshop", *args, lang="nl", code=2))
        self.assertFalse(self.journal().exists())


if __name__ == "__main__":
    unittest.main()
