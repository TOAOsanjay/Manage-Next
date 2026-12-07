import json
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from analytics import create_app


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.apps = {}
        for solution in ("library", "workshop"):
            folder = self.base / solution
            folder.mkdir()
            config = folder / "analytics.test.json"
            shutil.copyfile(EXAMPLES / solution / config.name, config)
            manifest = json.loads(config.read_text())
            for source in (manifest["operations"], *(manifest["synthetic_aggregates"][key]
                                                     for key in ("audience", "visits"))):
                shutil.copyfile(EXAMPLES / solution / source, folder / source)
            self.apps[solution] = create_app(config, clock=lambda: datetime(2026, 7, 13, tzinfo=timezone.utc))

    def request(self, solution="workshop", query="as_of=2026-07-08", *, reader="workshop-analyst",
                method="GET", status="200 OK", **extra):
        env = {"PATH_INFO": "/", "QUERY_STRING": query, "REQUEST_METHOD": method, "REMOTE_USER": reader, **extra}
        def start_response(actual, headers):
            self.assertEqual(status, actual)
            self.assertIn(("Cache-Control", "no-store"), headers)
        return b"".join(self.apps[solution](env, start_response)).decode()

    def test_closed_period_boundaries_and_daily_trend_in_both_languages(self):
        for lang, totals, heading, trend, source in [
            ("en", "Period totals: 6 operations, 3 failed.", "From 2026-07-06 up to but not including 2026-07-08", "Show daily trend", "Calculation source"),
            ("nl", "Periodetotalen: 6 handelingen, waarvan 3 mislukt.", "Van 2026-07-06 tot 2026-07-08", "Toon dagtrend", "Berekeningsbron"),
        ]:
            for day in (8, 9):
                with self.subTest(lang=lang, day=day):
                    body = self.request(query=f"lang={lang}&as_of=2026-07-{day:02d}")
                    for text in (totals, heading, trend, source, "trend-operations.json", 'outcome = failed',
                                 '2026-07-06</th><td>3</td><td>0</td>', '2026-07-07</th><td>3</td><td>3</td>'):
                        self.assertIn(text, body)
                    self.assertNotIn("2026-07-08</th>", body)
        self.assertIn("No reporting period had closed", self.request(query="as_of=2026-07-07"))

    def test_small_group_and_complement_cannot_be_recovered_from_markup_or_totals(self):
        source = self.base / "workshop/trend-operations.json"
        query = "as_of=2026-07-10&lang=nl"
        original = self.request(query=query)
        self.assertIn("Periodetotalen afgeschermd", original)
        self.assertIn("Afgeschermd: kleine groep", original)
        self.assertIn('2026-07-09</th><td>0</td><td>0</td>', original)
        export = json.loads(source.read_text())
        for success, failure in ((1, 0), (0, 2), (2, 8), (9, 1)):
            with self.subTest(success=success, failure=failure):
                export["operations"] = [{"time": "2026-07-08T11:00:00Z", "outcome": outcome}
                                        for outcome, n in (("success", success), ("failed", failure)) for _ in range(n)]
                source.write_text(json.dumps(export))
                self.assertEqual(self.request(query=query), original)

    def test_library_has_its_own_week_export_threshold_and_known_zero(self):
        def library():
            return self.request("library", "lang=nl", reader="catalog-analyst")
        body = library()
        self.assertIn("Library", body)
        self.assertIn("catalog-operations.json", body)
        self.assertIn("Van 2026-07-06 tot 2026-07-13", body)
        self.assertIn("Periodetotalen: 0 handelingen, waarvan 0 mislukt", body)
        source = self.base / "library/catalog-operations.json"
        export = json.loads(source.read_text())
        export["operations"] = [{"time": export["coverage_start"], "outcome": "failed"}] * 3
        source.write_text(json.dumps(export))
        self.assertIn("Periodetotalen afgeschermd", library())
        export["operations"].append(export["operations"][0])
        source.write_text(json.dumps(export))
        self.assertIn("Periodetotalen: 4 handelingen, waarvan 4 mislukt", library())

    def test_access_and_request_validation_precede_aggregation(self):
        with (patch("analytics.operation_counts", side_effect=AssertionError("unauthorized source access")),
              patch("analytics.LocalAggregateAdapter.read", side_effect=AssertionError("unauthorized aggregate access"))):
            for solution, reader in [("library", "workshop-analyst"), ("workshop", "catalog-analyst"), ("library", None)]:
                body = self.request(solution, "lang=nl&solution=workshop", reader=reader, status="403 Forbidden",
                                    HTTP_X_REMOTE_USER="catalog-analyst")
                self.assertEqual(body, "Je hebt geen leesrecht voor deze trends in handelingen.")
            for query in ("solution=library", "minimum_group_size=1", "as_of=20260708", "as_of=2026-07-14",
                          "as_of=2026-07-08&as_of=2026-07-09"):
                self.request(query=query, status="400 Bad Request")
            self.request(method="POST", status="405 Method Not Allowed")

    def test_incomplete_missing_invalid_and_out_of_scope_sources_are_not_zero(self):
        source = self.base / "library/catalog-operations.json"
        export = json.loads(source.read_text())
        export["coverage_start"] = "2026-07-06T00:00:01Z"
        source.write_text(json.dumps(export))
        def check(status, message):
            body = self.request("library", "lang=nl", reader="catalog-analyst", status=status)
            self.assertIn(message, body)
            self.assertNotIn("Periodetotalen:", body)
            self.assertNotIn("<table>", body)
        check("200 OK", "dekt deze periode niet volledig")
        source.unlink()
        check("503 Service Unavailable", "De export ontbreekt")
        source.write_text('{"operations": []}')
        check("503 Service Unavailable", "kon niet worden gelezen of gevalideerd")
        source.unlink()
        source.symlink_to(self.base / "workshop/trend-operations.json")
        check("503 Service Unavailable", "kon niet worden gelezen of gevalideerd")

    def test_threshold_required_and_not_coerced(self):
        config = self.base / "workshop/analytics.test.json"
        manifest = json.loads(config.read_text())
        del manifest["minimum_group_size"]
        for extra in ({}, {"minimum_group_size": False}, {"minimum_group_size": 0}, {"minimum_group_size": "3"}):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                config.write_text(json.dumps({**manifest, **extra}))
                create_app(config)

    def test_synthetic_metrics_are_separate_and_enforce_solution_thresholds(self):
        for lang, labels, withheld in (
            ("en", ("Distinct audience members", "External visits"), "Withheld: small group"),
            ("nl", ("Unieke personen in de doelgroep", "Externe bezoeken"), "Afgeschermd: kleine groep"),
        ):
            def value(label, count):
                return f"<dt>{label}</dt><dd>{count}</dd>"

            with self.subTest(lang=lang):
                body = self.request(query=f"lang={lang}&as_of=2026-07-08")
                self.assertIn(value(labels[0], 4), body)
                self.assertIn(value(labels[1], 9), body)
                body = self.request(query=f"lang={lang}&as_of=2026-07-10")
                for label in labels:
                    self.assertIn(value(label, withheld), body)
                self.assertNotIn("<dd>12</dd>", body)  # Twelve visits from two people.
                body = self.request("library", f"lang={lang}", reader="catalog-analyst")
                for label in labels:
                    self.assertIn(value(label, 0), body)

        source = self.base / "library/library-audience.test.json"
        export = json.loads(source.read_text())
        period = export["periods"]["2026-07-06"]
        for count, display in ((4, "Withheld: small group"), (5, "5")):
            period["count"] = count
            source.write_text(json.dumps(export))
            body = self.request("library", "", reader="catalog-analyst")
            self.assertIn(f"<dt>Distinct audience members</dt><dd>{display}</dd>", body)

    def test_retention_uses_current_utc_date_not_selected_date_and_skips_expired_sources(self):
        config = self.base / "workshop/analytics.test.json"
        self.apps["workshop"] = create_app(config, clock=lambda: datetime(2026, 7, 14, tzinfo=timezone.utc))
        with patch("audience_analytics.solution_path", side_effect=AssertionError("expired source read")):
            for lang, text in (("en", "outside the retention window"), ("nl", "buiten de bewaartermijn")):
                body = self.request(query=f"lang={lang}&as_of=2026-07-08")
                self.assertEqual(body.count(text), 2)
                self.assertNotIn("<dd>0</dd>", body)
                self.assertNotIn("<dd>4</dd>", body)
                self.assertNotIn("<dd>9</dd>", body)

    def test_aggregate_source_failure_is_localized_and_does_not_hide_other_metrics(self):
        source = self.base / "workshop/workshop-visits.test.json"
        export = json.loads(source.read_text())
        source.unlink()
        languages = (
            ("en", "the local export is missing, unreadable or invalid", "does not cover this period"),
            ("nl", "de lokale export ontbreekt, is onleesbaar of is ongeldig", "de export dekt deze periode niet"),
        )

        def verify(message_index):
            for lang, *messages in languages:
                body = self.request(query=f"lang={lang}&as_of=2026-07-08")
                self.assertIn(messages[message_index], body)
                self.assertIn("<dd>4</dd>", body)
                self.assertNotIn("<dd>0</dd>", body)
                self.assertNotIn("<dd>9</dd>", body)
                self.assertIn("<details>", body)

        verify(0)
        source.write_text("{")
        verify(0)
        source.write_text(json.dumps({**export, "scope": "Library"}))
        verify(0)
        source.write_text(json.dumps({**export, "periods": {}}))
        verify(1)
        bad_period = {"end": "2026-07-08", "count": 9, "contributors": 0}
        source.write_text(json.dumps({**export, "periods": {"2026-07-06": bad_period}}))
        verify(0)
        source.unlink()
        source.symlink_to(self.base / "library/library-visits.test.json")
        verify(0)

    def test_invalid_policy_is_rejected_and_operations_only_remains_available(self):
        config = self.base / "workshop/analytics.test.json"
        manifest = json.loads(config.read_text())
        policy = manifest.pop("synthetic_aggregates")
        for override in ({"mode": "live"}, {"minimum_group_size": True}, {"retention_days": 0},
                         {"visits": "../library/library-visits.test.json"}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                config.write_text(json.dumps({**manifest, "synthetic_aggregates": {**policy, **override}}))
                create_app(config)
        config.write_text(json.dumps(manifest))
        self.apps["workshop"] = create_app(config, clock=lambda: datetime(2026, 7, 13, tzinfo=timezone.utc))
        body = self.request()
        self.assertIn("6 operations, 3 failed", body)
        self.assertIn("no synthetic aggregate source is configured", body)
