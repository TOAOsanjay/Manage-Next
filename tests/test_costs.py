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


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name
OTHER = ACCOUNT + "-not-the-local-user"
START = "2026-07-06"
DAY = "2026-07-07"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class CostTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        for name in ("workshop", "library"):
            shutil.copytree(ROOT / "examples" / name, folder / name)
            path = folder / name / "finance.json"
            config = read_json(path)
            config.update(readers=[ACCOUNT], exporters=[ACCOUNT], reviewers=[])
            config["costs"]["budget_editors"] = [ACCOUNT]
            write_json(path, config)
        self.workshop = folder / "workshop/finance.json"
        self.library = folder / "library/finance.json"
        self.source = self.workshop.with_name("workshop-costs.json")
        self.journal = self.workshop.with_name("cost-budget-events.json")

    def cli(self, config, *flags, start=START, lang="en", code=0, **env):
        result = subprocess.run([sys.executable, ROOT / "costs.py", config, "--period-start", start, *flags],
                                env={**os.environ, "COSTS_LANG": lang, **env},
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        if code:
            self.assertEqual(result.stdout, "")
        return result

    def export(self, config, as_of=DAY, **kwargs):
        return json.loads(self.cli(config, "--export", "--as-of", as_of, **kwargs).stdout)

    def test_scoped_budget_warning_and_export(self):
        self.cli(self.workshop, "--set-budget", "4000", "87")
        self.assertEqual(self.export(self.workshop), {
            "version": 1, "solution": "Workshop", "policy_id": "test-workshop-v1", "jurisdiction": "TEST-WORKSHOP",
            "currency": "EUR", "period_start": "2026-07-06T00:00:00Z", "period_end": "2026-07-07T00:00:00Z",
            "as_of": DAY, "mode": "synthetic-test-only", "production_approval_required": True,
            "budget": {"limit_minor": 4000, "warning_percent": 87},
            "measured": {"state": "available", "amount_minor": 3500, "observed_at": "2026-07-07T00:00:00Z",
                         "warning": "warning"},
            "forecast": {"state": "available", "amount_minor": 4000, "observed_at": "2026-07-06T08:00:00Z",
                         "warning": "limit_reached"},
        })
        self.cli(self.workshop, "--set-budget", "4000", "88")
        self.assertEqual(self.export(self.workshop)["measured"]["warning"], "below_warning")
        self.cli(self.workshop, "--set-budget", "5000", "70")
        report = self.export(self.workshop)
        self.assertEqual((report["measured"]["warning"], report["forecast"]["warning"]), ("warning", "warning"))
        library = self.export(self.library, "2026-07-13", lang="nl")
        self.assertEqual((library["solution"], library["policy_id"], library["currency"], library["period_end"],
                          library["budget"], library["measured"]["amount_minor"], library["forecast"]["state"]),
                         ("Library", "test-library-v1", "USD", "2026-07-13T00:00:00Z", None, 0, "stale"))
        self.assertFalse(self.library.with_name(self.journal.name).exists())

    def test_reader_export_and_edit_grants_are_distinct(self):
        config = read_json(self.workshop)
        config["exporters"] = []
        config["costs"]["budget_editors"] = []
        write_json(self.workshop, config)
        self.assertIn("Measured: 3500", self.cli(self.workshop, "--as-of", DAY).stdout)
        for flags in (("--export",), ("--set-budget", "4000", "80")):
            denied = self.cli(self.workshop, *flags, lang="nl", code=1)
            self.assertIn("Toegang geweigerd", denied.stderr)
        self.assertFalse(self.journal.exists())
        config.update(readers=[OTHER], exporters=[OTHER])
        config["costs"]["budget_editors"] = [OTHER]
        write_json(self.workshop, config)
        for flags in ((), ("--export",), ("--set-budget", "4000", "80")):
            denied = self.cli(self.workshop, *flags, USER=OTHER, LOGNAME=OTHER, REMOTE_USER=OTHER, code=1)
            self.assertIn("Access denied", denied.stderr)
        self.assertFalse(self.journal.exists())

    def test_budget_changes_are_atomic_audited_and_period_local(self):
        def edit(_):
            return self.cli(self.workshop, "--set-budget", "4000", "80", lang="nl").stdout

        with ThreadPoolExecutor(max_workers=2) as pool:
            outputs = list(pool.map(edit, range(2)))
        self.assertEqual(sum("Budget opgeslagen" in output for output in outputs), 1)
        self.assertEqual(sum("Budget ongewijzigd" in output for output in outputs), 1)
        first, = read_json(self.journal)
        self.assertEqual({key: value for key, value in first.items() if key != "time"}, {
            "solution": "Workshop", "policy_id": "test-workshop-v1", "jurisdiction": "TEST-WORKSHOP",
            "currency": "EUR", "period_start": "2026-07-06T00:00:00Z", "period_end": "2026-07-07T00:00:00Z",
            "actor": ACCOUNT, "action": "finance.cost-budget.updated", "outcome": "success",
            "limit_minor": 4000, "warning_percent": 80,
        })
        self.assertRegex(first["time"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
        self.source.unlink()
        self.cli(self.workshop, "--set-budget", "6000", "65")
        self.cli(self.workshop, "--set-budget", "2000", "100", start=DAY)
        self.assertEqual(read_json(self.journal)[0], first)
        self.assertEqual(len(read_json(self.journal)), 3)
        self.assertEqual(self.export(self.workshop)["budget"], {"limit_minor": 6000, "warning_percent": 65})
        self.assertEqual(self.export(self.workshop, start=DAY)["budget"], {"limit_minor": 2000, "warning_percent": 100})

    def test_missing_stale_future_and_measured_zero_are_distinct(self):
        self.cli(self.workshop, "--set-budget", "5000", "80")
        mixed = self.export(self.workshop, "2026-07-09")
        self.assertEqual((mixed["measured"]["state"], mixed["measured"]["amount_minor"]), ("available", 3500))
        self.assertEqual(mixed["forecast"], {"state": "stale", "amount_minor": None,
                                            "observed_at": "2026-07-06T08:00:00Z", "warning": "not_evaluated"})
        self.assertEqual(self.export(self.workshop, START)["measured"]["state"], "future")
        zero = self.export(self.workshop, "2026-07-08", start=DAY)
        self.assertEqual((zero["measured"]["amount_minor"], zero["forecast"]["state"]), (0, "missing"))
        later = self.export(self.workshop, "2026-07-09", start="2026-07-08")
        self.assertEqual(later["measured"]["state"], "missing")
        self.source.unlink()
        missing = self.export(self.workshop)
        for kind in ("measured", "forecast"):
            self.assertEqual(missing[kind], {"state": "missing", "amount_minor": None,
                                             "observed_at": None, "warning": "not_evaluated"})
        self.assertEqual(missing["budget"]["limit_minor"], 5000)

    def test_source_cannot_cross_scope_or_period_boundaries(self):
        original = read_json(self.source)
        row = original["periods"][0]
        for variant in (
            read_json(self.library.with_name("library-costs.json")),
            *({**original, **scope} for scope in ({"currency": "USD"}, {"policy_id": "test-other"},
                                                 {"jurisdiction": "TEST-OTHER"}, {"mode": "production"})),
            {**original, "periods": [row, row]},
            {**original, "periods": [{**row, "period_end": "2026-07-08T00:00:00Z"}]},
            {**original, "periods": [{**row, "measured": {"amount_minor": True, "observed_at": row["period_end"]}}]},
        ):
            with self.subTest(variant=variant):
                write_json(self.source, variant)
                report = self.export(self.workshop)
                for kind in ("measured", "forecast"):
                    self.assertEqual((report[kind]["state"], report[kind]["amount_minor"]), ("invalid", None))
        self.source.unlink()
        self.source.symlink_to(self.library.with_name("library-costs.json"))
        self.cli(self.workshop, "--export", code=2)
        for start in (DAY, "2026-06-29", "9999-12-31"):
            self.cli(self.library, "--export", start=start, code=2)
        self.cli(self.workshop, "--export", start="9999-12-31", code=2)

    def test_invalid_budget_configuration_and_audit_fail_closed(self):
        for limit, warning in (("0", "80"), ("123", "101"), ("123", "0"), ("123", "0.5")):
            self.cli(self.workshop, "--set-budget", limit, warning, code=2)
        self.assertFalse(self.journal.exists())
        config = read_json(self.workshop)
        for key, variant in (("budget_editors", [OTHER]), ("source", "../library/library-costs.json"),
                             ("budget_events", config["ledger"]), ("budget_events", config["review_events"])):
            write_json(self.workshop, {**config, "costs": {**config["costs"], key: variant}})
            self.cli(self.workshop, "--set-budget", "100", "80", code=2)
        write_json(self.workshop, {**config, "policy": {**config["policy"], "mode": "production"}})
        self.cli(self.workshop, "--export", code=2)
        write_json(self.workshop, config)
        self.cli(self.workshop, "--set-budget", "100", "80")
        event, = read_json(self.journal)
        invalid = [{**event, "currency": "USD"}]
        write_json(self.journal, invalid)
        for flags in (("--set-budget", "100", "80"), ("--export",)):
            self.assertIn("Cannot read or update", self.cli(self.workshop, *flags, code=1).stderr)
        self.assertEqual(read_json(self.journal), invalid)

    def test_operator_help_and_read_paths_in_both_languages(self):
        self.cli(self.workshop, "--set-budget", "4000", "80")
        for lang, help_title, expected in (
            ("en", "Usage", ("Cost observations: Workshop", "Measured: 3500", "Whole-period forecast: 4000",
                              "budget limit reached", "service-owner approval")),
            ("nl", "Gebruik", ("Kostenwaarnemingen: Workshop", "Gemeten: 3500", "Voorspelling voor de hele periode: 4000",
                                "budgetgrens bereikt", "goedkeuring van de diensteigenaar")),
        ):
            with self.subTest(lang=lang):
                self.assertIn(help_title, self.cli(self.workshop, "--help", lang=lang).stdout)
                report = self.cli(self.workshop, "--as-of", DAY, lang=lang).stdout
                for text in expected:
                    self.assertIn(text, report)
        stale = self.cli(self.workshop, "--as-of", "2026-07-10", lang="nl").stdout
        self.assertIn("Niet beschikbaar (verouderde waarneming", stale)
        self.assertNotIn("3500", stale)


if __name__ == "__main__":
    unittest.main()
