"""Cross-block acceptance for the service catalog & resources family (#21).

Drives the family's example acceptance path end to end - inspect a configured
service, its capacity and storage, then authorize an audited loopback transfer
- in two independent solutions (Alpha in English, Beta in Dutch) with distinct
directories, identities, scopes and grants, reusing the delivered blocks
without a second store. Every grant has a denial twin, and missing sources fail
closed rather than reading as empty/healthy. Loopback WSGI only: no network, no
virtual machine, no source platform account.

Run (default backend):
    python3 -m unittest discover -s tests -p test_catalog_resources_family.py
Run (Rust backend, judge unchanged):
    MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_catalog_resources_family.py
"""

import base64
import io
import json
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from wsgiref.util import setup_testing_defaults

import auditlog
import resources
import service_catalog
from auditlog import local_login

PASSWORD = "family-test-only"

# Two fully independent solutions: separate dirs, identities, scopes, grants,
# destinations and languages. Nothing is shared between them.
SOLUTIONS = {
    "alpha": {
        "lang": "en",
        "name": "Alpha",
        "reader": "alpha-reader",
        "opener": "alpha-opener",
        "auditor": "alpha-auditor",
        "outsider": "beta-reader",
        "service_id": "alpha-svc",
        "storage_id": "alpha-store",
        "service_name": "Alpha service",
        "destination": "http://127.0.0.1:18901/console",
        "health": "healthy",
        "health_word": "Healthy",
        "cpu": 42,
        "memory": 55,
    },
    "beta": {
        "lang": "nl",
        "name": "Beta",
        "reader": "beta-reader",
        "opener": "beta-opener",
        "auditor": "beta-auditor",
        "outsider": "alpha-reader",
        "service_id": "beta-svc",
        "storage_id": "beta-store",
        "service_name": "Beta-dienst",
        "destination": "http://127.0.0.1:18902/console",
        "health": "degraded",
        "health_word": "Verminderd beschikbaar",
        "cpu": 7,
        "memory": 9,
    },
}


class Token(HTMLParser):
    """Extract the hidden confirmation token from a review page."""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name") == "token":
            self.value = attrs["value"]


def resources_request(app, url="/", *, user=None, method="GET"):
    """Direct WSGI call for the read-only resources block (trusts REMOTE_USER)."""
    parts = urlsplit(url)
    env = {"PATH_INFO": parts.path, "QUERY_STRING": parts.query, "REQUEST_METHOD": method}
    setup_testing_defaults(env)
    env["wsgi.input"] = io.BytesIO()
    if user is not None:
        env["REMOTE_USER"] = user
    response = []
    body = b"".join(app(env, lambda status, headers: response.extend((int(status[:3]), dict(headers)))))
    return response[0], response[1], body.decode("utf-8")


def catalog_request(app, user, path="/", fields=None):
    """Gateway-wrapped WSGI call for the service catalog (Basic auth + verifier)."""
    route, _, query = path.partition("?")
    raw = urlencode(fields or {}).encode()
    env = {"REQUEST_METHOD": "GET" if fields is None else "POST", "PATH_INFO": route,
           "QUERY_STRING": query, "CONTENT_TYPE": "application/x-www-form-urlencoded",
           "CONTENT_LENGTH": str(len(raw)), "wsgi.input": io.BytesIO(raw)}
    if user:
        env["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(f"{user}:{PASSWORD}".encode()).decode()
    response = []
    body = b"".join(local_login(app, user or "unused", PASSWORD)(
        env, lambda s, h: response.extend([s, h]))).decode()
    return int(response[0][:3]), response[1], body


def audit_request(app, user, path="/api/events"):
    # The audit block is reached through the same loopback gateway as the
    # catalog (so it works identically on both backends: Python WSGI app or
    # spawned Rust addon behind local_login).
    route, _, query = path.partition("?")
    env = {"REQUEST_METHOD": "GET", "PATH_INFO": route, "QUERY_STRING": query,
           "wsgi.input": io.BytesIO()}
    if user:
        env["HTTP_AUTHORIZATION"] = "Basic " + base64.b64encode(f"{user}:{PASSWORD}".encode()).decode()
    response = []
    body = b"".join(local_login(app, user or "unused", PASSWORD)(
        env, lambda s, h: response.extend([s, h])))
    return int(response[0][:3]), body.decode("utf-8")


def build_solution(root: Path, spec) -> dict:
    """Write one independent solution directory and return its config paths."""
    root.mkdir(parents=True, exist_ok=True)
    svc, store = spec["service_id"], spec["storage_id"]
    # Shared observation source: the catalog reads service health from it; the
    # resources block reads it as the inventory. One store, two consumers.
    observations = {
        svc: {"kind": "service", "lifecycle": "active", "health": spec["health"]},
        store: {"kind": "storage", "lifecycle": "active"},
    }
    (root / "resource-observations.json").write_text(json.dumps(observations), encoding="utf-8")
    # Capacity observation (metrics): whole percentages, fresh in-scenario.
    (root / "resource-metrics.json").write_text(json.dumps({
        svc: {"age_seconds": 12, "cpu_percent": spec["cpu"], "memory_percent": spec["memory"]},
    }), encoding="utf-8")
    (root / "resources.json").write_text(json.dumps({
        "version": 1, "name": spec["name"], "readers": [spec["reader"]],
        "adapter": "synthetic-json", "inventory": "resource-observations.json",
        "resource_ids": [svc, store],
        "observations": {"metrics": {"adapter": "synthetic-metrics",
                                     "source": "resource-metrics.json",
                                     "fields": ["cpu_percent", "memory_percent"]}},
    }), encoding="utf-8")
    (root / "service-catalog.json").write_text(json.dumps({
        "version": 1, "name": spec["name"], "health": "resource-observations.json",
        "readers": [spec["reader"], spec["opener"]],
        "services": {svc: {"en": spec["service_name"], "nl": spec["service_name"],
                           "destination": spec["destination"], "openers": [spec["opener"]]}},
    }), encoding="utf-8")
    (root / "catalog-openings.json").write_text("[]", encoding="utf-8")
    (root / "catalog-audit.json").write_text(json.dumps({
        "version": 1, "name": spec["name"], "events": "catalog-openings.json",
        "readers": [spec["auditor"]],
    }), encoding="utf-8")
    return {
        "resources": root / "resources.json",
        "catalog": root / "service-catalog.json",
        "audit": root / "catalog-audit.json",
        "journal": root / "catalog-openings.json",
        "observations": root / "resource-observations.json",
    }


class FamilyAcceptancePath(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.paths = {}
        for key, spec in SOLUTIONS.items():
            self.paths[key] = build_solution(Path(self._tmp.name) / key, spec)

    def test_configured_service_capacity_storage_and_transfer_then_audit(self):
        for key, spec in SOLUTIONS.items():
            with self.subTest(solution=key):
                paths = self.paths[key]
                lang = spec["lang"]
                suffix = "" if lang == "en" else "?lang=nl"
                res = resources.create_app(paths["resources"])
                cat = service_catalog.create_app(paths["catalog"])

                # 1. Reader inspects the resource list: the configured service
                #    and the storage volume are both in scope, no source account.
                code, _, body = resources_request(res, f"/api/resources{suffix}", user=spec["reader"])
                self.assertEqual(code, 200)
                listed = {row["id"]: row["kind"] for row in json.loads(body)["resources"]}
                self.assertEqual(listed, {spec["service_id"]: "service", spec["storage_id"]: "storage"})

                # 2. Capacity: the service detail carries approved metrics.
                code, _, body = resources_request(
                    res, f"/api/resources?resource={spec['service_id']}{('&' + suffix[1:]) if suffix else ''}",
                    user=spec["reader"])
                self.assertEqual(code, 200)
                detail = json.loads(body)["resource"]
                self.assertEqual(detail["metrics"],
                                 {"state": "available", "cpu_percent": spec["cpu"], "memory_percent": spec["memory"]})
                self.assertEqual(detail["kind"], "service")

                # 3. Storage: the storage volume detail reports its lifecycle.
                code, _, body = resources_request(
                    res, f"/api/resources?resource={spec['storage_id']}", user=spec["reader"])
                self.assertEqual(code, 200)
                storage = json.loads(body)["resource"]
                self.assertEqual(storage["kind"], "storage")
                self.assertEqual(storage["lifecycle"], {"state": "available", "value": "active"})

                # 4. Configured service health on the catalog index (shared source).
                code, _, body = catalog_request(cat, spec["reader"], "/" + suffix)
                self.assertEqual(code, 200)
                self.assertIn(spec["service_name"], body)
                self.assertIn(spec["health_word"], body)
                self.assertIn(f'lang="{lang}"', body)
                # A plain reader is not an opener: no review control is offered.
                self.assertNotIn("/open/", body)

                # 5. Transfer: the opener reviews the exact destination, then
                #    authorizes the handoff with confirmation + fresh password.
                review = f"/open/{spec['service_id']}" + suffix
                code, _, page = catalog_request(cat, spec["opener"], review)
                self.assertEqual(code, 200)
                self.assertIn(spec["destination"], page)
                token = Token()
                token.feed(page)
                code, headers, _ = catalog_request(
                    cat, spec["opener"], review,
                    {"token": token.value, "confirm": "yes", "password": PASSWORD})
                self.assertEqual(code, 303)
                self.assertEqual(dict(headers)["Location"], spec["destination"])
                self.assertEqual(dict(headers)["Referrer-Policy"], "no-referrer")

                # 6. The transfer is auditable by a separate auditor identity;
                #    the journal records the open, never the password or URL.
                audit = auditlog.create_app(paths["audit"])
                code, body = audit_request(audit, spec["auditor"])
                self.assertEqual(code, 200)
                events = json.loads(body)
                self.assertEqual([(e["actor"], e["action"], e["outcome"]) for e in events],
                                 [(spec["opener"], "catalog.open:" + spec["service_id"], "success")])
                self.assertNotIn(PASSWORD, body)
                self.assertNotIn(spec["destination"], body)

    def test_denial_and_fail_closed_twins(self):
        for key, spec in SOLUTIONS.items():
            with self.subTest(solution=key):
                paths = self.paths[key]
                res = resources.create_app(paths["resources"])
                cat = service_catalog.create_app(paths["catalog"])

                # Cross-solution identity is denied on both blocks (403), and
                # missing identity is denied too.
                for wrong in (spec["outsider"], None):
                    self.assertEqual(resources_request(res, "/", user=wrong)[0], 403)
                    self.assertEqual(catalog_request(cat, wrong, "/")[0], 403 if wrong else 401)
                # A reader cannot review/open a service (opener-only).
                self.assertEqual(catalog_request(cat, spec["reader"], f"/open/{spec['service_id']}")[0], 403)
                # An auditor grant does not reach the catalog or resources.
                self.assertEqual(catalog_request(cat, spec["auditor"], "/")[0], 403)
                self.assertEqual(resources_request(res, "/", user=spec["auditor"])[0], 403)

                # Fail closed: a missing health/inventory source is unavailable
                # (503) / Unknown, never empty-as-healthy.
                paths["observations"].unlink()
                code, _, body = resources_request(res, "/api/resources", user=spec["reader"])
                self.assertEqual(code, 503)
                self.assertEqual(json.loads(body), {"state": "unavailable"})
                code, _, body = catalog_request(cat, spec["reader"], "/")
                self.assertEqual(code, 200)
                # English and Dutch both render "Unknown" for a missing observation.
                self.assertTrue("Unknown" in body or "Onbekend" in body)
                # The service is still listed (a missing observation is not an outage).
                self.assertIn(f"/open/{spec['service_id']}",
                              catalog_request(cat, spec["opener"], "/")[2])


if __name__ == "__main__":
    unittest.main()
