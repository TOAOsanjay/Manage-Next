import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from auditlog import create_app


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
OTHER = ACCOUNT + "-not-the-local-user"
WORKSHOP_END = "2026-07-07"
LIBRARY_END = "2026-07-13"


def write_json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


class FinanceTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        for name in ("workshop", "library"):
            shutil.copytree(ROOT / "examples" / name, folder / name)
        self.workshop = folder / "workshop/finance.json"
        self.library = folder / "library/finance.json"
        self.workshop_ledger = self.workshop.with_name("workshop-finance.json")
        self.library_ledger = self.library.with_name("library-finance.json")
        self.journal = self.workshop.with_name("finance-review-events.json")
        self.approval = self.workshop.with_name("finance-policy-approval.json")
        for config in (self.workshop, self.library):
            self.configure(config, readers=[ACCOUNT], exporters=[ACCOUNT], reviewers=[ACCOUNT])
        self.configure(self.workshop, assertion_reporters=[ACCOUNT])

    def configure(self, config, **fields):
        write_json(config, {**read_json(config), **fields})

    def run_finance(self, config, day, *flags, lang="en", code=0, **env):
        result = subprocess.run([sys.executable, ROOT / "finance.py", config, "--as-of", day, *flags],
                                env={**os.environ, "FINANCE_LANG": lang, **env},
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result

    def export(self, config, day):
        return json.loads(self.run_finance(config, day, "--export").stdout)

    def test_operator_output_in_english_and_dutch(self):
        for lang, expected in (
            ("en", ("Financial report: Workshop", "jurisdiction TEST-WORKSHOP", "Not a filing or legal advice",
                    "Production use requires domain-policy approval", "00:00 included", "00:00 excluded",
                    "net 6500", "basis 7500", "Internal review: draft.")),
            ("nl", ("Financieel rapport: Workshop", "rechtsgebied TEST-WORKSHOP", "Geen aangifte of juridisch advies",
                    "Productiegebruik vereist goedkeuring van het domeinbeleid", "00:00 (inclusief)", "00:00 (exclusief)",
                    "netto 6500", "grondslag 7500", "Interne beoordeling: concept.")),
        ):
            with self.subTest(lang=lang):
                output = self.run_finance(self.workshop, WORKSHOP_END, lang=lang).stdout
                for text in expected:
                    self.assertIn(text, output)
        reviewed_nl = self.run_finance(self.workshop, WORKSHOP_END, "--mark-reviewed", lang="nl")
        self.assertIn("beoordeeld (geen beleidsgoedkeuring)", reviewed_nl.stdout)
        reviewed_en = self.run_finance(self.workshop, WORKSHOP_END)
        self.assertIn("reviewed (not policy approval)", reviewed_en.stdout)

    def test_closed_periods_and_allowlisted_export(self):
        no_period = self.run_finance(self.workshop, "2026-07-06", code=2)
        self.assertIn("No completed", no_period.stderr)
        self.assertEqual(no_period.stdout, "")
        payload = self.export(self.workshop, WORKSHOP_END)
        assertions = payload.pop("manual_assertions")
        self.assertEqual(payload, {
            "version": 1, "solution": "Workshop", "jurisdiction": "TEST-WORKSHOP", "currency": "EUR",
            "period_start": "2026-07-06T00:00:00Z", "period_end": "2026-07-07T00:00:00Z",
            "policy_id": "test-workshop-v1", "mode": "synthetic-test-only", "production_approval_required": True,
            "is_filing": False, "is_legal_advice": False,
            "financial_report": {"income_minor": 10000, "expense_minor": 3500, "net_minor": 6500},
            "tax_preparation": {"income_minor": 10000, "expense_minor": 2500, "basis_minor": 7500, "status": "draft"},
        })
        self.assertEqual(assertions.keys(), {"filing", "payment"})
        for assertion in assertions.values():
            self.assertEqual(assertion.keys(), {"reported_status", "independently_verified", "update_token"})
            self.assertIsNone(assertion["reported_status"])
            self.assertIs(assertion["independently_verified"], False)
            self.assertRegex(assertion["update_token"], r"^[0-9a-f]{64}$")
        following = self.export(self.workshop, "2026-07-08")
        self.assertEqual(following["financial_report"], {"income_minor": 400, "expense_minor": 0, "net_minor": 400})
        self.assertFalse(self.journal.exists())

        self.run_finance(self.library, "2026-07-12", code=2)
        zero = self.export(self.library, LIBRARY_END)
        self.assertEqual(zero, self.export(self.library, "2026-07-19"))
        self.assertEqual((zero["solution"], zero["jurisdiction"], zero["currency"], zero["policy_id"],
                          zero["period_start"], zero["period_end"]),
                         ("Library", "TEST-LIBRARY", "USD", "test-library-v1",
                          "2026-07-06T00:00:00Z", "2026-07-13T00:00:00Z"))
        self.assertEqual(zero["financial_report"], {"income_minor": 0, "expense_minor": 0, "net_minor": 0})
        self.assertEqual(zero["tax_preparation"], {"income_minor": 0, "expense_minor": 0, "basis_minor": 0, "status": "draft"})
        next_week = self.export(self.library, "2026-07-20")
        self.assertEqual(next_week["tax_preparation"]["basis_minor"], -300)

    def test_missing_and_incomplete_data_do_not_emit_amounts_or_a_review(self):
        for day, expected in (("2026-07-27", "dekt niet de hele periode"), (LIBRARY_END, "export bestaat niet")):
            if day == LIBRARY_END:
                self.library_ledger.unlink()
            with self.subTest(day=day):
                report = self.run_finance(self.library, day, "--mark-reviewed", lang="nl", code=1)
                self.assertIn(expected, report.stdout)
                self.assertNotIn("Financiële totalen", report.stdout)
                self.assertNotIn("Interne beoordeling", report.stdout)
                self.assertFalse(self.library.with_name(self.journal.name).exists())
                result = self.run_finance(self.library, day, "--export", lang="nl", code=1)
                self.assertEqual(result.stdout, "")
                self.assertIn(expected, result.stderr)

    def test_reader_export_and_review_grants_are_solution_local(self):
        self.configure(self.library, readers=[OTHER], exporters=[OTHER], reviewers=[OTHER])
        for flags in ((), ("--export",), ("--mark-reviewed",)):
            result = self.run_finance(self.library, LIBRARY_END, *flags, lang="nl", code=1,
                                      USER=OTHER, LOGNAME=OTHER, REMOTE_USER=OTHER)
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr.split(".")[0], "Toegang geweigerd")
        self.assertFalse(self.library.with_name(self.journal.name).exists())

        self.configure(self.workshop, exporters=[], reviewers=[])
        self.assertIn("net 6500", self.run_finance(self.workshop, WORKSHOP_END).stdout)
        for flag in ("--export", "--mark-reviewed"):
            denied = self.run_finance(self.workshop, WORKSHOP_END, flag, code=1)
            self.assertEqual(denied.stdout, "")
            self.assertIn("Access denied", denied.stderr)
        self.assertFalse(self.journal.exists())

    def test_review_is_atomic_idempotent_and_bound_to_the_record(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.run_finance(self.workshop, WORKSHOP_END, "--mark-reviewed"), range(2)))
        self.assertEqual(sum("already reviewed" in result.stdout for result in results), 1)
        event, = read_json(self.journal)
        self.assertEqual((event["actor"], event["action"], event["outcome"], event["solution"], event["policy_id"],
                          event["jurisdiction"], event["period_start"], event["period_end"]),
                         (ACCOUNT, "finance.tax-preparation.reviewed", "success", "Workshop", "test-workshop-v1",
                          "TEST-WORKSHOP", "2026-07-06T00:00:00Z", "2026-07-07T00:00:00Z"))
        self.assertRegex(event["time"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.assertEqual(self.export(self.workshop, WORKSHOP_END)["tax_preparation"]["status"], "reviewed")
        self.assertEqual(self.export(self.workshop, "2026-07-08")["tax_preparation"]["status"], "draft")
        self.assertEqual(self.export(self.library, LIBRARY_END)["tax_preparation"]["status"], "draft")

        snapshot = read_json(self.workshop_ledger)
        snapshot["entries"][-1]["amount_minor"] += 1  # A different period does not invalidate this review.
        write_json(self.workshop_ledger, snapshot)
        self.assertEqual(self.export(self.workshop, WORKSHOP_END)["tax_preparation"]["status"], "reviewed")
        snapshot["entries"][1]["amount_minor"] += 1
        write_json(self.workshop_ledger, snapshot)
        self.assertEqual(self.export(self.workshop, WORKSHOP_END)["tax_preparation"]["status"], "draft")
        self.run_finance(self.workshop, WORKSHOP_END, "--mark-reviewed")
        history = read_json(self.journal)
        self.assertEqual(len(history), 2)
        self.assertEqual(history[0], event)
        self.assertNotEqual(history[1]["record"], event["record"])
        self.configure(self.workshop, policy={**read_json(self.workshop)["policy"], "basis_categories": ["sales"]})
        self.configure(self.approval, policy=read_json(self.workshop)["policy"])
        self.assertEqual(self.export(self.workshop, WORKSHOP_END)["tax_preparation"]["status"], "draft")

    def test_bad_arguments_policy_and_grants_are_rejected(self):
        self.assertIn("Ongeldige UTC-datum", self.run_finance(self.workshop, "20260707", lang="nl", code=2).stderr)
        for flags in (("--export", "--mark-reviewed"), ("--production",)):
            self.assertIn("Invalid arguments", self.run_finance(self.workshop, WORKSHOP_END, *flags, code=2).stderr)
        original = read_json(self.workshop)
        for options in ({"period_days": True}, {"exporters": [OTHER]}, {"review_events": "../other.json"},
                        {"review_events": self.workshop_ledger.name}, {"policy": {**original["policy"], "mode": "production"}},
                        {"policy": {**original["policy"], "jurisdiction": "NL"}},
                        {"policy": {**original["policy"], "basis_categories": ["unknown"]}}):
            with self.subTest(options=options):
                write_json(self.workshop, {**original, **options})
                error = self.run_finance(self.workshop, WORKSHOP_END, "--export", code=2)
                self.assertIn("Cannot load the finance solution", error.stderr)
                self.assertEqual(error.stdout, "")

    def test_bad_entries_and_mismatched_scope_fail_closed(self):
        original = read_json(self.workshop_ledger)
        row = original["entries"][0]
        for snapshot in (
            read_json(self.library_ledger), {**original, "jurisdiction": "TEST-OTHER"},
            {**original, "currency": "USD"}, {**original, "mode": "production"},
            {**original, "entries": [row, row]},
            *({**original, "entries": [{**row, **override}]} for override in (
                {"amount_minor": True}, {"amount_minor": -1}, {"amount_minor": 1.5}, {"category": "unknown"},
                {"time": original["coverage_end"]}, {"time": "not a date"},
            )),
        ):
            with self.subTest(snapshot=snapshot):
                write_json(self.workshop_ledger, snapshot)
                result = self.run_finance(self.workshop, WORKSHOP_END, "--export", code=1)
                self.assertIn("could not be read or validated for this solution", result.stderr)
                self.assertEqual(result.stdout, "")
        self.workshop_ledger.unlink()
        self.workshop_ledger.symlink_to(self.library_ledger)
        denied = self.run_finance(self.workshop, WORKSHOP_END, "--export", code=2)
        self.assertEqual(denied.stdout, "")

    def test_unusable_audit_journal_cannot_record_a_review(self):
        write_json(self.journal, {"unexpected": True})
        result = self.run_finance(self.workshop, WORKSHOP_END, "--mark-reviewed", code=1)
        self.assertIn("Cannot read or update the finance journal", result.stderr)
        self.assertNotIn("Internal review:", result.stdout)
        self.assertEqual(read_json(self.journal), {"unexpected": True})
        self.journal.unlink()
        outside = self.library.with_name(self.journal.name)
        self.journal.symlink_to(outside)
        self.run_finance(self.workshop, WORKSHOP_END, "--mark-reviewed", code=2)
        self.assertFalse(outside.exists())

    def test_preparation_refuses_unapproved_or_unavailable_settings_in_both_languages(self):
        approval = read_json(self.approval)
        mismatched = {**approval, "policy": {**approval["policy"], "basis_categories": ["sales"]}}
        foreign = read_json(self.library.with_name(self.approval.name))
        for lang, expected in (("en", "Approved test policy"), ("nl", "Goedgekeurd testbeleid")):
            for candidate in (None, {}, mismatched, foreign, {**approval, "period_days": True}):
                with self.subTest(lang=lang, candidate=candidate):
                    if candidate is None:
                        self.approval.unlink()
                    else:
                        write_json(self.approval, candidate)
                    for flags in ((), ("--export",), ("--mark-reviewed",),
                                  ("--record-assertion", "filed", "--evidence", "test-receipt",
                                   "--expect-assertion", "0" * 64)):
                        result = self.run_finance(self.workshop, WORKSHOP_END, *flags, lang=lang, code=2)
                        self.assertEqual(result.stdout, "")
                        self.assertIn(expected, result.stderr)
                    self.assertFalse(self.journal.exists())
            write_json(self.approval, approval)

    def test_manual_assertions_are_separate_from_review_and_visible_in_the_scoped_audit(self):
        reviewed = self.run_finance(self.workshop, WORKSHOP_END, "--mark-reviewed").stdout
        self.assertIn("Filing: no manual assertion (not independently verified)", reviewed)
        tokens = self.export(self.workshop, WORKSHOP_END)["manual_assertions"]
        common = ("--expect-assertion", tokens["filing"]["update_token"], "--evidence", "test-filing-receipt")
        filed = self.run_finance(self.workshop, WORKSHOP_END, "--record-assertion", "filed", *common).stdout
        self.assertIn("Filing: manually reported as filed (not independently verified)", filed)
        self.assertIn("Payment: no manual assertion", filed)
        paid = self.run_finance(self.workshop, WORKSHOP_END, "--record-assertion", "paid",
                                "--expect-assertion", tokens["payment"]["update_token"],
                                "--evidence", "test-payment-receipt", lang="nl").stdout
        self.assertIn("Betaling: handmatig gemeld als betaald (niet onafhankelijk geverifieerd)", paid)
        report = self.export(self.workshop, WORKSHOP_END)
        self.assertEqual(report["tax_preparation"]["status"], "reviewed")
        self.assertIs(report["is_filing"], False)
        for kind, expected in (("filing", "filed"), ("payment", "paid")):
            self.assertEqual(report["manual_assertions"][kind]["reported_status"], expected)
            self.assertIs(report["manual_assertions"][kind]["independently_verified"], False)
        self.assertNotIn("receipt", json.dumps(report))

        review, filing, payment = read_json(self.journal)
        for event, kind, status in ((filing, "filing", "filed"), (payment, "payment", "paid")):
            self.assertEqual(
                tuple(event[key] for key in ("actor", "solution", "jurisdiction", "policy_id", "period_start",
                                             "period_end", "action", "outcome", "kind", "status", "evidence")),
                (ACCOUNT, "Workshop", "TEST-WORKSHOP", "test-workshop-v1", "2026-07-06T00:00:00Z",
                 "2026-07-07T00:00:00Z", "finance.tax-preparation.assertion-recorded", "success", kind,
                 status, f"test-{kind}-receipt"))
            self.assertEqual(event["record"], review["record"])

        audit = self.workshop.with_name("finance-audit.json")
        write_json(audit, {"version": 1, "name": "Workshop", "readers": [ACCOUNT], "events": self.journal.name})
        app = create_app(audit)
        for actor, expected in ((ACCOUNT, "200 OK"), (OTHER, "403 Forbidden")):
            responses = []
            body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/api/events",
                                 "QUERY_STRING": "", "REMOTE_USER": actor},
                                lambda status, headers: responses.append(status)))
            self.assertEqual(responses, [expected])
            self.assertEqual(body.count(b"finance.tax-preparation.assertion-recorded"), 2 if actor == ACCOUNT else 0)

    def test_assertions_fail_closed_on_grant_evidence_and_unavailable_sources_in_both_languages(self):
        content = self.workshop_ledger.read_bytes()
        token = self.export(self.workshop, WORKSHOP_END)["manual_assertions"]["filing"]["update_token"]
        flags = ("--record-assertion", "filed", "--expect-assertion", token)
        for lang, denied, evidence, missing, failed in (
            ("en", "Access denied", "synthetic evidence reference", "does not exist", "could not be read"),
            ("nl", "Toegang geweigerd", "verwijzing naar fictief bewijs", "bestaat niet", "kon niet worden gelezen"),
        ):
            with self.subTest(lang=lang):
                result = self.run_finance(self.library, LIBRARY_END, *flags, "--evidence", "test-receipt",
                                          lang=lang, code=1)
                self.assertEqual(result.stdout, "")
                self.assertIn(denied, result.stderr)
                for evidence_flags in ((), ("--evidence", "https://invalid.example/receipt")):
                    result = self.run_finance(self.workshop, WORKSHOP_END, *flags, *evidence_flags, lang=lang, code=2)
                    self.assertEqual(result.stdout, "")
                    self.assertIn(evidence, result.stderr)
                for source_state, expected in ((None, missing), (b"{}", failed)):
                    if source_state is None:
                        self.workshop_ledger.unlink()
                    else:
                        self.workshop_ledger.write_bytes(source_state)
                    result = self.run_finance(self.workshop, WORKSHOP_END, *flags, "--evidence", "test-receipt",
                                              lang=lang, code=1)
                    self.assertIn(expected, result.stdout)
                    self.assertNotIn(token, result.stdout)
                self.workshop_ledger.write_bytes(content)
        self.assertFalse(self.journal.exists())
        self.assertFalse(self.library.with_name(self.journal.name).exists())

    def test_competing_assertions_cannot_overwrite_and_a_new_report_requires_a_new_token(self):
        for day, lang, message in (
            (WORKSHOP_END, "en", "This assertion or report changed"),
            ("2026-07-08", "nl", "Deze melding of dit rapport is gewijzigd"),
        ):
            token = self.export(self.workshop, day)["manual_assertions"]["filing"]["update_token"]
            common = ("--expect-assertion", token, "--evidence", "test-receipt")

            def submit(status):
                return subprocess.run([sys.executable, ROOT / "finance.py", self.workshop, "--as-of", day,
                                       "--record-assertion", status, *common],
                                      env={**os.environ, "FINANCE_LANG": lang}, capture_output=True, text=True, timeout=5)

            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(submit, ("filed", "not-filed")))
            self.assertEqual(sorted(result.returncode for result in results), [0, 1])
            loser = next(result for result in results if result.returncode == 1)
            self.assertIn(message, loser.stderr)
            self.assertNotIn(token, loser.stdout)
            reported = self.export(self.workshop, day)["manual_assertions"]["filing"]
            self.assertEqual(reported["reported_status"], "filed" if results[0].returncode == 0 else "not-filed")
            self.assertNotEqual(reported["update_token"], token)
        self.assertEqual([event["sequence"] for event in read_json(self.journal)], [1, 1])

        current = reported["update_token"]
        self.run_finance(self.workshop, day, "--record-assertion", "not-filed", "--expect-assertion", current,
                         "--evidence", "test-correction", lang="nl")
        self.assertEqual([event["sequence"] for event in read_json(self.journal)], [1, 1, 2])
        current = self.export(self.workshop, day)["manual_assertions"]["filing"]["update_token"]
        snapshot = read_json(self.workshop_ledger)
        snapshot["entries"][-1]["amount_minor"] += 1
        write_json(self.workshop_ledger, snapshot)
        stale = self.run_finance(self.workshop, day, "--record-assertion", "filed", "--expect-assertion", current,
                                 "--evidence", "test-receipt", lang="nl", code=1)
        self.assertIn(message, stale.stderr)
        self.assertIsNone(self.export(self.workshop, day)["manual_assertions"]["filing"]["reported_status"])
        self.assertEqual([event["sequence"] for event in read_json(self.journal)], [1, 1, 2])


if __name__ == "__main__":
    unittest.main()
