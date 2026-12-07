import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit
from wsgiref.util import setup_testing_defaults

from resources import create_app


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

    def test_examples_are_independent_and_only_granted_readers_see_each_solution(self):
        for example, reader, unrelated, own_id, other_id in (
            ("workshop", "workshop-reader", "catalog-reader", "workshop-queue", "library-index"),
            ("library", "catalog-reader", "workshop-reader", "library-index", "workshop-queue"),
        ):
            app = create_app(ROOT / "examples" / example / "resources.json")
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
                            self.assertNotIn("<dt>", body)

    def test_projection_and_field_level_observation_states(self):
        self.write({"foreign": {"kind": "service"}, "resource-0": {
            "kind": "service", "lifecycle": "active", "health": "degraded",
            "diagnostics": ["probe_failed", "probe_failed", "capacity_low", "restart_observed", "ready"],
            "configuration": {"internal_url": "private-marker", "password": "synthetic-marker"},
            "logs": "private-marker", "token": "synthetic-marker",
        }, "resource-1": {"kind": "storage", "health": "synthetic-marker", "diagnostics": ["private-marker"]},
            "resource-2": {"kind": "storage", "diagnostics": []}})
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
