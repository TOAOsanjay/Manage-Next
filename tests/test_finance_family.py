"""Family acceptance path: a cost traces to its configured supplier under scoped visibility.

Two independent solutions with synthetic money witness the cross-block claims of the finance,
costs and suppliers family: the supplier register's measured cost link, the reconciliation
journal's supplier-scoped invoice and the period cost observation with its audited budget share
one trace; grants and their denial twins, cross-solution refusal, missing/invalid supplier links
and duplicate cost entries fail closed, in English and Dutch.
"""

import hashlib
import json
import os
import pwd
import secrets
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_risks import pty_exchange


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
OTHER = ACCOUNT + "-not-the-local-user"
SOURCE = "local-export"
INVOICE = "example-parts"
IMPORT = ("--import", SOURCE, "--reason", "Compared to the ledger")
LANGUAGE_VARS = {"suppliers.py": "SUPPLIERS_LANG", "costs.py": "COSTS_LANG",
                 "finance.py": "FINANCE_LANG", "reconciliation.py": "FINANCE_LANG",
                 "ledger.py": "FINANCE_LANG"}


class FinanceFamilyAcceptance(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for name in ("workshop", "library"):
            shutil.copytree(EXAMPLES / name, self.root / name)
            self.update(name, "finance.json", readers=[ACCOUNT], exporters=[ACCOUNT], reviewers=[ACCOUNT])
            self.update(name, "reconciliation.json", readers=[ACCOUNT], importers=[ACCOUNT], correctors=[ACCOUNT],
                        document_readers=[ACCOUNT], suppliers={"practice-supplier": [ACCOUNT]})
        self.secret = secrets.token_hex(16)
        salt = secrets.token_bytes(16)
        verifier = hashlib.scrypt(self.secret.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024**2)
        credential = {ACCOUNT: {"salt": salt.hex(), "verifier": verifier.hex()}}
        for name in ("workshop", "library"):
            self.update(name, "suppliers.json", readers=[ACCOUNT], reviewers=credential)
            self.update_costs(name, budget_editors=[ACCOUNT])

    def path(self, solution, file):
        return self.root / solution / file

    def read(self, solution, file):
        return json.loads(self.path(solution, file).read_text(encoding="utf-8"))

    def write(self, solution, file, value):
        self.path(solution, file).write_text(json.dumps(value), encoding="utf-8")

    def write_text(self, solution, file, text):
        self.path(solution, file).write_text(text, encoding="utf-8")

    def update(self, solution, file, **changes):
        self.write(solution, file, {**self.read(solution, file), **changes})

    def update_costs(self, solution, **changes):
        config = self.read(solution, "finance.json")
        self.update(solution, "finance.json", costs={**config["costs"], **changes})

    def cli(self, solution, script, *args, lang="en", code=0):
        command = [sys.executable, str(ROOT / script), str(self.path(solution, script.replace(".py", ".json"))
                                                           if script != "costs.py" else
                                                           self.path(solution, "finance.json")), *args]
        result = subprocess.run(command, cwd=ROOT, env={**os.environ, LANGUAGE_VARS[script]: lang},
                                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn(self.secret, result.stdout + result.stderr)
        return result

    def review(self, solution, args, exchanges, *, lang="en", code=0):
        script = str(ROOT / "suppliers.py")
        config = str(self.path(solution, "suppliers.json"))
        status, text = pty_exchange([sys.executable, script, config, *args],
                                    {**os.environ, "SUPPLIERS_LANG": lang}, exchanges)
        self.assertEqual(status, code, text)
        self.assertNotIn(self.secret, text)
        return text

    def journal(self, solution, file):
        return json.loads(self.path(solution, file).read_text(encoding="utf-8"))

    def test_cost_traces_to_its_configured_supplier_end_to_end(self):
        # Lens 1: the supplier register links the supplier to its measured cost.
        register = self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07").stdout
        self.assertIn("Supplier register — Workshop", register)
        self.assertIn("Example Workshop Parts (practice-supplier)", register)
        self.assertIn("Linked measured cost quarterly-parts: 0 EUR minor units "
                      "(2026-04-01 to 2026-07-01, end excluded)", register)
        self.assertIn("Contract expired: 2026-07-06", register)
        self.assertIn("Linked cost quarterly-bench: not measured", register)

        # Lens 2: the reconciliation package carries the supplier's invoice under a supplier grant.
        preview = self.cli("workshop", "reconciliation.py", "--preview", SOURCE).stdout
        self.assertIn("Supplier invoice (practice-supplier) local-export/example-parts: ledger entry "
                      "sample-material, 2026-07-06T12:00:00Z, materials, 2500 EUR minor units", preview)
        self.assertIn("Matches the ledger; not yet imported.", preview)
        self.assertNotIn("Synthetic workshop parts invoice", preview)
        self.cli("workshop", "reconciliation.py", *IMPORT)
        listed = self.cli("workshop", "reconciliation.py").stdout
        self.assertIn("Supplier invoice (practice-supplier) local-export/example-parts", listed)
        self.assertIn("Import recorded.", listed)
        inspected = self.cli("workshop", "reconciliation.py", "--inspect", SOURCE, INVOICE).stdout
        self.assertIn(f"Imported by {ACCOUNT} at ", inspected)
        self.assertIn("Compared to the ledger", inspected)
        self.assertNotIn("Synthetic workshop parts invoice", inspected)
        document = self.cli("workshop", "reconciliation.py", "--document", SOURCE, INVOICE).stdout
        self.assertEqual(document, "Synthetic workshop parts invoice\n")

        # Lens 3: the period observation and its audited budget share the finance policy scope.
        self.assertIn("Budget saved: 4000; warning threshold: 80%.",
                      self.cli("workshop", "costs.py", "--period-start", "2026-07-06",
                               "--set-budget", "4000", "80").stdout)
        report = self.cli("workshop", "costs.py", "--period-start", "2026-07-06", "--as-of", "2026-07-07").stdout
        self.assertIn("Cost observations: Workshop (EUR minor units)", report)
        self.assertIn("Synthetic policy: test-workshop-v1, jurisdiction TEST-WORKSHOP.", report)
        self.assertIn("Measured: 3500 (source time: 2026-07-07T00:00:00Z). Budget status: warning threshold reached.",
                      report)
        self.assertIn("Whole-period forecast: 4000 (source time: 2026-07-06T08:00:00Z). "
                      "Budget status: budget limit reached.", report)
        export = json.loads(self.cli("workshop", "costs.py", "--period-start", "2026-07-06",
                                     "--as-of", "2026-07-07", "--export").stdout)
        self.assertEqual((export["solution"], export["policy_id"], export["jurisdiction"], export["currency"]),
                         ("Workshop", "test-workshop-v1", "TEST-WORKSHOP", "EUR"))
        self.assertTrue(export["production_approval_required"])
        self.assertEqual(export["budget"], {"limit_minor": 4000, "warning_percent": 80})
        self.assertEqual(export["measured"]["amount_minor"], 3500)
        events = self.journal("workshop", "cost-budget-events.json")
        self.assertEqual([(event["actor"], event["action"], event["outcome"], event["limit_minor"],
                           event["warning_percent"]) for event in events],
                         [(ACCOUNT, "finance.cost-budget.updated", "success", 4000, 80)])
        self.assertEqual(events[0]["solution"], "Workshop")
        self.assertEqual(events[0]["period_start"], "2026-07-06T00:00:00Z")

        # The invoice amount is part of the reported period totals of the same solution.
        totals = self.cli("workshop", "finance.py", "--as-of", "2026-07-07").stdout
        self.assertIn("Synthetic test only — policy test-workshop-v1, jurisdiction TEST-WORKSHOP, currency EUR.",
                      totals)
        self.assertIn("Financial totals (minor units): income 10000; expenses 3500; net 6500.", totals)
        self.assertIn("Tax-preparation record (minor units, configured test categories only): "
                      "income 10000; expenses 2500; basis 7500.", totals)
        self.assertIn("Internal review: draft.", totals)

    def test_supplier_review_ceremonies_and_solution_independence_in_both_languages(self):
        recorded = self.review("workshop", ["--review", "practice-supplier", "contract", "reviewed",
                                            "--reason", "Synthetic contract checked"],
                               [("Type RECORD", "RECORD"), ("Review passphrase:", self.secret)])
        self.assertIn("Review decision recorded.", recorded)
        register = self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07").stdout
        self.assertIn("Contract workshop-parts-v1: Reviewed", register)
        self.assertIn(f"by {ACCOUNT}: Synthetic contract checked", register)

        # A wrong confirmation word or passphrase records nothing.
        refused = self.review("workshop", ["--review", "bench-supplier", "contract", "reviewed",
                                           "--reason", "Synthetic bench checked"],
                              [("Type RECORD", "NOPE")], code=1)
        self.assertIn("Decision not confirmed; nothing recorded.", refused)
        refused = self.review("workshop", ["--review", "bench-supplier", "contract", "reviewed",
                                           "--reason", "Synthetic bench checked"],
                              [("Type RECORD", "RECORD"), ("Review passphrase:", "wrong")], code=1)
        self.assertIn("Review authentication failed; nothing recorded.", refused)
        events = self.journal("workshop", "supplier-review-events.json")
        self.assertEqual([(event["supplier"], event["kind"], event["status"]) for event in events],
                         [("practice-supplier", "contract", "reviewed")])

        # The Dutch ceremony and register are a complete counterpart.
        vastgelegd = self.review("workshop", ["--review", "practice-supplier", "processing", "follow-up",
                                              "--reason", "Fictieve opvolging nodig"],
                                 [("Typ VASTLEGGEN", "VASTLEGGEN"), ("Beoordelingswachtzin:", self.secret)],
                                 lang="nl")
        self.assertIn("Beoordelingsbesluit vastgelegd.", vastgelegd)
        register = self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07", lang="nl").stdout
        self.assertIn("Leveranciersregister — Workshop", register)
        self.assertIn("Alleen fictieve gegevens. Een vastgelegde beoordeling is geen juridische goedkeuring.",
                      register)
        self.assertIn("Gekoppelde gemeten kosten quarterly-parts: 0 EUR in kleine munteenheden "
                      "(2026-04-01 tot 2026-07-01, einddatum niet inbegrepen)", register)
        self.assertIn("Verwerkersovereenkomst workshop-processing-v1: Opvolging vereist", register)
        self.assertIn(f"door {ACCOUNT}: Fictieve opvolging nodig", register)

        # The library solution keeps its own amounts under matching keys.
        library = self.cli("library", "suppliers.py", "--as-of", "2026-07-07", lang="nl").stdout
        self.assertIn("Leveranciersregister — Library", library)
        self.assertIn("Gekoppelde gemeten kosten quarterly-parts: 2351 USD in kleine munteenheden", library)
        self.assertNotIn("EUR", library)
        self.assertNotIn("2351", register)
        preview = self.cli("library", "reconciliation.py", "--preview", SOURCE, lang="nl").stdout
        self.assertIn("Leveranciersfactuur (practice-supplier) local-export/example-parts: boeking "
                      "sample-supplies, 2026-07-19T23:59:59Z, supplies, 1500 kleinste eenheden USD", preview)
        self.assertIn("Komt overeen met het grootboek; nog niet geïmporteerd.", preview)
        kosten = self.cli("library", "costs.py", "--period-start", "2026-07-06", "--as-of", "2026-07-13",
                          lang="nl").stdout
        self.assertIn("Kostenwaarnemingen: Library (kleine eenheden van USD)", kosten)
        self.assertIn("Gemeten: 0 (brontijd: 2026-07-13T00:00:00Z). Budgetstatus: niet beoordeeld.", kosten)
        self.assertIn("Voorspelling voor de hele periode: Niet beschikbaar "
                      "(verouderde waarneming van 2026-07-05T13:00:00Z).", kosten)

    def test_scoped_visibility_and_cross_solution_denial(self):
        # Supplier grants scope the invoice without touching the other records or blocks.
        self.cli("workshop", "reconciliation.py", *IMPORT)
        self.update("workshop", "reconciliation.json", suppliers={"practice-supplier": []})
        preview = self.cli("workshop", "reconciliation.py", "--preview", SOURCE).stdout
        self.assertIn("Financial record local-export/example-sales", preview)
        self.assertNotIn("Supplier invoice", preview)
        self.assertNotIn(INVOICE, preview)
        listed = self.cli("workshop", "reconciliation.py").stdout
        self.assertNotIn(INVOICE, listed)
        self.cli("workshop", "reconciliation.py", "--inspect", SOURCE, INVOICE, code=1)
        self.cli("workshop", "reconciliation.py", "--document", SOURCE, INVOICE, code=1)
        denied = self.cli("workshop", "reconciliation.py", *IMPORT, code=1)
        self.assertIn("Access denied for this action or its scope.", denied.stderr)
        self.update("workshop", "reconciliation.json", suppliers={"practice-supplier": [ACCOUNT]})
        self.assertIn(f"Imported by {ACCOUNT} at ",
                      self.cli("workshop", "reconciliation.py", "--inspect", SOURCE, INVOICE).stdout)

        # A reader of one solution is nobody in the other, in both languages.
        self.update("library", "suppliers.json", readers=[OTHER])
        self.update("library", "finance.json", readers=[OTHER])
        self.update("library", "reconciliation.json", readers=[OTHER])
        denied = self.cli("library", "suppliers.py", code=1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        denied = self.cli("library", "suppliers.py", lang="nl", code=1)
        self.assertIn("Geen toegang tot deze oplossing of handeling.", denied.stderr)
        denied = self.cli("library", "finance.py", "--as-of", "2026-07-13", code=1)
        self.assertIn("Access denied. This local account does not have the requested grant "
                      "for this solution.", denied.stderr)
        denied = self.cli("library", "costs.py", "--period-start", "2026-07-06", code=1)
        self.assertIn("Access denied. Ask the solution administrator for the required grant.", denied.stderr)
        denied = self.cli("library", "reconciliation.py", "--preview", SOURCE, code=1)
        self.assertIn("Access denied for this action or its scope.", denied.stderr)
        denied = self.cli("library", "reconciliation.py", "--preview", SOURCE, lang="nl", code=1)
        self.assertIn("Geen toegang voor deze actie of dit bereik.", denied.stderr)

        # Action grants are distinct: no reviewers, exporters or budget editors means no ceremony.
        self.update("workshop", "suppliers.json", reviewers={})
        self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07")
        denied = self.cli("workshop", "suppliers.py", "--review", "practice-supplier", "contract",
                          "reviewed", "--reason", "Synthetic contract checked", code=1)
        self.assertIn("Access denied for this solution or action.", denied.stderr)
        self.update_costs("workshop", budget_editors=[])
        denied = self.cli("workshop", "costs.py", "--period-start", "2026-07-06",
                          "--set-budget", "4000", "80", code=1)
        self.assertIn("Access denied. Ask the solution administrator for the required grant.", denied.stderr)
        self.update("workshop", "finance.json", exporters=[])
        denied = self.cli("workshop", "costs.py", "--period-start", "2026-07-06", "--export", code=1)
        self.assertIn("Access denied. Ask the solution administrator for the required grant.", denied.stderr)

    def test_missing_invalid_and_duplicate_cost_links_fail_closed(self):
        # An unknown cost id is "not measured", never zero and never another solution's amount.
        data = self.read("workshop", "supplier-register.json")
        data["records"]["practice-supplier"]["cost"] = "quarterly-ghost"
        self.write("workshop", "supplier-register.json", data)
        register = self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07").stdout
        self.assertIn("Linked cost quarterly-ghost: not measured", register)
        register = self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07", lang="nl").stdout
        self.assertIn("Gekoppelde kosten quarterly-ghost: niet gemeten", register)

        # A foreign-scoped, corrupt or malformed cost source is unavailable, not a fallback.
        self.write_text("library", "supplier-costs.json",
                        self.path("workshop", "supplier-costs.json").read_text(encoding="utf-8"))
        for lang, expected in (("en", "Linked cost quarterly-parts: measurement source unavailable"),
                               ("nl", "Gekoppelde kosten quarterly-parts: meetbron niet beschikbaar")):
            register = self.cli("library", "suppliers.py", "--as-of", "2026-07-07", lang=lang).stdout
            self.assertIn(expected, register)
            self.assertNotIn("2351", register)
        self.write_text("workshop", "supplier-costs.json", "{{{")
        self.assertIn("measurement source unavailable",
                      self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07").stdout)
        self.write_text("workshop", "supplier-costs.json",
                        '{"mode": "synthetic-test-only", "scope": "synthetic-workshop",\n'
                        ' "records": {"quarterly-parts": {"currency": "EUR", "amount_minor": 0,\n'
                        '   "period_start": "2026-04-01", "period_end": "2026-07-01"},\n'
                        '  "quarterly-parts": {"currency": "EUR", "amount_minor": 5,\n'
                        '   "period_start": "2026-04-01", "period_end": "2026-07-01"}}}')
        self.assertIn("measurement source unavailable",
                      self.cli("workshop", "suppliers.py", "--as-of", "2026-07-07").stdout)
        data = self.read("workshop", "supplier-register.json")
        del data["records"]["practice-supplier"]["cost"]
        self.write("workshop", "supplier-register.json", data)
        denied = self.cli("workshop", "suppliers.py", code=1)
        self.assertIn("Supplier register unavailable.", denied.stderr)
        denied = self.cli("workshop", "suppliers.py", lang="nl", code=1)
        self.assertIn("Leveranciersregister niet beschikbaar.", denied.stderr)

        # Invoices need a configured supplier and an expense category; duplicates never double-count.
        def package(records):
            self.write("workshop", "reconciliation-source.json",
                       {"mode": "synthetic-test-only", "source": SOURCE, "solution": "Workshop",
                        "jurisdiction": "TEST-WORKSHOP", "currency": "EUR", "records": records})

        row = self.read("workshop", "reconciliation-source.json")["records"][1]
        for change in ({"supplier": "ghost-supplier"}, {"category": "sales"}):
            package([{**row, **change}])
            for lang, expected in (("en", "The configured source package is missing or invalid."),
                                   ("nl", "Het ingestelde bronbestand ontbreekt of is ongeldig.")):
                denied = self.cli("workshop", "reconciliation.py", "--preview", SOURCE, lang=lang, code=1)
                self.assertIn(expected, denied.stderr)
        package([row, dict(row)])
        self.cli("workshop", "reconciliation.py", "--preview", SOURCE, code=1)
        package([row])
        self.cli("workshop", "reconciliation.py", *IMPORT)
        again = self.cli("workshop", "reconciliation.py", *IMPORT).stdout
        self.assertIn("Already imported. No duplicate decision was recorded.", again)
        self.assertEqual(len(self.journal("workshop", "reconciliation-events.json")), 1)
        package([{**row, "amount_minor": 2600}])
        denied = self.cli("workshop", "reconciliation.py", *IMPORT, code=1)
        self.assertIn("Conflicts with a recorded decision or import. Nothing was changed.", denied.stderr)
        denied = self.cli("workshop", "reconciliation.py", *IMPORT, lang="nl", code=1)
        self.assertIn("Strijdig met een vastgelegd besluit of een eerdere import. Niets gewijzigd.",
                      denied.stderr)
        self.assertEqual(len(self.journal("workshop", "reconciliation-events.json")), 1)

        # Duplicate or foreign-scoped period observations invalidate the reading, not the budget.
        self.assertIn("Budget saved: 4000; warning threshold: 80%.",
                      self.cli("workshop", "costs.py", "--period-start", "2026-07-06",
                               "--set-budget", "4000", "80").stdout)
        self.assertIn("Budget unchanged: 4000; warning threshold: 80%.",
                      self.cli("workshop", "costs.py", "--period-start", "2026-07-06",
                               "--set-budget", "4000", "80").stdout)
        self.assertEqual(len(self.journal("workshop", "cost-budget-events.json")), 1)
        observations = self.read("workshop", "workshop-costs.json")
        observations["solution"] = "Library"
        self.write("workshop", "workshop-costs.json", observations)
        report = self.cli("workshop", "costs.py", "--period-start", "2026-07-06", "--as-of", "2026-07-07").stdout
        self.assertEqual(report.count("Unavailable (source could not be validated for this scope)."), 2)
        observations["solution"] = "Workshop"
        observations["periods"].append(dict(observations["periods"][0]))
        self.write("workshop", "workshop-costs.json", observations)
        report = self.cli("workshop", "costs.py", "--period-start", "2026-07-06", "--as-of", "2026-07-07").stdout
        self.assertEqual(report.count("Unavailable (source could not be validated for this scope)."), 2)
        self.assertIn("Budget: 4000; warning threshold: 80%.", report)


if __name__ == "__main__":
    unittest.main()
