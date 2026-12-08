"""Addon isolation acceptance (gate G3): an addon failure or update never
takes down the core.

New behavior, new tests — the 21-test baseline and the audit suite stay
unmodified. Local loopback only: the process boundary is proven here; the
cluster shapes (uid separation, NetworkPolicy partition) are proven at G4.
The second addon is the contract-conformance probe (acceptance support);
the risks family joins this matrix at G2.

Run: python3 -m unittest discover -s tests -p test_addon_isolation.py
Requires: cargo build --workspace (rust/target/debug/{mn,mn-gateway,mn-probe}).
"""

import base64
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection

ROOT = Path(__file__).resolve().parents[1]
DEBUG = ROOT / "rust" / "target" / "debug"
CATALOGS = {lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
            for lang in ("en", "nl")}
# The family blocks merge their own catalog over the shared one, so their
# refusals use block-specific copy (not the audit `forbidden`).
RESOURCES_MSGS = {lang: json.loads((ROOT / "locales" / f"resources.{lang}.json").read_text(encoding="utf-8"))
                  for lang in ("en", "nl")}
CATALOG_MSGS = {lang: json.loads((ROOT / "locales" / f"catalog.{lang}.json").read_text(encoding="utf-8"))
                for lang in ("en", "nl")}
PASSWORD = "synthetic-only"
USERS = {"workshop-reader": PASSWORD, "catalog-reader": PASSWORD, "operator": PASSWORD}

FAST_TUNING = {
    "failure_threshold": 2,
    "open_ms": 400,
    "request_timeout_ms": 300,
    "readiness_window_ms": 1500,
    "rollback_ceiling": 2,
    "shutdown_grace_ms": 300,
}

# addon id -> (binary name, manifest path relative to rust/crates). The
# service-catalog/resources family (issue #21) joins the audit + probe matrix:
# each is its own bundle and process, so an addon failure never takes the core
# or a sibling down.
ADDON_BUNDLES = [
    ("audit", "mn", "addon-audit/addon.json"),
    ("probe", "mn-probe", "addon-probe/addon.json"),
    ("resources", "mn-resources", "addon-catalog-resources/addon-resources.json"),
    ("service-catalog", "mn-service-catalog",
     "addon-catalog-resources/addon-service-catalog.json"),
]

# Cmdline token unique to each spawned addon, used to find its pid. Audit runs
# as `mn audit serve …` (the block argument is the unique token); the family
# addons are their own binaries.
ADDON_PID_MARKER = {
    "audit": b"audit",
    "probe": b"mn-probe",
    "resources": b"mn-resources",
    "service-catalog": b"mn-service-catalog",
}


def gateway_binary():
    return Path(os.environ.get("MN_GATEWAY_BIN", DEBUG / "mn-gateway"))


def addon_binary(name):
    return Path(os.environ.get("MN_RUST_BIN", DEBUG / name))


def child_pids(parent):
    """Linux procfs: direct children of a pid (loopback acceptance only)."""
    pids = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            status = (entry / "status").read_text()
            match = re.search(r"^PPid:\s+(\d+)$", status, re.MULTILINE)
            if match and int(match.group(1)) == parent:
                pids.append(int(entry.name))
        except OSError:
            continue
    return pids


def addon_pid(core, addon):
    marker = ADDON_PID_MARKER[addon]
    for pid in child_pids(core.pid):
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes()
        except OSError:
            continue
        if marker in cmdline and b"serve" in cmdline:
            return pid
    return None


class Core:
    """A running mn-gateway with audit + probe bundles, driven over HTTP."""

    def __init__(self, tuning=None, audit_manifest=None):
        self.temp = tempfile.TemporaryDirectory(prefix="mn-isolation-")
        self.base = Path(self.temp.name)
        self.bundles = {}
        # addon id -> (binary, manifest path relative to rust/crates)
        for addon, binary, manifest_rel in ADDON_BUNDLES:
            bundle = self.base / f"bundle-{addon}"
            bundle.mkdir()
            (bundle / binary).symlink_to(addon_binary(binary))
            manifest = json.loads(
                (ROOT / "rust" / "crates" / manifest_rel).read_text())
            if addon == "audit" and audit_manifest is not None:
                manifest = audit_manifest
            (bundle / "addon.json").write_text(json.dumps(manifest, indent=2) + "\n")
            self.bundles[addon] = bundle
        self.workshop = self.base / "workshop"
        shutil.copytree(ROOT / "examples" / "workshop", self.workshop)
        self.library = self.base / "library"
        shutil.copytree(ROOT / "examples" / "library", self.library)
        self.probe_solution = self.base / "probe-solution"
        self.probe_solution.mkdir()
        (self.probe_solution / "solution.json").write_text(json.dumps({
            "version": 1, "name": "Probe", "events": "events.json",
            "readers": ["catalog-reader"]}))
        (self.probe_solution / "events.json").write_text("[]\n")
        self.ready_flag = self.base / "ready-flag"
        self.partition_flag = self.base / "partition-flag"
        self.core_config = self.base / "core.json"
        self.core_config.write_text(json.dumps({
            "version": 1,
            "users": list(USERS),
            "operators": ["operator"],
            "addons": [
                {"id": "audit", "bundle": str(self.bundles["audit"]),
                 "solution": str(self.workshop / "solution.json")},
                {"id": "probe", "bundle": str(self.bundles["probe"]),
                 "solution": str(self.probe_solution / "solution.json")},
                {"id": "resources", "bundle": str(self.bundles["resources"]),
                 "solution": str(self.workshop / "resources.json")},
                {"id": "service-catalog", "bundle": str(self.bundles["service-catalog"]),
                 "solution": str(self.library / "service-catalog.json")},
            ],
            "decisions": "state/decisions.json",
            "tuning": tuning or FAST_TUNING,
        }, indent=2) + "\n")
        env = dict(os.environ, MN_ROOT=str(ROOT),
                   MN_GATEWAY_CREDENTIALS=json.dumps(USERS),
                   MN_PROBE_READY_FILE=str(self.ready_flag),
                   MN_PROBE_PARTITION_FILE=str(self.partition_flag))
        env.pop("MN_BACKEND", None)
        self.stderr = open(self.base / "gateway.stderr", "w+")
        self.process = subprocess.Popen(
            [str(gateway_binary()), "serve", "--config", str(self.core_config), "--port", "0"],
            stdout=subprocess.PIPE, stderr=self.stderr, text=True, env=env)
        self.pid = self.process.pid
        self.port = self._wait_ready()

    def _wait_ready(self):
        prefix = CATALOGS["en"]["core_cli_ready"].split("{url}")[0]
        deadline = time.monotonic() + 20
        transcript = ""
        while time.monotonic() < deadline:
            line = self.process.stdout.readline()
            if not line:
                if self.process.poll() is not None:
                    self.stderr.seek(0)
                    raise RuntimeError(f"gateway exited early: {self.stderr.read()}")
                continue
            transcript += line
            match = re.search(re.escape(prefix) + r"(http://127\.0\.0\.1:\d+)", line)
            if match:
                from urllib.parse import urlsplit
                return urlsplit(match.group(1)).port
        raise RuntimeError(f"gateway not ready: {transcript!r}")

    def request(self, path, user=None, method="GET", extra=None, timeout=5):
        headers = dict(extra or {})
        if user is not None:
            token = base64.b64encode(f"{user}:{PASSWORD}".encode()).decode()
            headers["Authorization"] = "Basic " + token
        conn = HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            conn.request(method, path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read().decode(), {k.lower(): v for k, v in response.getheaders()}
        finally:
            conn.close()

    def admin(self, path, payload=None, user="operator"):
        body = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if body else {}
        token = base64.b64encode(f"{user}:{PASSWORD}".encode()).decode()
        headers["Authorization"] = "Basic " + token
        conn = HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            conn.request("POST" if body else "GET", path, body=body, headers=headers)
            response = conn.getresponse()
            body = response.read().decode()
            if "json" in response.getheader("Content-Type", ""):
                return response.status, json.loads(body or "{}")
            return response.status, body
        finally:
            conn.close()

    def status(self):
        code, value = self.admin("/admin/status")
        assert code == 200, value
        return {row["id"]: row for row in value["addons"]}

    def decisions(self):
        code, value = self.admin("/admin/decisions")
        assert code == 200, value
        return value

    def update_bundle(self, addon, version=None, manifest_edit=None):
        """Stage a new versioned bundle directory (the update mechanism)."""
        source = self.bundles[addon]
        manifest = json.loads((source / "addon.json").read_text())
        if version is not None:
            manifest["version"] = version
        if manifest_edit is not None:
            manifest_edit(manifest)
        staged = self.base / f"update-{addon}-{time.monotonic_ns()}"
        staged.mkdir()
        for entry in source.iterdir():
            if entry.name == "addon.json":
                continue
            (staged / entry.name).symlink_to(addon_binary(entry.name))
        (staged / "addon.json").write_text(json.dumps(manifest, indent=2) + "\n")
        return staged

    def assert_core_alive(self):
        code, body, _ = self.request("/healthz")
        assert (code, body) == (200, "ok\n"), (code, body)

    def close(self):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.stderr.close()
        if self.process.stdout:
            self.process.stdout.close()
        self.temp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class AddonIsolation(unittest.TestCase):
    def test_core_serves_both_addons_with_identity_and_grants(self):
        with Core() as core:
            core.assert_core_alive()
            status = core.status()
            self.assertEqual(status["audit"]["phase"], "ready")
            self.assertEqual(status["probe"]["phase"], "ready")
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 200)
            self.assertIn('<html lang="en">', body)
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["user"], "catalog-reader")
            # No identity: the gateway challenges; forged headers never pass.
            forged = {"X-Remote-User": "workshop-reader", "Remote-User": "workshop-reader"}
            code, _, headers = core.request("/a/audit/", extra=forged)
            self.assertEqual(code, 401)
            self.assertIn(CATALOGS["en"]["core_realm"], headers.get("www-authenticate", ""))
            code, body, _ = core.request("/a/audit/?lang=nl")
            self.assertEqual((code, body), (401, CATALOGS["nl"]["core_sign_in"]))
            # Grants stay the authorization truth in both directions.
            code, body, _ = core.request("/a/audit/", user="catalog-reader", extra=forged)
            self.assertEqual((code, body), (403, CATALOGS["en"]["forbidden"]))
            code, body, _ = core.request("/a/probe/api/echo", user="workshop-reader")
            self.assertEqual((code, body), (403, CATALOGS["en"]["forbidden"]))
            # Unknown mount: honest 404, never a fake empty page.
            code, body, _ = core.request("/a/missing/", user="workshop-reader")
            self.assertEqual((code, body), (404, CATALOGS["en"]["addon_unknown"]))
            # The admin surface is operator-only.
            code, value = core.admin("/admin/status", user="workshop-reader")
            self.assertEqual(code, 403)

    def test_kill_addon_mid_request_core_and_other_survive(self):
        with Core() as core:
            pid = addon_pid(core, "probe")
            self.assertIsNotNone(pid)
            # Hold a request in flight (partition seam), then kill -9 the addon.
            core.partition_flag.write_text("1")
            outcome = {}

            def inflight():
                outcome["result"] = core.request("/a/probe/api/echo", user="catalog-reader")

            thread = threading.Thread(target=inflight)
            thread.start()
            time.sleep(0.05)
            os.kill(pid, signal.SIGKILL)
            thread.join(timeout=10)
            self.assertEqual(outcome["result"][0], 503)
            core.partition_flag.unlink()
            core.assert_core_alive()
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 200)
            self.assertIn('<html lang="en">', body)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status = core.status()["probe"]
                if status["phase"] == "absent":
                    break
                time.sleep(0.05)
            self.assertEqual(status["phase"], "absent")
            self.assertIn("signal 9", status["absent_reason"])
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 503)
            expected = CATALOGS["en"]["addon_absent"].format(
                addon="Contract probe", reason=CATALOGS["en"]["reason_exited"])
            self.assertEqual(body, expected)
            kinds = [(row["addon"], row["kind"]) for row in core.decisions()]
            self.assertIn(("probe", "exit"), kinds)

    def test_core_serves_family_addons_with_identity_and_grants(self):
        # The service-catalog/resources family (#21) is hosted on the core like
        # any addon: identity from the gateway, grants from each solution, and
        # forged headers never pass.
        with Core() as core:
            status = core.status()
            self.assertEqual(status["resources"]["phase"], "ready")
            self.assertEqual(status["service-catalog"]["phase"], "ready")
            # resources: workshop-reader is granted, catalog-reader is not.
            code, body, _ = core.request("/a/resources/", user="workshop-reader")
            self.assertEqual(code, 200)
            self.assertIn('<html lang="en">', body)
            code, body, _ = core.request("/a/resources/api/resources", user="workshop-reader")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["state"], "available")
            code, body, _ = core.request("/a/resources/", user="catalog-reader")
            self.assertEqual((code, body), (403, RESOURCES_MSGS["en"]["forbidden"]))
            # service-catalog: catalog-reader is granted, workshop-reader is not.
            code, body, _ = core.request("/a/service-catalog/", user="catalog-reader")
            self.assertEqual(code, 200)
            self.assertIn("Library index", body)
            code, body, _ = core.request("/a/service-catalog/", user="workshop-reader")
            self.assertEqual((code, body), (403, CATALOG_MSGS["en"]["forbidden"]))
            # No identity: the gateway challenges; forged headers never pass.
            forged = {"X-Remote-User": "workshop-reader", "Remote-User": "workshop-reader"}
            code, _, headers = core.request("/a/resources/", extra=forged)
            self.assertEqual(code, 401)
            self.assertIn(CATALOGS["en"]["core_realm"], headers.get("www-authenticate", ""))
            code, body, _ = core.request("/a/resources/", user="workshop-reader", extra=forged)
            self.assertEqual(code, 200)
            # Unknown mount under a family addon id: honest 404, never a fake page.
            code, body, _ = core.request("/a/resources/missing", user="workshop-reader")
            self.assertEqual(code, 404)

    def test_kill_family_addon_isolates_from_core_and_siblings(self):
        with Core() as core:
            pid = addon_pid(core, "service-catalog")
            self.assertIsNotNone(pid)
            os.kill(pid, signal.SIGKILL)
            deadline = time.monotonic() + 5
            status = core.status()["service-catalog"]
            while time.monotonic() < deadline and status["phase"] != "absent":
                time.sleep(0.05)
                status = core.status()["service-catalog"]
            self.assertEqual(status["phase"], "absent")
            self.assertIn("signal 9", status["absent_reason"])
            # The dead addon is honestly absent...
            code, body, _ = core.request("/a/service-catalog/", user="catalog-reader")
            self.assertEqual(code, 503)
            self.assertEqual(body, CATALOGS["en"]["addon_absent"].format(
                addon="Service catalog", reason=CATALOGS["en"]["reason_exited"]))
            # ...while the core and every sibling keep serving.
            core.assert_core_alive()
            self.assertEqual(core.request("/a/resources/", user="workshop-reader")[0], 200)
            self.assertEqual(core.request("/a/audit/", user="workshop-reader")[0], 200)
            self.assertEqual(core.request("/a/probe/api/echo", user="catalog-reader")[0], 200)
            self.assertIn(("service-catalog", "exit"),
                          [(row["addon"], row["kind"]) for row in core.decisions()])

    def test_healthy_family_update_switches_version(self):
        with Core() as core:
            old_pid = addon_pid(core, "resources")
            staged = core.update_bundle("resources", version="0.2.0")
            code, value = core.admin("/admin/addons/resources/update", {"bundle": str(staged)})
            self.assertEqual((code, value), (200, {"version": "0.2.0"}))
            core.assert_core_alive()
            self.assertEqual(core.request("/a/resources/", user="workshop-reader")[0], 200)
            self.assertEqual(core.status()["resources"]["version"], "0.2.0")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and Path(f"/proc/{old_pid}").exists():
                time.sleep(0.05)
            self.assertFalse(Path(f"/proc/{old_pid}").exists())
            # The sibling family addon is untouched by the resources update.
            self.assertEqual(core.request("/a/service-catalog/", user="catalog-reader")[0], 200)

    def test_failed_readiness_update_rolls_back_and_records(self):
        with Core() as core:
            core.ready_flag.write_text("1")
            staged = core.update_bundle("probe", version="0.2.0")
            code, value = core.admin("/admin/addons/probe/update", {"bundle": str(staged)})
            self.assertEqual(code, 409, value)
            core.ready_flag.unlink()
            core.assert_core_alive()
            # The last-good version never stopped serving.
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["user"], "catalog-reader")
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 200)
            status = core.status()["probe"]
            self.assertEqual(status["version"], "0.1.0")
            self.assertEqual(status["phase"], "ready")
            self.assertEqual(status["failures"], 1)
            rows = [row for row in core.decisions()
                    if row["addon"] == "probe" and row["kind"] == "update"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["outcome"], "rolled-back")
            self.assertEqual(rows[0]["from"], "0.1.0")
            self.assertEqual(rows[0]["to"], "0.2.0")
            self.assertEqual(len(rows[0]["proposal"]), 64)

    def test_healthy_update_switches_and_retires_the_old_process(self):
        with Core() as core:
            old_pid = addon_pid(core, "audit")
            staged = core.update_bundle("audit", version="0.2.0")
            code, value = core.admin("/admin/addons/audit/update", {"bundle": str(staged)})
            self.assertEqual((code, value), (200, {"version": "0.2.0"}))
            core.assert_core_alive()
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 200)
            self.assertIn('<html lang="en">', body)
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 200)
            self.assertEqual(core.status()["audit"]["version"], "0.2.0")
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and Path(f"/proc/{old_pid}").exists():
                time.sleep(0.05)
            self.assertFalse(Path(f"/proc/{old_pid}").exists())
            rows = [row for row in core.decisions()
                    if row["addon"] == "audit" and row["kind"] == "update"]
            self.assertEqual(rows[-1]["outcome"], "succeeded")

    def test_partition_opens_breaker_then_half_open_recovers(self):
        with Core() as core:
            core.partition_flag.write_text("1")
            for _ in range(2):
                code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
                self.assertEqual(code, 503)
                self.assertIn(CATALOGS["en"]["reason_timeout"], body)
            # Breaker open: immediate honest absence, no dial, core untouched.
            start = time.monotonic()
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertLess(time.monotonic() - start, 0.2)
            self.assertEqual(code, 503)
            self.assertIn(CATALOGS["en"]["reason_breaker"], body)
            core.assert_core_alive()
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 200)
            # Partition heals: the half-open probe closes the breaker.
            core.partition_flag.unlink()
            time.sleep(0.5)
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["user"], "catalog-reader")

    def test_malformed_manifests_refused_before_bind_instance_unchanged(self):
        def bad_range(manifest):
            manifest["core_api"] = ">=99.0.0"

        def bad_storage(manifest):
            manifest["storage"] = ["../outside"]

        def bad_entry(manifest):
            manifest["entry"] = ["../../escape"]

        def bad_routes(manifest):
            manifest["routes"] = ["/a/other"]

        edits = [bad_range, bad_storage, bad_entry, bad_routes]
        with Core() as core:
            children = child_pids(core.pid)
            for edit in edits:
                staged = core.update_bundle("audit", version="0.2.0", manifest_edit=edit)
                code, value = core.admin("/admin/addons/audit/update", {"bundle": str(staged)})
                self.assertEqual(code, 409, value)
                code, body, _ = core.request("/a/audit/", user="workshop-reader")
                self.assertEqual(code, 200)
                self.assertIn('<html lang="en">', body)
                self.assertEqual(core.status()["audit"]["version"], "0.1.0")
            # Duplicate keys are refused at any depth (raw manifest text).
            staged = core.update_bundle("audit", version="0.2.0")
            raw = (staged / "addon.json").read_text()
            (staged / "addon.json").write_text(
                raw.replace('"id": "audit"', '"id": "audit", "id": "audit"'))
            code, value = core.admin("/admin/addons/audit/update", {"bundle": str(staged)})
            self.assertEqual(code, 409, value)
            self.assertEqual(child_pids(core.pid), children)
            core.assert_core_alive()
            refused = [row for row in core.decisions() if row["kind"] == "refused"]
            self.assertEqual(len(refused), len(edits) + 1)
            self.assertTrue(all(row["outcome"] == "refused" for row in refused))

    def test_startup_refuses_malformed_addon_and_serves_the_rest(self):
        manifest = json.loads(
            (ROOT / "rust" / "crates" / "addon-audit" / "addon.json").read_text())
        manifest["core_api"] = ">=99.0.0"
        with Core(audit_manifest=manifest) as core:
            core.assert_core_alive()
            status = core.status()
            self.assertEqual(status["audit"]["phase"], "absent")
            self.assertEqual(status["probe"]["phase"], "ready")
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 503)
            self.assertIn(CATALOGS["en"]["reason_refused"], body)
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 200)
            self.assertIn(("audit", "refused"),
                          [(row["addon"], row["kind"]) for row in core.decisions()])

    def test_ceiling_quarantines_updates_until_operator_releases(self):
        with Core() as core:
            core.ready_flag.write_text("1")
            for _ in range(2):
                staged = core.update_bundle("probe", version="0.2.0")
                code, value = core.admin("/admin/addons/probe/update", {"bundle": str(staged)})
                self.assertEqual(code, 409, value)
            status = core.status()["probe"]
            self.assertTrue(status["quarantined"])
            # Quarantine freezes the update path, not the healthy last-good.
            code, body, _ = core.request("/a/probe/api/echo", user="catalog-reader")
            self.assertEqual(code, 200)
            staged = core.update_bundle("probe", version="0.3.0")
            code, value = core.admin("/admin/addons/probe/update", {"bundle": str(staged)})
            self.assertEqual(code, 409, value)
            self.assertIn("quarantined", value["error"])
            core.assert_core_alive()
            code, body, _ = core.request("/a/audit/", user="workshop-reader")
            self.assertEqual(code, 200)
            self.assertIn(("probe", "quarantine"),
                          [(row["addon"], row["kind"]) for row in core.decisions()])
            # The human exit door, then a healthy update succeeds.
            code, value = core.admin("/admin/addons/probe/unquarantine", {})
            self.assertEqual(code, 200, value)
            core.ready_flag.unlink()
            staged = core.update_bundle("probe", version="0.2.0")
            code, value = core.admin("/admin/addons/probe/update", {"bundle": str(staged)})
            self.assertEqual((code, value), (200, {"version": "0.2.0"}))
            self.assertFalse(core.status()["probe"]["quarantined"])


if __name__ == "__main__":
    unittest.main()
