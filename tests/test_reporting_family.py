"""Cross-block acceptance for the reporting and analytics family.

Reproduces one operational report from synthetic records and checks its scope
and totals against the scoped analytics page for the same period, in two
independent solutions (Workshop Floor in English, Stadsbibliotheek in Dutch)
with their own calendars, thresholds, identities and export files. Missing,
partial and invalid sources must never read as zero, a small group must stay
unrecoverable from the markup or the totals, and delivery must stay off until
both the solution and the invocation opt in.

Backend-agnostic: the analytics app comes from ``analytics.create_app`` and the
report command from ``harness.block_command``, so ``MN_BACKEND=rust`` judges the
two Rust addons — ``mn-analytics`` for the page and ``mn-reports`` for the
command — while the default backend judges Python. Run the Rust backend through
the additive launcher so the proxies are installed:

    python3 -m unittest discover -s tests -p test_reporting_family.py
    MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_reporting_family.py

Loopback and local Unix sockets only: no network, no virtual machine, no live
analytics service and no real personal data.
"""

import json
import os
import pwd
import socket
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

import analytics
from harness import block_command

ACCOUNT = pwd.getpwuid(os.getuid()).pw_name

# Two independent solutions: distinct names, scopes, readers, anchors, period
# lengths and small-group thresholds. Nothing is shared between them.
SOLUTIONS = {
    "workshop": {
        "lang": "en",
        "name": "Workshop Floor",
        "reader": "floor-analyst",
        "anchor": "2026-03-02",
        "period_days": 3,
        "minimum": 3,
        "clock": datetime(2026, 3, 12, tzinfo=timezone.utc),
        "operations": "floor-operations.json",
        "coverage": ("2026-03-01T00:00:00Z", "2026-03-12T00:00:00Z"),
        "audience": "floor-audience.json",
        "visits": "floor-visits.json",
        "aggregate_minimum": 3,
        "retention": 10,
    },
    "library": {
        "lang": "nl",
        "name": "Stadsbibliotheek",
        "reader": "catalogus-analist",
        "anchor": "2026-03-02",
        "period_days": 7,
        "minimum": 5,
        "clock": datetime(2026, 3, 16, tzinfo=timezone.utc),
        "operations": "catalogus-handelingen.json",
        "coverage": ("2026-03-01T00:00:00Z", "2026-03-17T00:00:00Z"),
        "audience": "catalogus-doelgroep.json",
        "visits": "catalogus-bezoeken.json",
        "aggregate_minimum": 5,
        "retention": 20,
    },
}

# The closed period each solution reports on, the coverage end that makes it
# incomplete, and a clock far enough ahead to expire both retention windows.
PERIODS = {
    "workshop": {"as_of": "2026-03-08", "start": "2026-03-05", "end": "2026-03-08",
                 "partial_coverage_end": "2026-03-07T23:59:59Z"},
    "library": {"as_of": "2026-03-16", "start": "2026-03-09", "end": "2026-03-16",
                "partial_coverage_end": "2026-03-15T23:59:59Z"},
}
EXPIRED_CLOCK = datetime(2026, 4, 5, tzinfo=timezone.utc)

# Synthetic records per UTC day inside the reported period: (successes, failures).
RECORDS = {
    "workshop": {"2026-03-05": (6, 0), "2026-03-06": (4, 3), "2026-03-07": (0, 0)},
    "library": {"2026-03-10": (0, 5)},
}
TOTALS = {"workshop": (13, 3), "library": (5, 5)}

# A later Workshop period with one withheld day: the withheld cell hides its
# complement, and one withheld day hides the period totals too.
WITHHELD_DAY = {"2026-03-08": (2, 1), "2026-03-09": (0, 0), "2026-03-10": (5, 3)}


def records(days):
    rows = []
    for day, (success, failed) in sorted(days.items()):
        rows += [{"time": f"{day}T09:00:00Z", "outcome": "success"} for _ in range(success)]
        rows += [{"time": f"{day}T15:00:00Z", "outcome": "failed"} for _ in range(failed)]
    return rows


def operations_export(solution, days):
    coverage = SOLUTIONS[solution]["coverage"]
    return {"coverage_start": coverage[0], "coverage_end": coverage[1],
            "operations": records(days)}


def aggregate_export(solution, metric, count, contributors=None, scope=None):
    period = {"end": PERIODS[solution]["end"], "count": count}
    if contributors is not None:
        period["contributors"] = contributors
    return {"mode": "synthetic-test-only",
            "scope": scope or SOLUTIONS[solution]["name"], "metric": metric,
            "periods": {PERIODS[solution]["start"]: period}}


class Receiver:
    """A local Unix-socket receiver answering with a configurable acknowledgment."""

    def __init__(self, path, ack=b"OK\n"):
        self.path = Path(path)
        self.ack = ack
        self.received = []
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.bind(os.fspath(self.path))
        self.sock.listen()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self):
        while True:
            try:
                peer, _ = self.sock.accept()
            except OSError:
                return
            with peer:
                payload = peer.makefile("rb").readline()
                if not payload:
                    return
                self.received.append(json.loads(payload))
                peer.sendall(self.ack)

    def close(self):
        self.sock.close()


class ReportingFamilyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="mn-reporting-family-")
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.configs = {}
        self.apps = {}
        for solution, spec in SOLUTIONS.items():
            (self.root / solution).mkdir()
            self.write(solution, spec["operations"], operations_export(solution, RECORDS[solution]))
            self.write(solution, spec["audience"],
                       aggregate_export(solution, "audience", 7 if solution == "workshop" else 0))
            self.write(solution, spec["visits"],
                       aggregate_export(solution, "visits",
                                        20 if solution == "workshop" else 0,
                                        2 if solution == "workshop" else 0))
            self.configs[solution] = self.manifest(solution)
            self.rebuild(solution)

    # --- fixtures ---------------------------------------------------------

    def write(self, solution, name, value):
        (self.root / solution / name).write_text(json.dumps(value, ensure_ascii=False),
                                                 encoding="utf-8")

    def manifest(self, solution):
        """Write both configuration files for one solution and return their paths."""
        spec = SOLUTIONS[solution]
        base = {"version": 1, "name": spec["name"],
                # The report command checks the real local account; the page
                # checks the gateway identity. Both are solution-local grants.
                "readers": [spec["reader"], ACCOUNT],
                "operations": spec["operations"], "anchor": spec["anchor"],
                "period_days": spec["period_days"]}
        shapes = {
            "analytics": {**base, "minimum_group_size": spec["minimum"],
                          "synthetic_aggregates": {
                              "mode": "synthetic-test-only",
                              "audience": spec["audience"], "visits": spec["visits"],
                              "minimum_group_size": spec["aggregate_minimum"],
                              "retention_days": spec["retention"]}},
            "report": {**base, "delivery": None},
        }
        paths = {}
        for kind, manifest in shapes.items():
            path = self.root / solution / f"{kind}.json"
            path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            paths[kind] = path
        return paths

    def reconfigure(self, solution, kind, **options):
        path = self.configs[solution][kind]
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, **options}, ensure_ascii=False), encoding="utf-8")

    def rebuild(self, solution, clock=None):
        spec = SOLUTIONS[solution]
        now = clock or spec["clock"]
        self.apps[solution] = analytics.create_app(self.configs[solution]["analytics"],
                                                   clock=lambda: now)

    # --- request helpers --------------------------------------------------

    def page(self, solution, query=None, user="default", method="GET"):
        """One analytics request; the default query selects the reported period."""
        spec = SOLUTIONS[solution]
        if query is None:
            query = f"as_of={PERIODS[solution]['as_of']}"
        if spec["lang"] == "nl" and "lang=" not in query:
            query = f"lang=nl&{query}" if query else "lang=nl"
        reader = spec["reader"] if user == "default" else user
        env = {"PATH_INFO": "/", "QUERY_STRING": query, "REQUEST_METHOD": method}
        if reader is not None:
            env["REMOTE_USER"] = reader
        # A forged client header is never the gateway's injected identity.
        env["HTTP_X_REMOTE_USER"] = spec["reader"]
        captured = {}

        def start(status, headers):
            captured["status"] = status
            captured["headers"] = headers

        body = b"".join(self.apps[solution](env, start)).decode()
        return captured["status"], dict(captured["headers"]), body

    def report(self, solution, *args, lang=None, code=0):
        command = block_command("reports", self.configs[solution]["report"], *args)
        language = lang or SOLUTIONS[solution]["lang"]
        result = subprocess.run(command, capture_output=True, text=True, timeout=10,
                                env={**os.environ, "REPORTS_LANG": language})
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result

    # --- the acceptance path ----------------------------------------------

    def test_report_scope_and_totals_are_reproduced_from_synthetic_records(self):
        """The report names its period, its source and its totals - and the
        analytics page for the same period reports the same totals."""
        for solution, spec in SOLUTIONS.items():
            period = PERIODS[solution]
            total, failed = TOTALS[solution]
            english = spec["lang"] == "en"
            with self.subTest(solution=solution):
                out = self.report(solution, "--as-of", period["as_of"]).stdout
                self.assertIn(spec["name"], out)
                self.assertIn(spec["operations"], out)
                if english:
                    self.assertIn(f"Period (UTC): {period['start']} 00:00 included to "
                                  f"{period['end']} 00:00 excluded", out)
                    self.assertIn(f"Total operations (all records in the period): {total}", out)
                    self.assertIn(f"Failed operations (records with outcome = failed): {failed}",
                                  out)
                    self.assertIn("Source status: complete coverage.", out)
                    self.assertIn("Delivery: disabled. No receiver configured.", out)
                else:
                    self.assertIn(f"Periode (UTC): vanaf {period['start']} 00:00 tot "
                                  f"{period['end']} 00:00", out)
                    self.assertIn("Totaal aantal handelingen (alle records in de periode): "
                                  f"{total}", out)
                    self.assertIn("Mislukte handelingen (records met outcome = failed): "
                                  f"{failed}", out)
                    self.assertIn("Bronstatus: volledige dekking.", out)

                status, headers, body = self.page(solution)
                self.assertEqual(status, "200 OK")
                self.assertEqual(headers["Cache-Control"], "no-store")
                self.assertIn(spec["operations"], body)
                if english:
                    self.assertIn(f"From {period['start']} up to but not including "
                                  f"{period['end']}", body)
                    self.assertIn(f"Period totals: {total} operations, {failed} failed.", body)
                    self.assertIn("2026-03-05</th><td>6</td><td>0</td>", body)
                    self.assertIn("2026-03-06</th><td>7</td><td>3</td>", body)
                    self.assertIn("2026-03-07</th><td>0</td><td>0</td>", body)
                else:
                    self.assertIn(f"Van {period['start']} tot {period['end']}", body)
                    self.assertIn(f"Periodetotalen: {total} handelingen, waarvan {failed} "
                                  f"mislukt.", body)

    def test_schedules_are_independent_and_a_skip_is_not_a_failure(self):
        # Workshop closes every three days; the day before a boundary is a skip.
        skipped = self.report("workshop", "--as-of", "2026-03-07", "--scheduled").stdout
        self.assertEqual(skipped, "No report due today for Workshop Floor.\n")
        self.assertIn("Total operations (all records in the period): 13",
                      self.report("workshop", "--as-of", "2026-03-08", "--scheduled").stdout)

        # Library closes weekly, in Dutch, on its own calendar.
        self.assertEqual(self.report("library", "--as-of", "2026-03-15", "--scheduled").stdout,
                         "Vandaag staat er geen rapport gepland voor Stadsbibliotheek.\n")
        self.assertIn("Totaal aantal handelingen (alle records in de periode): 5",
                      self.report("library", "--as-of", "2026-03-16", "--scheduled").stdout)

        # Without a closed period there is no report at all, and that is an
        # error on stderr rather than a silent skip.
        denied = self.report("workshop", "--as-of", "2026-03-04", code=2)
        self.assertEqual(denied.stdout, "")
        self.assertIn("No completed reporting period for Workshop Floor", denied.stderr)

        # An unusable date is refused before anything is read.
        invalid = self.report("workshop", "--as-of", "20260308", lang="nl", code=2)
        self.assertEqual(invalid.stdout, "")
        self.assertIn("Ongeldige UTC-datum", invalid.stderr)

    def test_scope_is_enforced_before_any_source_is_read(self):
        for solution in SOLUTIONS:
            spec = SOLUTIONS[solution]
            outsider = SOLUTIONS["library" if solution == "workshop" else "workshop"]["reader"]
            dutch = spec["lang"] == "nl"
            with self.subTest(solution=solution):
                expected = ("Je hebt geen leesrecht voor deze trends in handelingen." if dutch
                            else "You do not have access to these operation trends.")
                # A foreign identity and no identity at all are both refused,
                # and a forged client header never becomes the identity.
                for user in (outsider, None):
                    status, _, body = self.page(solution, user=user)
                    self.assertEqual(status, "403 Forbidden")
                    self.assertEqual(body, expected)
                # The report command grants access by the real local account:
                # a reader list naming somebody else denies it.
                self.reconfigure(solution, "report", readers=[outsider])
                denied = self.report(solution, "--as-of", PERIODS[solution]["as_of"],
                                     "--deliver", code=1)
                self.assertEqual(denied.stdout, "")
                self.assertIn("Toegang geweigerd" if dutch else "Access denied", denied.stderr)
                self.assertFalse((self.root / solution / "receive.sock").exists())

    def test_missing_partial_and_invalid_sources_are_never_a_zero(self):
        for solution, spec in SOLUTIONS.items():
            period = PERIODS[solution]
            source = self.root / solution / spec["operations"]
            original = json.loads(source.read_text(encoding="utf-8"))
            english = spec["lang"] == "en"
            with self.subTest(solution=solution):
                # Partial coverage is a state of its own, with no counts.
                source.write_text(json.dumps(
                    {**original, "coverage_end": period["partial_coverage_end"]}),
                    encoding="utf-8")
                out = self.report(solution, "--as-of", period["as_of"], code=1).stdout
                self.assertIn("does not cover the whole period" if english
                              else "dekt niet de hele periode", out)
                self.assertNotIn("): 0", out)
                status, _, body = self.page(solution)
                self.assertEqual(status, "200 OK")
                self.assertNotIn("<table>", body)

                # Missing is unavailable, never an empty page.
                source.unlink()
                out = self.report(solution, "--as-of", period["as_of"], code=1).stdout
                self.assertIn("export does not exist" if english else "export bestaat niet", out)
                status, _, body = self.page(solution)
                self.assertEqual(status, "503 Service Unavailable")
                self.assertIn("Export missing" if english else "De export ontbreekt", body)

                # Unreadable or invalid is a source failure, not a zero.
                source.write_text('{"operations": []}', encoding="utf-8")
                out = self.report(solution, "--as-of", period["as_of"], code=1).stdout
                self.assertIn("could not be read or validated" if english
                              else "kon niet worden gelezen of gevalideerd", out)
                status, _, body = self.page(solution)
                self.assertEqual(status, "503 Service Unavailable")
                self.assertNotIn("Period totals:", body)
                self.assertNotIn("Periodetotalen:", body)

                # A record outside the declared coverage fails the whole export.
                source.write_text(json.dumps({**original, "operations": [
                    {"time": original["coverage_end"], "outcome": "success"}]}),
                    encoding="utf-8")
                self.assertIn("Source status: failed" if english else "Bronstatus: bronfout",
                              self.report(solution, "--as-of", period["as_of"], code=1).stdout)

                source.write_text(json.dumps(original), encoding="utf-8")
                self.report(solution, "--as-of", period["as_of"])

    def test_a_small_group_stays_unrecoverable_from_the_page(self):
        solution = "workshop"
        source = self.root / solution / SOLUTIONS[solution]["operations"]
        original = source.read_text(encoding="utf-8")
        query = "as_of=2026-03-11"
        source.write_text(json.dumps(operations_export(solution, WITHHELD_DAY)),
                          encoding="utf-8")
        reference = self.page(solution, query)[2]
        self.assertIn("Period totals withheld to protect a small group", reference)
        self.assertIn("Withheld: small group", reference)
        self.assertIn("2026-03-08</th><td colspan=\"2\">Withheld: small group</td>", reference)
        self.assertIn("2026-03-09</th><td>0</td><td>0</td>", reference)
        self.assertIn("2026-03-10</th><td>8</td><td>3</td>", reference)
        self.assertNotIn("2026-03-11</th>", reference)

        # Neither the small cell nor its complement leaks: every split that
        # keeps one nonzero count below the threshold renders identically.
        for success, failed in ((1, 0), (0, 2), (2, 8), (9, 1), (2, 2)):
            with self.subTest(success=success, failed=failed):
                days = {**WITHHELD_DAY, "2026-03-08": (success, failed)}
                source.write_text(json.dumps(operations_export(solution, days)),
                                  encoding="utf-8")
                self.assertEqual(self.page(solution, query)[2], reference)

        # The library threshold is 5, so four failures are withheld there while
        # five are published: independent solutions, independent limits.
        library_source = self.root / "library" / SOLUTIONS["library"]["operations"]
        for failed in (4, 5):
            with self.subTest(failed=failed):
                library_source.write_text(json.dumps(
                    operations_export("library", {"2026-03-10": (0, failed)})), encoding="utf-8")
                body = self.page("library")[2]
                if failed == 5:
                    self.assertIn("Periodetotalen: 5 handelingen, waarvan 5 mislukt.", body)
                else:
                    self.assertIn("Periodetotalen afgeschermd", body)
        source.write_text(original, encoding="utf-8")

    def test_synthetic_aggregates_are_separate_scoped_and_retention_bound(self):
        for solution, spec in SOLUTIONS.items():
            english = spec["lang"] == "en"
            with self.subTest(solution=solution):
                body = self.page(solution)[2]
                if english:
                    self.assertIn("<dt>Distinct audience members</dt><dd>7</dd>", body)
                    # Twenty visits from two people stay below the threshold of
                    # three distinct contributors.
                    self.assertIn("<dt>External visits</dt><dd>Withheld: small group</dd>", body)
                    self.assertNotIn("<dd>20</dd>", body)
                else:
                    self.assertIn("<dt>Unieke personen in de doelgroep</dt><dd>0</dd>", body)
                    self.assertIn("<dt>Externe bezoeken</dt><dd>0</dd>", body)

                # A foreign scope is a source failure, never data.
                other = "library" if solution == "workshop" else "workshop"
                self.write(solution, spec["audience"],
                           aggregate_export(solution, "audience", 7,
                                            scope=SOLUTIONS[other]["name"]))
                body = self.page(solution)[2]
                self.assertIn("Unavailable: the local export is missing, unreadable or invalid"
                              if english else "de lokale export ontbreekt, is onleesbaar of is "
                                              "ongeldig", body)
                self.write(solution, spec["audience"],
                           aggregate_export(solution, "audience",
                                            7 if english else 0))

                # Retention is measured from today, not from the chosen date,
                # and an expired period reads no source at all.
                self.rebuild(solution, EXPIRED_CLOCK)
                body = self.page(solution)[2]
                self.assertEqual(body.count("outside the retention window" if english
                                            else "buiten de bewaartermijn"), 2)
                self.assertNotIn("<dd>7</dd>", body)
                self.rebuild(solution)
                self.assertIn("<dd>7</dd>" if english else "<dd>0</dd>",
                              self.page(solution)[2])

    def test_delivery_needs_both_opt_ins_and_an_acknowledgment(self):
        solution = "workshop"
        period = PERIODS[solution]
        total, failed = TOTALS[solution]
        socket_path = self.root / solution / "receive.sock"

        # No socket in the manifest: `--deliver` still reports disabled and
        # the run fails, because delivery was asked for and did not happen.
        out = self.report(solution, "--as-of", period["as_of"], "--deliver", code=1).stdout
        self.assertIn("Delivery: disabled. No receiver configured.", out)
        self.assertFalse(socket_path.exists())

        self.reconfigure(solution, "report", delivery="receive.sock")
        receiver = Receiver(socket_path)
        try:
            # A socket without `--deliver` is a preview and sends nothing.
            out = self.report(solution, "--as-of", period["as_of"]).stdout
            self.assertIn("Delivery: preview only. Nothing sent.", out)
            self.assertEqual(receiver.received, [])

            out = self.report(solution, "--as-of", period["as_of"], "--deliver").stdout
            self.assertIn("Delivery: accepted by the local receiver.", out)
            self.assertEqual(receiver.received, [{
                "version": 1, "solution": "Workshop Floor",
                "period_start": f"{period['start']}T00:00:00Z",
                "period_end": f"{period['end']}T00:00:00Z",
                "source": SOLUTIONS[solution]["operations"], "state": "available",
                "total_operations": total, "failed_operations": failed,
            }])

            receiver.received.clear()
            receiver.ack = b"NO\n"
            out = self.report(solution, "--as-of", period["as_of"], "--deliver", code=1).stdout
            self.assertIn("Delivery: not confirmed by the local receiver.", out)
        finally:
            receiver.close()

    def test_delivery_never_follows_a_socket_outside_the_solution(self):
        solution = "workshop"
        self.reconfigure(solution, "report", delivery="receive.sock")
        outside = self.root / "library" / "receive.sock"
        (self.root / solution / "receive.sock").symlink_to(outside)
        receiver = Receiver(outside)
        try:
            out = self.report(solution, "--as-of", PERIODS[solution]["as_of"],
                              "--deliver", code=1).stdout
            self.assertIn("Delivery: not confirmed by the local receiver.", out)
            self.assertEqual(receiver.received, [])
        finally:
            receiver.close()
            outside.unlink()
            (self.root / solution / "receive.sock").unlink()

    def test_bilingual_pages_carry_the_same_facts(self):
        solution = "workshop"
        as_of = PERIODS[solution]["as_of"]
        english = self.page(solution, f"as_of={as_of}")[2]
        dutch = self.page(solution, f"lang=nl&as_of={as_of}")[2]
        self.assertIn('<html lang="en">', english)
        self.assertIn('<html lang="nl">', dutch)
        for body in (english, dutch):
            self.assertIn("13", body)
            self.assertIn(PERIODS[solution]["start"], body)
            self.assertIn(SOLUTIONS[solution]["operations"], body)
        self.assertIn("Period totals: 13 operations, 3 failed.", english)
        self.assertIn("Periodetotalen: 13 handelingen, waarvan 3 mislukt.", dutch)
        # The language switch keeps the selected date.
        self.assertIn(f"/?lang=nl&amp;as_of={as_of}", english)
        self.assertIn(f"/?as_of={as_of}", dutch)

    def test_selection_validation_precedes_every_read(self):
        as_of = PERIODS["workshop"]["as_of"]
        for query in ("solution=library", "minimum_group_size=1", "as_of=20260308",
                      "as_of=2026-03-20", f"as_of={as_of}&as_of={as_of}", "lang=fr",
                      "lang=", "as_of="):
            with self.subTest(query=query):
                status, _, body = self.page("workshop", query)
                self.assertEqual(status, "400 Bad Request")
                self.assertEqual(body, "Invalid selection. Choose a UTC date no later than "
                                       "today and use the configured solution.")
        status, headers, body = self.page("workshop", method="POST")
        self.assertEqual(status, "405 Method Not Allowed")
        self.assertEqual(headers["Allow"], "GET")
        self.assertEqual(body, "Operation trends are read-only.")
        status, _, body = self.page("workshop", f"as_of={as_of}")
        self.assertEqual(status, "200 OK")
        self.assertNotIn("Invalid selection", body)


if __name__ == "__main__":
    unittest.main()
