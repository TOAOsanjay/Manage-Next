import json
import os
import pwd
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from string import Formatter


ROOT = Path(__file__).resolve().parents[1]
ACCOUNT = pwd.getpwuid(os.getuid()).pw_name


class ReportTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        folder = Path(temporary.name)
        self.workshop = self.copy_solution("workshop", folder)
        self.library = self.copy_solution("library", folder)

    def copy_solution(self, name, folder):
        source = ROOT / "examples" / name
        target = folder / name
        target.mkdir()
        config = target / "report.json"
        data = json.loads((source / config.name).read_text(encoding="utf-8"))
        shutil.copyfile(source / data["operations"], target / data["operations"])
        data["readers"] = [ACCOUNT]
        config.write_text(json.dumps(data), encoding="utf-8")
        return config

    def configure(self, config, **options):
        data = json.loads(config.read_text(encoding="utf-8"))
        config.write_text(json.dumps({**data, **options}), encoding="utf-8")

    def command(self, config, as_of, *args):
        return [sys.executable, ROOT / "reports.py", config, "--as-of", as_of, *args]

    def run_report(self, config, as_of, *args, lang="en", code=0, **env):
        result = subprocess.run(self.command(config, as_of, *args), capture_output=True, text=True, timeout=5,
                                env={**os.environ, "REPORTS_LANG": lang, **env})
        self.assertEqual(result.returncode, code, (result.stdout, result.stderr))
        return result

    def test_exact_boundaries_and_no_unfinished_period(self):
        no_report = self.run_report(self.workshop, "2026-07-06", code=2)
        self.assertIn("No completed reporting period", no_report.stderr)
        first = self.run_report(self.workshop, "2026-07-07").stdout
        self.assertIn("2026-07-06 00:00 included to 2026-07-07 00:00 excluded", first)
        self.assertIn("Total operations (all records in the period): 2", first)
        self.assertIn("Failed operations (records with outcome = failed): 1", first)
        second = self.run_report(self.workshop, "2026-07-08").stdout
        self.assertIn("2026-07-07 00:00 included to 2026-07-08 00:00 excluded", second)
        self.assertIn("Total operations (all records in the period): 1", second)
        self.assertIn("Failed operations (records with outcome = failed): 0", second)

    def test_independent_schedules_and_known_zero(self):
        not_due = self.run_report(self.library, "2026-07-12", "--scheduled").stdout
        self.assertEqual(not_due, "No report due today for Library.\n")
        due = self.run_report(self.library, "2026-07-13", "--scheduled").stdout
        self.assertIn("2026-07-06 00:00 included to 2026-07-13 00:00 excluded", due)
        self.assertIn("Calculation source: catalog-operations.json", due)
        self.assertIn("Total operations (all records in the period): 0", due)
        self.assertIn("Source status: complete coverage", due)
        self.assertIn("disabled", due)
        between_runs = self.run_report(self.library, "2026-07-14").stdout
        self.assertEqual(between_runs, due)
        self.assertEqual(self.run_report(self.library, "2026-07-14", "--scheduled").stdout, not_due)

    def test_denial_does_not_render_or_deliver_and_env_cannot_grant_access(self):
        reader = ACCOUNT + "-other"
        self.configure(self.library, readers=[reader], delivery="receive.sock")
        with socket.socket(socket.AF_UNIX) as receiver:
            receiver.bind(os.fspath(self.library.parent / "receive.sock"))
            receiver.listen()
            result = self.run_report(self.library, "2026-07-13", "--deliver", lang="nl", code=1,
                                     USER=reader, LOGNAME=reader, REMOTE_USER=reader)
            self.assertIn("Toegang geweigerd", result.stderr)
            self.assertEqual(result.stdout, "")
            receiver.setblocking(False)
            with self.assertRaises(BlockingIOError):
                receiver.accept()
        self.assertIn("Operational report: Workshop", self.run_report(self.workshop, "2026-07-07").stdout)

    def test_missing_incomplete_and_failed_data_are_not_zero(self):
        source = self.library.parent / "catalog-operations.json"
        for lang, snippets in {
            "en": ("does not cover the whole period", "export does not exist", "could not be read or validated"),
            "nl": ("dekt niet de hele periode", "export bestaat niet", "kon niet worden gelezen of gevalideerd"),
        }.items():
            with self.subTest(lang=lang):
                shutil.copyfile(ROOT / "examples/library/catalog-operations.json", source)
                partial = self.run_report(self.library, "2026-07-20", lang=lang, code=1).stdout
                source.unlink()
                missing = self.run_report(self.library, "2026-07-13", lang=lang, code=1).stdout
                source.write_text('{"operations": []}', encoding="utf-8")
                failed = self.run_report(self.library, "2026-07-13", lang=lang, code=1).stdout
                for output, snippet in zip((partial, missing, failed), snippets):
                    self.assertIn(snippet, output)
                    self.assertIn("catalog-operations.json", output)
                    self.assertNotIn("): 0", output)
        source.unlink()
        source.mkdir()
        self.assertIn("Source status: failed", self.run_report(self.library, "2026-07-13", code=1).stdout)

    def test_invalid_operation_cannot_turn_into_zero(self):
        source = self.library.parent / "catalog-operations.json"
        export = json.loads(source.read_text(encoding="utf-8"))
        export["operations"] = [{"time": export["coverage_end"], "outcome": "success"}]
        source.write_text(json.dumps(export), encoding="utf-8")
        output = self.run_report(self.library, "2026-07-13", code=1).stdout
        self.assertIn("Source status: failed", output)
        self.assertNotIn("Total operations", output)

    def test_only_opted_in_solution_contacts_local_receiver(self):
        with socket.socket(socket.AF_UNIX) as receiver:
            receiver.bind(os.fspath(self.workshop.parent / "receive.sock"))
            receiver.listen()
            disabled = self.run_report(self.workshop, "2026-07-07", "--deliver", code=1)
            self.assertIn("Delivery: disabled", disabled.stdout)
            self.configure(self.workshop, delivery="receive.sock")
            preview = self.run_report(self.workshop, "2026-07-07")
            self.assertIn("preview only. Nothing sent", preview.stdout)
            receiver.setblocking(False)
            with self.assertRaises(BlockingIOError):
                receiver.accept()
            receiver.settimeout(4)

            for ack, expected_code, expected_message in [(b"OK\n", 0, "accepted by"),
                                                          (b"NO\n", 1, "not confirmed")]:
                command = self.command(self.workshop, "2026-07-07", "--scheduled", "--deliver")
                with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                      env={**os.environ, "REPORTS_LANG": "en"}) as job:
                    with receiver.accept()[0] as peer:
                        peer.settimeout(3)
                        with peer.makefile("rb") as payload:
                            report = json.load(payload)
                        peer.sendall(ack)
                    stdout, stderr = job.communicate(timeout=5)
                    self.assertEqual(job.returncode, expected_code, stderr)
                    self.assertIn(expected_message, stdout)
                self.assertEqual(report, {
                    "version": 1, "solution": "Workshop", "period_start": "2026-07-06T00:00:00Z",
                    "period_end": "2026-07-07T00:00:00Z", "source": "workshop-operations.json",
                    "state": "available", "total_operations": 2, "failed_operations": 1,
                })

    def test_delivery_cannot_follow_a_socket_outside_solution(self):
        self.configure(self.workshop, delivery="receive.sock")
        outside = self.library.parent / "receive.sock"
        (self.workshop.parent / "receive.sock").symlink_to(outside)
        with socket.socket(socket.AF_UNIX) as receiver:
            receiver.bind(os.fspath(outside))
            receiver.listen()
            output = self.run_report(self.workshop, "2026-07-07", "--deliver", code=1).stdout
            self.assertIn("Delivery: not confirmed", output)
            receiver.setblocking(False)
            with self.assertRaises(BlockingIOError):
                receiver.accept()

    def test_bilingual_operator_output_and_catalog_fields(self):
        en, nl = (json.loads((ROOT / f"locales/reports.{lang}.json").read_text(encoding="utf-8"))
                  for lang in ("en", "nl"))
        self.assertEqual(en.keys(), nl.keys())
        for key in en:
            fields = lambda value: {field for _, field, _, _ in Formatter().parse(value) if field}
            self.assertEqual(fields(en[key]), fields(nl[key]), key)
        output = self.run_report(self.workshop, "2026-07-07", lang="nl").stdout
        self.assertIn("Operationeel rapport: Workshop", output)
        self.assertIn("Periode (UTC): vanaf 2026-07-06 00:00 tot 2026-07-07 00:00", output)
        self.assertIn("Berekeningsbron: workshop-operations.json", output)
        self.assertIn("Totaal aantal handelingen (alle records in de periode): 2", output)
        self.assertIn("Mislukte handelingen (records met outcome = failed): 1", output)
        self.assertIn("Bezorging: uitgeschakeld", output)
        result = self.run_report(self.workshop, "20260707", lang="nl", code=2)
        self.assertIn("Ongeldige UTC-datum", result.stderr)


if __name__ == "__main__":
    unittest.main()
