import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit
from wsgiref.util import setup_testing_defaults

from resources import SyntheticObservationAdapter, create_app


ROOT = Path(__file__).resolve().parents[1]
API = "/api/resources"


def request(app, url="/", *, user=None, method="GET"):
    parts = urlsplit(url)
    env = {"PATH_INFO": parts.path, "QUERY_STRING": parts.query, "REQUEST_METHOD": method,
           "HTTP_REMOTE_USER": "workshop-reader"}
    setup_testing_defaults(env)
    env["wsgi.input"] = io.BytesIO()
    if user is not None:
        env["REMOTE_USER"] = user
    response = []
    body = b"".join(app(env, lambda status, headers: response.extend((int(status[:3]), dict(headers)))))
    code, headers = response
    return code, headers, body.decode("utf-8")


class ResourceInspection(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.config = Path(temp.name) / "solution.json"
        self.source = self.config.with_name("inventory.json")
        self.ids = [f"resource-{i}" for i in range(22)]
        self.manifest = {"version": 1, "name": "<Workshop>", "readers": ["reader"],
                         "adapter": "synthetic-json", "inventory": self.source.name, "resource_ids": self.ids}
        self.config.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.app = create_app(self.config)

    def write(self, snapshot):
        self.source.write_text(json.dumps(snapshot), encoding="utf-8")

    def observe(self, **grants):
        approvals = {}
        for category, (fields, rows) in grants.items():
            path = self.config.with_name(category + ".json")
            path.write_text(json.dumps(rows), encoding="utf-8")
            approvals[category] = {
                "adapter": "synthetic-" + category.replace("_", "-"),
                "source": path.name,
                "fields": fields,
            }
        self.config.write_text(json.dumps({**self.manifest, "observations": approvals}), encoding="utf-8")
        self.app = create_app(self.config)

    def detail(self, resource="resource-0"):
        status, _, body = request(self.app, f"{API}?resource={resource}", user="reader")
        self.assertEqual(status, 200)
        return json.loads(body)["resource"]

    def test_examples_are_independent_and_only_granted_readers_see_each_solution(self):
        for example, reader, unrelated, own_id, other_id in (
            ("workshop", "workshop-reader", "catalog-reader", "workshop-queue", "library-index"),
            ("library", "catalog-reader", "workshop-reader", "library-index", "workshop-queue"),
        ):
            app = create_app(ROOT / "examples" / example / "resources.json")
            status, _, body = request(app, f"{API}?resource={own_id}", user=reader)
            self.assertEqual(status, 200)
            data = json.loads(body)["resource"]
            self.assertEqual(data["relationships"]["depends_on"],
                             ["workshop-archive" if example == "workshop" else "library-media"])
            self.assertEqual(data["diagnostics"]["state"], "truncated" if example == "workshop" else "available")
            self.assertEqual(data["metrics"], {"state": "stale"} if example == "workshop" else
                             {"state": "available", "cpu_percent": 12, "memory_percent": 49})
            self.assertEqual(data["network_policy"], {"state": "available", "ingress": "restricted", **(
                {"egress": "not_restricted"} if example == "workshop" else {})})
            for path in ("/", API):
                for lang, denied in (("en", "You do not have access"), ("nl", "Je hebt geen toegang")):
                    with self.subTest(example=example, path=path, lang=lang):
                        status, headers, body = request(app, f"{path}?lang={lang}", user=reader)
                        self.assertEqual(status, 200)
                        self.assertEqual(headers["Cache-Control"], "no-store")
                        self.assertIn(own_id, body)
                        self.assertNotIn(other_id, body)
                        for wrong_user in (None, unrelated):
                            for detail in ("", f"&resource={own_id}"):
                                status, _, body = request(app, f"{path}?lang={lang}{detail}", user=wrong_user)
                                self.assertEqual(status, 403)
                                self.assertIn(denied, body)
                                self.assertNotIn(own_id, body)
                        status, _, body = request(app, f"{path}?lang={lang}&resource={other_id}", user=reader)
                        self.assertEqual(status, 404)
                        if path == API:
                            self.assertEqual(json.loads(body), {"state": "absent"})
                        else:
                            self.assertNotIn(other_id, body)

    def test_projection_and_field_level_observation_states(self):
        self.observe(diagnostics=(["codes"], {
            "resource-0": {"age_seconds": 300, "codes": [
                "probe_failed", "probe_failed", "capacity_low", "restart_observed", "ready"], "logs": "private-marker"},
            "resource-1": {"age_seconds": 10, "codes": [{"secret": "private-marker"}]},
            "resource-2": {"age_seconds": 10, "codes": []},
        }))
        self.write({"foreign": {"kind": "service"}, "resource-0": {
            "kind": "service", "lifecycle": "active", "health": "degraded",
            "configuration": {"internal_url": "private-marker", "password": "synthetic-marker"},
            "logs": "private-marker", "token": "synthetic-marker",
        }, "resource-1": {"kind": "storage", "health": "synthetic-marker"},
            "resource-2": {"kind": "storage"}})
        code, _, body = request(self.app, API, user="reader")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(body), {"state": "available", "resources": [
            {"id": "resource-0", "kind": "service"}, {"id": "resource-1", "kind": "storage"},
            {"id": "resource-2", "kind": "storage"}]})
        for resource, fields in (
            ("resource-0", {"lifecycle": {"state": "available", "value": "active"},
                            "health": {"state": "available", "value": "degraded"},
                            "diagnostics": {"state": "truncated", "codes": ["probe_failed", "capacity_low", "restart_observed"]}}),
            ("resource-1", {"lifecycle": {"state": "absent"}, "health": {"state": "unavailable"},
                            "diagnostics": {"state": "unavailable"}}),
            ("resource-2", {"lifecycle": {"state": "absent"}, "health": {"state": "absent"},
                            "diagnostics": {"state": "absent"}}),
        ):
            status, _, body = request(self.app, f"{API}?resource={resource}", user="reader")
            self.assertEqual(status, 200)
            result = json.loads(body)
            self.assertEqual(result["state"], "available")
            self.assertEqual(result["resource"], {"id": resource, "kind": "service" if resource == "resource-0" else "storage", **fields})
            for lang in ("en", "nl"):
                status, _, markup = request(self.app, f"/?resource={resource}&lang={lang}", user="reader")
                self.assertEqual(status, 200)
                self.assertNotIn("-marker", markup)
                self.assertIn("&lt;Workshop&gt;", markup)
                self.assertIn(f'<html lang="{lang}">', markup)
        for lang, heading, health, partial in (
            ("en", "Diagnostics", "Degraded", "Diagnostics are incomplete"),
            ("nl", "Diagnostiek", "Verminderd beschikbaar", "De diagnostiek is onvolledig"),
        ):
            _, _, markup = request(self.app, f"/?resource=resource-0&lang={lang}", user="reader")
            for text in (heading, health, partial):
                self.assertIn(text, markup)

    def test_scoped_projection_applies_before_truncation_and_hides_unapproved_fields(self):
        self.write({"resource-0": {"kind": "service", "diagnostics": ["ready"]}})
        self.observe(
            relationships=(["depends_on"], {"resource-0": {
                "age_seconds": 12, "depends_on": ["library-media", "resource-1", "resource-1",
                                                   "resource-2", "resource-3", "resource-4"]}}),
            metrics=(["cpu_percent"], {"resource-0": {
                "age_seconds": 10, "cpu_percent": 0, "memory_percent": "private-marker"}}),
            network_policy=(["ingress"], {"resource-0": {
                "age_seconds": 10, "ingress": "restricted", "egress": "not_restricted", "rules": ["private-marker"]}}),
        )
        self.assertEqual(self.detail(), {
            "id": "resource-0", "kind": "service", "health": {"state": "absent"}, "lifecycle": {"state": "absent"},
            "relationships": {"state": "truncated", "depends_on": ["resource-1", "resource-2", "resource-3"]},
            "metrics": {"state": "available", "cpu_percent": 0},
            "network_policy": {"state": "available", "ingress": "restricted"},
        })
        for lang, labels in (("en", ("Relationships are incomplete", "CPU usage", "Restrictions observed")),
                             ("nl", ("De relaties zijn onvolledig", "CPU-gebruik", "Beperkingen waargenomen"))):
            _, _, body = request(self.app, f"/?resource=resource-0&lang={lang}", user="reader")
            for label in (*labels, "0%"):
                self.assertIn(label, body)
            for hidden in ("library-media", "resource-4", "private-marker", "Diagnostics", "Diagnostiek",
                           "Memory usage", "Geheugengebruik", "Outbound traffic", "Uitgaand verkeer"):
                self.assertNotIn(hidden, body)

    def test_missing_stale_and_failed_adapters_are_independent(self):
        self.write({"resource-0": {"kind": "service"}})
        self.observe(
            relationships=(["depends_on"], {"resource-0": {"age_seconds": 40, "depends_on": ["library-media"]}}),
            diagnostics=(["codes"], {"resource-0": {"age_seconds": 301, "codes": ["ready"]}}),
            metrics=(["cpu_percent"], {}),
            network_policy=(["egress"], {"resource-0": {"age_seconds": 15, "egress": "restricted"}}),
        )
        metrics = self.config.with_name("metrics.json")
        self.assertEqual(self.detail()["metrics"], {"state": "absent"})
        for value in (True, -1, 101, "private-marker"):
            metrics.write_text(json.dumps({"resource-0": {"age_seconds": 0, "cpu_percent": value}}), encoding="utf-8")
            self.assertEqual(self.detail()["metrics"], {"state": "unavailable"})
        for broken in (b'{"private-marker":', b'{"a":1,"a":2}', b" " * (256 * 1024 + 1), None):
            if broken is None:
                metrics.unlink()
            else:
                metrics.write_bytes(broken)
            row = self.detail()
            self.assertEqual(row["relationships"], {"state": "absent"})
            self.assertEqual(row["diagnostics"], {"state": "stale"})
            self.assertEqual(row["metrics"], {"state": "unavailable"})
            self.assertEqual(row["network_policy"], {"state": "available", "egress": "restricted"})
        for lang, labels in (
            ("en", ("No observation recorded", "Observation is out of date", "Observation unavailable",
                    "Restrictions observed")),
            ("nl", ("Geen waarneming vastgelegd", "De waarneming is verouderd", "Waarneming niet beschikbaar",
                    "Beperkingen waargenomen")),
        ):
            _, _, body = request(self.app, f"/?resource=resource-0&lang={lang}", user="reader")
            for label in labels:
                self.assertIn(label, body)
            for hidden in ("private-marker", "Readiness was confirmed", "De gereedheid is bevestigd"):
                self.assertNotIn(hidden, body)

    def test_observers_are_not_read_for_lists_or_denied_requests(self):
        self.write({"resource-0": {"kind": "service"}})
        self.observe(metrics=(["cpu_percent"], {"resource-0": {"age_seconds": 0, "cpu_percent": 10}}))
        with patch.object(SyntheticObservationAdapter, "read", side_effect=AssertionError("unexpected adapter read")):
            for path in ("/", API):
                self.assertEqual(request(self.app, path, user="reader")[0], 200)
                self.assertEqual(request(self.app, f"{path}?resource=library-index", user="reader")[0], 404)
                self.assertEqual(request(self.app, f"{path}?resource=resource-1", user="reader")[0], 404)
                self.assertEqual(request(self.app, f"{path}?resource=resource-0", user="catalog-reader")[0], 403)
                self.assertEqual(request(self.app, f"{path}?resource=resource-0", user="reader", method="POST")[0], 405)

    def test_adapter_approvals_fail_closed_and_sources_cannot_leave_solution(self):
        self.write({"resource-0": {"kind": "service"}})
        self.observe(metrics=(["cpu_percent"], {}))
        grant = json.loads(self.config.read_text(encoding="utf-8"))["observations"]["metrics"]
        metrics = self.config.with_name(grant["source"])
        metrics.unlink()
        metrics.symlink_to(ROOT / "examples/library/resource-metrics.json")
        self.assertEqual(self.detail()["metrics"], {"state": "unavailable"})
        for changes in ({"adapter": "synthetic-network-policy"}, {"fields": []}, {"fields": ["cpu_percent"] * 2},
                        {"fields": ["credentials"]}, {"source": "../library/resource-metrics.json"},
                        {"source": str(ROOT / "examples/library/resource-metrics.json")}):
            with self.subTest(changes=changes):
                config = {**self.manifest, "observations": {"metrics": {**grant, **changes}}}
                self.config.write_text(json.dumps(config), encoding="utf-8")
                with self.assertRaises(ValueError):
                    create_app(self.config)

    def test_absence_truncation_and_source_failure_in_both_languages(self):
        self.write({"foreign": {"kind": "service"}})
        code, _, body = request(self.app, API, user="reader")
        self.assertEqual((code, json.loads(body)), (200, {"state": "absent", "resources": []}))
        code, _, body = request(self.app, f"{API}?resource=resource-0", user="reader")
        self.assertEqual((code, json.loads(body)), (404, {"state": "absent"}))
        self.write({key: {"kind": "service"} for key in self.ids})
        code, _, body = request(self.app, API, user="reader")
        self.assertEqual((code, json.loads(body)), (200, {"state": "truncated", "resources": [
            {"id": key, "kind": "service"} for key in self.ids[:20]]}))
        self.assertEqual(request(self.app, f"/?resource={self.ids[-1]}", user="reader")[0], 200)
        for lang, partial in (("en", "The list is incomplete"), ("nl", "De lijst is onvolledig")):
            self.assertIn(partial, request(self.app, f"/?lang={lang}", user="reader")[2])

        for broken in (None, b'{"private-marker": ', b'{"resource-0":{},"resource-0":{}}', b" " * (256 * 1024 + 1)):
            if broken is None:
                self.source.unlink()
            else:
                self.source.write_bytes(broken)
            for lang, list_error, detail_error in (("en", "Resource list unavailable", "Resource details unavailable"),
                                                  ("nl", "De lijst is niet beschikbaar", "Details zijn niet beschikbaar")):
                for query, error in ((f"?lang={lang}", list_error), (f"?lang={lang}&resource=resource-0", detail_error)):
                    status, _, body = request(self.app, f"/{query}", user="reader")
                    self.assertEqual(status, 503)
                    self.assertIn(error, body)
                    self.assertNotIn("private-marker", body)
                    status, _, body = request(self.app, f"{API}{query}", user="reader")
                    self.assertEqual((status, json.loads(body)), (503, {"state": "unavailable"}))
                    for path in ("/", API):
                        self.assertEqual(request(self.app, f"{path}{query}", user="other")[0], 403)
                self.assertEqual(request(self.app, f"{API}?lang={lang}&resource=foreign", user="reader")[0], 404)

    def test_only_read_routes_and_valid_selectors_can_reach_the_inventory(self):
        self.write({"resource-0": {"kind": "service"}})
        before = self.source.read_bytes()
        for path in ("/", API):
            for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD"):
                status, headers, _ = request(self.app, path, user="reader", method=method)
                self.assertEqual((status, headers["Allow"]), (405, "GET"))
            for query in ("resource=", "resource=resource-0&resource=resource-1", "resource=..%2Finventory.json",
                          "lang=nl&lang=en", "solution=elsewhere"):
                self.assertEqual(request(self.app, f"{path}?{query}", user="reader")[0], 400)
        self.assertEqual(self.source.read_bytes(), before)

    def test_rejects_unregistered_adapter_and_source_repointed_outside_scope(self):
        self.config.write_text(json.dumps({**self.manifest, "adapter": "remote"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            create_app(self.config)
        with tempfile.TemporaryDirectory() as external:
            target = Path(external) / "outside.json"
            target.write_text('{"resource-0":{"kind":"service"}}', encoding="utf-8")
            self.source.symlink_to(target)
            status, _, body = request(self.app, API, user="reader")
            self.assertEqual((status, json.loads(body)), (503, {"state": "unavailable"}))

    def test_launcher_help_and_invalid_config_in_both_languages(self):
        for lang, help_text, error_text in (("en", "Inspect read-only", "Cannot load"),
                                            ("nl", "Bekijk platformmiddelen", "Kan de configuratie")):
            env = dict(os.environ, RESOURCES_LANG=lang)
            command = [sys.executable, ROOT / "resources.py"]
            help_result = subprocess.run([*command, "--help"], env=env, text=True, capture_output=True, check=True)
            self.assertIn(help_text, help_result.stdout)
            error = subprocess.run([*command, self.config.parent / "missing.json", "--user", "reader"],
                                   env=env, text=True, capture_output=True)
            self.assertEqual(error.returncode, 2)
            self.assertIn(error_text, error.stderr)
