"""Acceptance tests for the personal authentication-factor block (issue #107).

The block is Rust-native: served by the isolated ``mn-factors`` addon binary
(``rust/crates/addon-factors``) on the fixed addon contract. Synthetic
identities and loopback only; no live credential, external service or real
data is involved. Witnesses the issue's acceptance contract: verified
enrollment, fresh authentication for sensitive changes, last-required-factor
and cross-account protection, once-only recovery material, secret-free
auditing, and locally tested expired codes, revocation, denial, staleness and
unavailability, in English and Dutch.

Run (from the repository root, either backend selection):
    python3 -m unittest discover -s tests -p test_auth_factors.py
    MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auth_factors.py
Requires: cargo build --workspace (rust/target/debug/mn-factors).
"""

import base64
import errno
import hashlib
import hmac
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from html.parser import HTMLParser
from http.client import HTTPConnection
from pathlib import Path
from string import Formatter
from urllib.parse import urlencode, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get("MN_FACTORS_BIN", ROOT / "rust" / "target" / "debug" / "mn-factors"))
CATALOGS = {lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
            for lang in ("en", "nl")}
BLOCK_CATALOGS = {lang: json.loads((ROOT / "locales" / f"auth-factors.{lang}.json").read_text(encoding="utf-8"))
                  for lang in ("en", "nl")}
PASSWORD = "synthetic-only"
OWNER = "workshop-owner"
MEMBER = "workshop-member"
GUEST = "workshop-guest"
OUTSIDER = "workshop-outsider"


def readers(*names):
    return list(names or (OWNER, MEMBER, GUEST))


def config_payload(name="Workshop", readers_=None, required_strong=1, second_factor_required=False):
    return {
        "version": 1,
        "name": name,
        "factors": "auth-factors-state.json",
        "events": "auth-factors-events.json",
        "readers": readers_ or readers(),
        "policy": {"required_strong": required_strong,
                   "second_factor_required": second_factor_required},
    }


def account(passkeys=(), authenticator=None, second_factor=False, recovery=None,
            legacy_scoped=None, challenges=()):
    return {
        "passkeys": list(passkeys),
        "authenticator": authenticator or {"state": "none", "secret": None, "created": None},
        "second_factor": second_factor,
        "recovery": recovery or {"digests": [], "created": None},
        "legacy_scoped": legacy_scoped,
        "challenges": list(challenges),
    }


def seeded_passkey(key_id="aaaaaaaaaaaaaaaa", state="active", label="Seed key",
                   secret=None, created="2026-12-01T10:00:00Z", nonce=None, expires=None):
    passkey = {"id": key_id, "label": label, "state": state, "secret": secret,
               "created": created, "challenge": None}
    if state == "pending":
        passkey["secret"] = secret or "bb" * 20
        passkey["challenge"] = {"nonce": nonce or "cc" * 16, "expires": expires}
    elif state == "active":
        passkey["secret"] = secret or "bb" * 20
    return passkey


class Forms(HTMLParser):
    """Collect every form with its submitted defaults (member_access grammar)."""

    def __init__(self, page):
        super().__init__()
        self.forms = []
        self.current = None
        self.select = None
        self.feed(page)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "form":
            self.current = {}
            self.forms.append(self.current)
        elif self.current is None:
            return
        elif tag == "input":
            if attrs.get("type") == "checkbox":
                if "checked" in attrs:
                    self.current[attrs["name"]] = attrs.get("value", "on")
            else:
                self.current[attrs["name"]] = attrs.get("value", "")
        elif tag == "select":
            self.select = attrs["name"]
            self.current[self.select] = ""
        elif tag == "option" and self.select is not None:
            if "selected" in attrs or not self.current[self.select]:
                self.current[self.select] = attrs["value"]

    def handle_endtag(self, tag):
        if tag == "form":
            self.current = None
        elif tag == "select":
            self.select = None


def pick(page, action, **match):
    for form in Forms(page).forms:
        if form.get("action") == action and all(form.get(key) == value for key, value in match.items()):
            return dict(form)
    raise AssertionError(f"No {action} form matching {match}")


def passkey_response(secret_hex, nonce_hex):
    """The synthetic attestation: hex HMAC-SHA256(secret, nonce-as-text)."""
    return hmac.new(bytes.fromhex(secret_hex), nonce_hex.encode(), hashlib.sha256).hexdigest()


def totp_code(secret_hex, when=None, step=30, digits=6):
    counter = int((time.time() if when is None else when) // step)
    digest = hmac.new(bytes.fromhex(secret_hex), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** digits
    return f"{code:0{digits}d}"


class Server:
    """One running mn-factors parity launcher, driven over loopback HTTP."""

    def __init__(self, config, user, lang="en", time_offset=None):
        self.config = Path(config)
        self.user = user
        self.lang = lang
        env = dict(os.environ, MN_ROOT=str(ROOT), AUTH_FACTORS_LANG=lang)
        env.pop("MN_TIME_OFFSET", None)
        if time_offset is not None:
            env["MN_TIME_OFFSET"] = str(time_offset)
        command = [str(BIN), str(self.config), "--user", user, "--port", "0"]
        pid, master = pty.fork()
        if pid == 0:
            try:
                os.execve(command[0], command, env)
            finally:
                os._exit(127)
        self.pid = pid
        self.master = master
        self.transcript = bytearray()
        try:
            self.read_until(re.escape(CATALOGS[lang]["cli_password"].encode()))
            os.write(master, (PASSWORD + "\n").encode())
            prefix = BLOCK_CATALOGS[lang]["cli_ready"].split("{url}")[0].encode()
            self.read_until(re.escape(prefix) + rb"http://127\.0\.0\.1:\d+")
            match = re.search(re.escape(prefix) + rb"(http://127\.0\.0\.1:\d+\S*)",
                              bytes(self.transcript))
            self.port = urlsplit(match.group(1).decode()).port
        except BaseException:
            self.close()
            raise

    def read_until(self, pattern, timeout=15):
        deadline = time.monotonic() + timeout
        while not re.search(pattern, bytes(self.transcript)):
            if time.monotonic() > deadline:
                raise RuntimeError(f"timeout waiting for {pattern!r}: {bytes(self.transcript)!r}")
            if not select.select([self.master], [], [], 0.5)[0]:
                continue
            try:
                chunk = os.read(self.master, 8192)
            except OSError as error:
                if error.errno == errno.EIO:
                    raise RuntimeError(f"addon exited early: {bytes(self.transcript)!r}") from None
                raise
            if not chunk:
                raise RuntimeError(f"addon closed output: {bytes(self.transcript)!r}")
            self.transcript.extend(chunk)

    def request(self, path, method="GET", form=None, user=None, password=PASSWORD,
                authenticated=True, headers=None):
        sent = dict(headers or {})
        if authenticated:
            identity = f"{user or self.user}:{password}"
            sent["Authorization"] = "Basic " + base64.b64encode(identity.encode()).decode()
        body = None
        if form is not None:
            body = urlencode(form).encode()
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=sent)
            response = conn.getresponse()
            data = response.read().decode("utf-8")
            received = {}
            for name, value in response.getheaders():
                key = name.lower()
                received[key] = f"{received[key]}, {value}" if key in received else value
            return response.status, data, received
        finally:
            conn.close()

    def post(self, page, action, password=PASSWORD, confirm=True, **fields):
        form = pick(page, action)
        form.update(fields)
        if confirm and action in CONFIRM_ACTIONS:
            form["confirm"] = "yes"
        if action in SENSITIVE:
            form["password"] = password
        return self.request("/", "POST", form=form)

    def close(self):
        try:
            os.kill(self.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            try:
                done, _ = os.waitpid(self.pid, os.WNOHANG)
                if done:
                    break
            except ChildProcessError:
                break
            time.sleep(0.02)
        else:
            try:
                os.kill(self.pid, signal.SIGKILL)
                os.waitpid(self.pid, 0)
            except (ProcessLookupError, ChildProcessError):
                pass
        try:
            os.close(self.master)
        except OSError:
            pass


# Actions whose forms carry a confirmation checkbox; the sensitive subset
# additionally carries the fresh-authentication password.
CONFIRM_ACTIONS = {"passkey-enroll", "passkey-rename", "passkey-remove",
                   "authenticator-enroll", "authenticator-disable",
                   "second-factor-disable", "recovery-replace", "legacy-disable"}
SENSITIVE = {"passkey-remove", "authenticator-disable", "second-factor-disable",
             "recovery-replace", "challenge-complete", "legacy-disable"}


class SolutionCase(unittest.TestCase):
    """Base: one temporary solution directory with config, state and journal."""

    second_factor_required = False
    required_strong = 1

    def setUp(self):
        if not BIN.is_file():
            self.skipTest(f"{BIN} not built; run 'cargo build --workspace' in rust/")
        temp = tempfile.TemporaryDirectory(prefix="mn-factors-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.write_solution()

    def initial_state(self):
        return {}

    def initial_journal(self):
        return []

    def write_solution(self, accounts=None, config=None):
        (self.root / "auth-factors.json").write_text(
            json.dumps(config or config_payload(
                required_strong=self.required_strong,
                second_factor_required=self.second_factor_required)),
            encoding="utf-8")
        state = {"version": 1,
                 "accounts": self.initial_state() if accounts is None else accounts}
        (self.root / "auth-factors-state.json").write_text(json.dumps(state, indent=2) + "\n",
                                                           encoding="utf-8")
        (self.root / "auth-factors-events.json").write_text(
            json.dumps(self.initial_journal(), indent=2) + "\n", encoding="utf-8")

    @property
    def config(self):
        return self.root / "auth-factors.json"

    @property
    def state_file(self):
        return self.root / "auth-factors-state.json"

    @property
    def journal_file(self):
        return self.root / "auth-factors-events.json"

    def state(self):
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def journal(self):
        return json.loads(self.journal_file.read_text(encoding="utf-8"))

    def serve(self, user=OWNER, lang="en", time_offset=None):
        server = Server(self.config, user, lang=lang, time_offset=time_offset)
        self.addCleanup(server.close)
        return server

    def actions(self, journal=None):
        return [(event["action"], event["outcome"]) for event in (journal or self.journal())]


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class GatewayAndRoutes(SolutionCase):
    def test_identity_and_route_discipline(self):
        server = self.serve()
        status, page, headers = server.request("/")
        self.assertEqual(status, 200)
        self.assertIn('<html lang="en">', page)
        self.assertIn(BLOCK_CATALOGS["en"]["heading"], page)
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertIn("default-src 'none'", headers["content-security-policy"])

        # No credentials: the loopback gateway challenges, in the block realm.
        status, body, headers = server.request("/", authenticated=False)
        self.assertEqual(status, 401)
        self.assertIn(BLOCK_CATALOGS["en"]["realm"], headers["www-authenticate"])
        self.assertEqual(body, BLOCK_CATALOGS["en"]["sign_in"])
        status, _, headers = server.request("/?lang=nl", authenticated=False)
        self.assertEqual(status, 401)
        self.assertIn(BLOCK_CATALOGS["nl"]["realm"], headers["www-authenticate"])

        # A reader outside the solution's readers list is refused.
        outsider = self.serve(user=OUTSIDER)
        status, body, _ = outsider.request("/")
        self.assertEqual(status, 403)
        self.assertEqual(body, BLOCK_CATALOGS["en"]["forbidden"])

        # Browser-supplied identity headers never participate.
        status, body, _ = server.request("/api/factors", headers={"X-Remote-User": MEMBER,
                                                                  "Remote-User": MEMBER})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["account"], OWNER)

        # Method and route discipline.
        status, _, headers = server.request("/", method="PUT")
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "GET, POST")
        status, _, headers = server.request("/api/factors", method="POST", form={})
        self.assertEqual(status, 405)
        self.assertEqual(headers["allow"], "GET")
        status, body, _ = server.request("/elsewhere")
        self.assertEqual(status, 404)
        self.assertEqual(body, BLOCK_CATALOGS["en"]["not_found"])
        status, _, _ = server.request("/?lang=de")
        self.assertEqual(status, 400)
        status, _, _ = server.request("/?lang=en&extra=1")
        self.assertEqual(status, 400)

    def test_dutch_round_trip(self):
        server = self.serve()
        status, english, _ = server.request("/")
        self.assertEqual(status, 200)
        switch = re.search(r'<a href="([^"]+)" lang="nl" hreflang="nl">([^<]+)</a>', english)
        self.assertIsNotNone(switch)
        self.assertEqual(switch.group(2), CATALOGS["nl"]["language_name"])
        status, page, _ = server.request(switch.group(1))
        self.assertEqual(status, 200)
        self.assertIn('<html lang="nl">', page)
        self.assertIn(BLOCK_CATALOGS["nl"]["heading"], page)
        back = re.search(r'<a href="([^"]+)" lang="en" hreflang="en">([^<]+)</a>', page)
        self.assertIsNotNone(back)
        self.assertEqual(back.group(2), CATALOGS["en"]["language_name"])
        status, returned, _ = server.request(back.group(1))
        self.assertEqual(status, 200)
        self.assertIn('<html lang="en">', returned)
        self.assertEqual(returned, english)
        # The Dutch events page keeps the language across the switch.
        status, page, _ = server.request("/events?lang=nl")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["nl"]["events_heading"], page)
        self.assertIn('href="/events" lang="en"', page)


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class PasskeyLifecycle(SolutionCase):
    def test_enroll_verify_rename_remove_with_once_only_secret(self):
        server = self.serve()
        status, page, _ = server.request("/")
        self.assertEqual(status, 200)

        # Verified enrollment: the pending credential counts for nothing yet.
        status, page, _ = server.post(page, "passkey-enroll", label="Laptop key")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_passkey_enroll"], page)
        credential = re.search(
            r"Credential identifier</strong> <code>([0-9a-f]{16})</code>.*?"
            r"Secret</strong> <code>([0-9a-f]{40})</code>.*?"
            r"Challenge nonce</strong> <code>([0-9a-f]{32})</code>", page, re.S)
        self.assertIsNotNone(credential, page[:2000])
        key_id, secret, nonce = credential.groups()
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["passkeys"], [{"id": key_id, "label": "Laptop key",
                                            "state": "pending",
                                            "created": api["passkeys"][0]["created"]}])

        # The secret and nonce are shown exactly once.
        status, page, _ = server.request("/")
        self.assertNotIn(secret, page)
        self.assertNotIn(nonce, page)

        # A wrong attestation response is refused and audited without secrets.
        verify = pick(page, "passkey-verify", passkey=key_id)
        verify["response"] = "00" * 32
        status, refused, _ = server.request("/", "POST", form=verify)
        self.assertEqual(status, 400)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_invalid_response"], refused)
        self.assertIn(("auth_factors.passkey_verify", "failed"), self.actions())

        # The right response activates the factor.
        page = refused
        verify = pick(page, "passkey-verify", passkey=key_id)
        verify["response"] = passkey_response(secret, nonce)
        status, page, _ = server.request("/", "POST", form=verify)
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_passkey_verify"], page)
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["passkeys"][0]["state"], "active")

        # Rename keeps the factor active.
        status, page, _ = server.post(page, "passkey-rename", passkey=key_id, label="Desk key")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_passkey_rename"], page)
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["passkeys"][0]["label"], "Desk key")

        # The only active strong factor cannot be removed.
        status, page, _ = server.post(page, "passkey-remove", passkey=key_id)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_last_required_factor"], page)
        self.assertIn(("auth_factors.passkey_remove", "failed"), self.actions())
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["passkeys"][0]["state"], "active")

        # A second active factor lifts the guard; removal revokes and forgets
        # the verification material.
        self.seed_active_authenticator()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "passkey-remove", passkey=key_id)
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_passkey_remove"], page)
        api = json.loads(server.request("/api/factors")[1])
        revoked = [entry for entry in api["passkeys"] if entry["id"] == key_id]
        self.assertEqual(revoked[0]["state"], "revoked")
        state = self.state()
        stored = state["accounts"][OWNER]["passkeys"][0]
        self.assertIsNone(stored["secret"])
        self.assertIsNone(stored["challenge"])

        # Removing twice is refused.
        form = dict(pick(page, "challenge-start"))
        form.update({"action": "passkey-remove", "passkey": key_id,
                     "confirm": "yes", "password": PASSWORD})
        status, page, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_already_done"], page)

        # No secret material ever reached the journal.
        raw = self.journal_file.read_text(encoding="utf-8")
        self.assertNotIn(secret, raw)
        self.assertNotIn(nonce, raw)
        self.assertIn(("auth_factors.passkey_remove", "success"), self.actions())

    def seed_active_authenticator(self):
        state = self.state()
        state["accounts"].setdefault(OWNER, account())
        state["accounts"][OWNER]["authenticator"] = {
            "state": "active", "secret": "dd" * 20, "created": "2026-12-02T09:00:00Z"}
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    def test_expired_attestation_revokes_the_pending_credential(self):
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "passkey-enroll", label="Slow key")
        credential = re.search(
            r"Credential identifier</strong> <code>([0-9a-f]{16})</code>.*?"
            r"Secret</strong> <code>([0-9a-f]{40})</code>.*?"
            r"Challenge nonce</strong> <code>([0-9a-f]{32})</code>", page, re.S)
        key_id, secret, nonce = credential.groups()

        # Walk past the nonce window with the debug clock seam.
        late = self.serve(time_offset=130)
        status, page, _ = late.request("/")
        self.assertIn(BLOCK_CATALOGS["en"]["fail_expired"], page)
        self.assertNotIn("passkey-verify", page)
        form = dict(pick(page, "challenge-start"))
        form.update({"action": "passkey-verify", "passkey": key_id,
                     "response": passkey_response(secret, nonce)})
        status, page, _ = late.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_expired"], page)
        api = json.loads(late.request("/api/factors")[1])
        self.assertEqual(api["passkeys"][0]["state"], "revoked")
        self.assertIn(("auth_factors.passkey_verify", "failed"), self.actions())

    def test_labels_are_validated(self):
        server = self.serve()
        status, page, _ = server.request("/")
        for label in ["", "   ", "x" * 65]:
            form = pick(page, "passkey-enroll")
            form.update({"label": label, "confirm": "yes"})
            status, body, _ = server.request("/", "POST", form=form)
            self.assertEqual(status, 400, label)
        self.assertEqual(self.journal(), [])


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class AuthenticatorLifecycle(SolutionCase):
    def test_totp_enrollment_window_and_disable(self):
        server = self.serve()
        status, page, _ = server.request("/")

        status, page, _ = server.post(page, "authenticator-enroll")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_authenticator_enroll"], page)
        shown = re.search(r"Secret</strong> <code>([A-Z2-7=]+)</code>", page)
        self.assertIsNotNone(shown)
        secret_b32 = shown.group(1)
        secret_hex = base64.b32decode(secret_b32).hex()
        self.assertEqual(self.state()["accounts"][OWNER]["authenticator"]["secret"], secret_hex)

        # The base32 secret is shown exactly once.
        status, page, _ = server.request("/")
        self.assertNotIn(secret_b32, page)

        # An expired code (two steps in the past) is refused and audited.
        stale = totp_code(secret_hex, time.time() - 120)
        current = totp_code(secret_hex)
        if stale != current:
            verify = pick(page, "authenticator-verify")
            verify["code"] = stale
            status, page, _ = server.request("/", "POST", form=verify)
            self.assertEqual(status, 400)
            self.assertIn(BLOCK_CATALOGS["en"]["fail_wrong_code"], page)
            self.assertIn(("auth_factors.authenticator_verify", "failed"), self.actions())

        # A current code completes verified enrollment.
        verify = pick(page, "authenticator-verify")
        verify["code"] = totp_code(secret_hex)
        status, page, _ = server.request("/", "POST", form=verify)
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_authenticator_verify"], page)
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["authenticator"]["state"], "active")
        self.assertIsNotNone(api["authenticator"]["created"])
        self.assertNotIn(secret_b32, self.journal_file.read_text(encoding="utf-8"))

        # Re-enrollment while active is refused (the active view no longer
        # offers the enroll form; a hand-built submission is refused too).
        form = dict(pick(page, "challenge-start"))
        form.update({"action": "authenticator-enroll", "confirm": "yes"})
        status, page, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_already_done"], page)

        # The last required factor cannot be disabled; a second one frees it.
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "authenticator-disable")
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_last_required_factor"], page)

        state = self.state()
        state["accounts"][OWNER]["passkeys"] = [seeded_passkey()]
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "authenticator-disable")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_authenticator_disable"], page)
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["authenticator"]["state"], "disabled")
        self.assertEqual(self.state()["accounts"][OWNER]["authenticator"]["secret"], None)
        self.assertIn(("auth_factors.authenticator_disable", "success"), self.actions())


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class SecondFactorPolicy(SolutionCase):
    def test_enable_requires_an_active_strong_factor(self):
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "second-factor-enable")
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_no_active_factor"], page)
        self.assertIn(("auth_factors.second_factor_enable", "failed"), self.actions())

        state = self.state()
        state["accounts"][OWNER]["passkeys"] = [seeded_passkey()]
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "second-factor-enable")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(server.request("/api/factors")[1])["second_factor"])
        form = dict(pick(page, "challenge-start"))
        form["action"] = "second-factor-enable"
        status, page, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_already_done"], page)


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class SecondFactorRequired(SolutionCase):
    second_factor_required = True

    def test_disable_is_refused_under_the_approved_policy(self):
        state = self.state()
        state["accounts"][OWNER] = account(passkeys=[seeded_passkey()], second_factor=True)
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "second-factor-disable")
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_policy_required"], page)
        self.assertIn(("auth_factors.second_factor_disable", "failed"), self.actions())
        self.assertTrue(json.loads(server.request("/api/factors")[1])["second_factor"])


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class RecoveryCodes(SolutionCase):
    def test_codes_are_shown_once_and_never_stored(self):
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "recovery-replace")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_recovery_replace"], page)
        self.assertIn(BLOCK_CATALOGS["en"]["once_warning"], page)
        codes = re.findall(r"<li><code>([0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4})</code></li>", page)
        self.assertEqual(len(codes), 8)
        self.assertEqual(len(set(codes)), 8)

        # Stored: eight digests, never the codes themselves.
        stored = self.state()["accounts"][OWNER]["recovery"]
        self.assertEqual(len(stored["digests"]), 8)
        self.assertEqual(sorted(stored["digests"]),
                         sorted(hashlib.sha256(code.encode()).hexdigest() for code in codes))
        raw_state = self.state_file.read_text(encoding="utf-8")
        raw_journal = self.journal_file.read_text(encoding="utf-8")
        for code in codes:
            self.assertNotIn(code, raw_state)
            self.assertNotIn(code, raw_journal)

        # The codes never reappear on any later page or API response.
        for path in ("/", "/events", "/api/factors", "/api/events"):
            status, body, _ = server.request(path)
            self.assertEqual(status, 200)
            for code in codes:
                self.assertNotIn(code, body)
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["recovery"]["count"], 8)

        # Replacement invalidates the previous material.
        status, page, _ = server.post(page, "recovery-replace")
        self.assertEqual(status, 200)
        replaced = re.findall(r"<li><code>([0-9a-f-]{19})</code></li>", page)
        self.assertEqual(len(replaced), 8)
        self.assertFalse(set(replaced) & set(codes))
        stored = self.state()["accounts"][OWNER]["recovery"]
        self.assertFalse(set(stored["digests"]) &
                         {hashlib.sha256(code.encode()).hexdigest() for code in codes})

    def test_replacement_demands_confirmation_and_fresh_authentication(self):
        server = self.serve()
        status, page, _ = server.request("/")
        form = pick(page, "recovery-replace")

        # A form without the confirmation field is refused as malformed;
        # an unchecked confirmation is refused before any state is touched.
        without_confirm = dict(form, password=PASSWORD)
        status, body, _ = server.request("/", "POST", form=without_confirm)
        self.assertEqual(status, 400)
        self.assertIn(BLOCK_CATALOGS["en"]["invalid_form"], body)
        unconfirmed = dict(form, confirm="no", password=PASSWORD)
        status, body, _ = server.request("/", "POST", form=unconfirmed)
        self.assertEqual(status, 403)
        self.assertIn(BLOCK_CATALOGS["en"]["confirm_required"], body)
        self.assertEqual(self.journal(), [])

        # A wrong password is refused and audited.
        status, body, _ = server.post(page, "recovery-replace", password="wrong-password")
        self.assertEqual(status, 403)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_auth_required"], body)
        self.assertIn(("auth_factors.recovery_replace", "failed"), self.actions())
        self.assertEqual(self.state()["accounts"].get(OWNER, {}).get("recovery", {}).get("digests", []), [])

        # The password is the gateway credential, checked constant-time.
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "recovery-replace")
        self.assertEqual(status, 200)
        self.assertIn(("auth_factors.recovery_replace", "success"), self.actions())


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class FreshChallenges(SolutionCase):
    def test_challenge_completion_expiry_and_replay(self):
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "challenge-start")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_challenge_start"], page)
        challenge_id = re.search(r"Challenge</strong> <code>([0-9a-f]{16})</code>", page).group(1)

        # Complete with the fresh-authentication password.
        status, page, _ = server.post(page, "challenge-complete", challenge=challenge_id)
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_challenge_complete"], page)
        self.assertIn(("auth_factors.challenge_complete", "success"), self.actions())

        # A used challenge cannot be replayed.
        status, page, _ = server.request("/")
        self.assertNotIn(challenge_id, page)  # collected: no open challenges
        form = dict(pick(page, "challenge-start"))
        form.update({"action": "challenge-complete", "challenge": challenge_id,
                     "password": PASSWORD})
        status, body, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_unknown_target"], body)

        # An unknown challenge is refused.
        form["challenge"] = "ffffffffffffffff"
        status, body, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(("auth_factors.challenge_complete", "failed"), self.actions())

    def test_expired_challenge_is_refused(self):
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "challenge-start")
        challenge_id = re.search(r"Challenge</strong> <code>([0-9a-f]{16})</code>", page).group(1)

        late = self.serve(time_offset=130)
        status, page, _ = late.request("/")
        self.assertIn(BLOCK_CATALOGS["en"]["no_challenges"], page)
        form = dict(pick(page, "challenge-start"))
        form.update({"action": "challenge-complete", "challenge": challenge_id,
                     "password": PASSWORD})
        status, body, _ = late.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_expired"], body)
        events = self.journal()
        self.assertIn(("auth_factors.challenge_complete", "failed"), self.actions(events))
        self.assertEqual(events[-1]["data"], {"reason": "expired"})
        # The expired challenge is collected out of the state.
        self.assertEqual(self.state()["accounts"][OWNER]["challenges"], [])

    def test_wrong_password_fails_closed(self):
        server = self.serve()
        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "challenge-start")
        challenge_id = re.search(r"Challenge</strong> <code>([0-9a-f]{16})</code>", page).group(1)
        status, body, _ = server.post(page, "challenge-complete", challenge=challenge_id,
                                      password="not-the-password")
        self.assertEqual(status, 403)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_auth_required"], body)
        self.assertIn(("auth_factors.challenge_complete", "failed"), self.actions())
        # The challenge stays open for a genuine retry.
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual([entry["id"] for entry in api["challenges"]], [challenge_id])


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class CrossAccountAndSessions(SolutionCase):
    def initial_state(self):
        return {
            OWNER: account(passkeys=[seeded_passkey(key_id="1111111111111111",
                                                    secret="ee" * 20)]),
            MEMBER: account(passkeys=[seeded_passkey(key_id="2222222222222222",
                                                     secret="ff" * 20)]),
        }

    def initial_journal(self):
        return [{"time": "2026-12-01T10:00:00Z", "actor": MEMBER,
                 "action": "auth_factors.passkey_enroll", "outcome": "success",
                 "target": "2222222222222222", "data": {}}]

    def test_cross_account_changes_are_refused_and_audited(self):
        server = self.serve()
        status, page, _ = server.request("/")
        form = pick(page, "passkey-remove", passkey="1111111111111111")
        form.update({"account": MEMBER, "confirm": "yes", "password": PASSWORD})
        status, body, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 403)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_cross_account"], body)
        events = self.journal()
        self.assertEqual(events[-1]["action"], "auth_factors.cross_account")
        self.assertEqual(events[-1]["outcome"], "failed")
        self.assertEqual(events[-1]["actor"], OWNER)
        self.assertEqual(events[-1]["target"], MEMBER)
        # The other account's factor is untouched.
        state = self.state()
        self.assertEqual(state["accounts"][MEMBER]["passkeys"][0]["state"], "active")
        self.assertEqual(state["accounts"][OWNER]["passkeys"][0]["state"], "active")

    def test_personal_events_and_api_are_scoped_to_the_account(self):
        server = self.serve()
        status, body, _ = server.request("/api/events")
        events = json.loads(body)
        self.assertEqual(events, [])  # the member's event is not the owner's
        for event in events:
            self.assertEqual(sorted(event), ["action", "actor", "outcome", "target", "time"])

        member_server = self.serve(user=MEMBER)
        status, body, _ = member_server.request("/api/events")
        events = json.loads(body)
        self.assertEqual([(event["actor"], event["action"]) for event in events],
                         [(MEMBER, "auth_factors.passkey_enroll")])
        self.assertEqual(sorted(events[0]), ["action", "actor", "outcome", "target", "time"])
        api = json.loads(member_server.request("/api/factors")[1])
        self.assertEqual(api["account"], MEMBER)
        self.assertEqual(sorted(api), ["account", "authenticator", "challenges", "legacy_scoped",
                                       "passkeys", "recovery", "second_factor"])
        self.assertEqual(sorted(api["passkeys"][0]), ["created", "id", "label", "state"])
        self.assertEqual([entry["id"] for entry in api["passkeys"]], ["2222222222222222"])

        # The events page shows the account's own history only.
        status, page, _ = member_server.request("/events")
        self.assertEqual(status, 200)
        self.assertIn("auth_factors.passkey_enroll", page)
        status, page, _ = server.request("/events")
        self.assertIn(BLOCK_CATALOGS["en"]["no_events"], page)

    def test_csrf_tokens_are_bound_to_user_and_revision(self):
        owner_server = self.serve()
        member_server = self.serve(user=MEMBER)
        _, owner_page, _ = owner_server.request("/")
        _, member_page, _ = member_server.request("/")
        owner_form = pick(owner_page, "challenge-start")
        member_form = pick(member_page, "challenge-start")
        self.assertEqual(owner_form["revision"], member_form["revision"])
        self.assertNotEqual(owner_form["csrf"], member_form["csrf"])

        # The owner's token does not authorize the member's session.
        stolen = dict(member_form, csrf=owner_form["csrf"])
        status, body, _ = member_server.request("/", "POST", form=stolen)
        self.assertEqual(status, 403)
        self.assertIn(BLOCK_CATALOGS["en"]["invalid_csrf"], body)

        # A tampered token is refused.
        tampered = dict(member_form, csrf="ab" * 32)
        status, body, _ = member_server.request("/", "POST", form=tampered)
        self.assertEqual(status, 403)

        # A stale revision is refused with a conflict.
        state = self.state()
        state["accounts"][MEMBER]["passkeys"][0]["label"] = "Changed elsewhere"
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        status, body, _ = member_server.request("/", "POST", form=member_form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["stale_form"], body)

    def test_form_discipline(self):
        server = self.serve()
        status, page, _ = server.request("/")
        good = pick(page, "challenge-start")

        # Unknown action, extra fields, missing fields and duplicate fields
        # are all one refusal class.
        for bad in [
            dict(good, action="self-destruct"),
            dict(good, extra="1"),
            {key: value for key, value in good.items() if key != "revision"},
        ]:
            status, body, _ = server.request("/", "POST", form=bad)
            self.assertEqual(status, 400, bad)
            self.assertIn(BLOCK_CATALOGS["en"]["invalid_form"], body)
        # A non-form body is refused.
        status, _, _ = server.request("/", "POST", form=None,
                                      headers={"Content-Type": "text/plain"})
        self.assertEqual(status, 400)


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class LegacyScopedAuthenticator(SolutionCase):
    def test_disable_once_with_confirmation_and_fresh_authentication(self):
        state = {"version": 1, "accounts": {OWNER: account(
            passkeys=[seeded_passkey()],
            legacy_scoped={"enabled": True, "scope": "workshop"})}}
        self.state_file.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        server = self.serve()
        status, page, _ = server.request("/")
        self.assertIn("workshop", page)

        status, page, _ = server.post(page, "legacy-disable", password="wrong")
        self.assertEqual(status, 403)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_auth_required"], page)
        self.assertTrue(self.state()["accounts"][OWNER]["legacy_scoped"]["enabled"])

        status, page, _ = server.request("/")
        status, page, _ = server.post(page, "legacy-disable")
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["done_legacy_disable"], page)
        api = json.loads(server.request("/api/factors")[1])
        self.assertEqual(api["legacy_scoped"], {"enabled": False, "scope": "workshop"})
        self.assertIn(("auth_factors.legacy_disable", "success"), self.actions())

        form = dict(pick(page, "challenge-start"))
        form.update({"action": "legacy-disable", "confirm": "yes", "password": PASSWORD})
        status, page, _ = server.request("/", "POST", form=form)
        self.assertEqual(status, 409)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_already_done"], page)

    def test_account_without_legacy_credential(self):
        server = self.serve()
        status, page, _ = server.request("/")
        self.assertIn(BLOCK_CATALOGS["en"]["legacy_none"], page)
        self.assertNotIn("legacy-disable", page)


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class UnavailableStorage(SolutionCase):
    def test_missing_or_invalid_storage_is_a_503_for_authorized_readers(self):
        server = self.serve()
        self.assertEqual(server.request("/")[0], 200)

        self.state_file.unlink()
        for path in ("/", "/events", "/api/factors", "/api/events"):
            status, body, _ = server.request(path)
            self.assertEqual(status, 503, path)
            self.assertEqual(body, BLOCK_CATALOGS["en"]["unavailable"])

        self.write_solution()
        self.assertEqual(server.request("/")[0], 200)
        self.state_file.write_text("{not json", encoding="utf-8")
        self.assertEqual(server.request("/")[0], 503)

        self.write_solution()
        self.journal_file.write_text('[{"time": "nope"}]', encoding="utf-8")
        self.assertEqual(server.request("/")[0], 503)
        self.assertEqual(server.request("/events")[0], 503)

        # A POST against broken storage is refused too, and writes nothing.
        self.write_solution()
        status, page, _ = server.request("/")
        self.state_file.write_text("{broken", encoding="utf-8")
        status, body, _ = server.post(page, "challenge-start")
        self.assertEqual(status, 503)

    def test_invalid_configuration_refuses_to_start(self):
        broken = dict(config_payload())
        broken["policy"] = {"required_strong": 0, "second_factor_required": False}
        (self.root / "broken.json").write_text(json.dumps(broken), encoding="utf-8")
        result = subprocess.run(
            [str(BIN), str(self.root / "broken.json"), "--user", OWNER, "--port", "0"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
            env={**os.environ, "MN_ROOT": str(ROOT), "MN_VALIDATE_ONLY": "1"})
        self.assertEqual(result.returncode, 2)
        self.assertIn("version 1", result.stderr)

        valid = subprocess.run(
            [str(BIN), str(self.config), "--user", OWNER, "--port", "0"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
            env={**os.environ, "MN_ROOT": str(ROOT), "MN_VALIDATE_ONLY": "1"})
        self.assertEqual(valid.returncode, 0, valid.stderr)


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class CommandLineSurface(SolutionCase):
    def run_cli(self, *args, lang=None, env_extra=None):
        env = dict(os.environ, MN_ROOT=str(ROOT))
        env.pop("AUTH_FACTORS_LANG", None)
        if lang:
            env["AUTH_FACTORS_LANG"] = lang
        env.update(env_extra or {})
        return subprocess.run([str(BIN), *args], stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=15, env=env,
                              start_new_session=True)

    def test_help_languages_and_argument_errors(self):
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.rstrip("\n"), BLOCK_CATALOGS["en"]["cli_help"].rstrip("\n"))
        result = self.run_cli("--help", lang="nl")
        self.assertEqual(result.stdout.rstrip("\n"), BLOCK_CATALOGS["nl"]["cli_help"].rstrip("\n"))

        result = self.run_cli(lang="de")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr.rstrip("\n"),
                         f"{BLOCK_CATALOGS['en']['cli_language']}\n{BLOCK_CATALOGS['nl']['cli_language']}")

        for bad in [(), (str(self.config),), (str(self.config), "--user"),
                    (str(self.config), "--user", OWNER, "--port", "70000"),
                    ("--unknown",)]:
            result = self.run_cli(*bad)
            self.assertEqual(result.returncode, 2, bad)
            self.assertIn(CATALOGS["en"]["cli_arguments"], result.stderr)

    def test_credentials_come_from_the_terminal_only(self):
        # Without a terminal the launcher refuses instead of echoing a password.
        result = self.run_cli(str(self.config), "--user", OWNER, "--port", "0")
        self.assertEqual(result.returncode, 2)
        self.assertIn(CATALOGS["en"]["cli_terminal"], result.stderr)


@unittest.skipUnless(BIN.is_file(), "mn-factors not built")
class HostedContract(SolutionCase):
    """The core-hosted adapter: host token + injected identity, and sensitive
    transitions fail closed while the core gateway has no step-up hook."""

    TOKEN = "test-host-token"

    def spawn(self):
        env = dict(os.environ, MN_ROOT=str(ROOT), MN_HOST_TOKEN=self.TOKEN)
        process = subprocess.Popen(
            [str(BIN), "serve", "--config", str(self.config), "--port", "0"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env)
        def cleanup():
            process.send_signal(signal.SIGTERM)
            try:
                process.wait(timeout=5)
            finally:
                process.stdout.close()
                process.stderr.close()

        self.addCleanup(cleanup)
        line = process.stdout.readline()
        match = re.match(r"Ready: http://127\.0\.0\.1:(\d+)", line)
        self.assertIsNotNone(match, line)
        return process, int(match.group(1))

    def request(self, port, path, method="GET", headers=None, form=None):
        sent = dict(headers or {})
        body = None
        if form is not None:
            body = urlencode(form).encode()
            sent["Content-Type"] = "application/x-www-form-urlencoded"
        conn = HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=sent)
            response = conn.getresponse()
            return response.status, response.read().decode()
        finally:
            conn.close()

    def test_hosted_identity_and_fail_closed_sensitive_changes(self):
        process, port = self.spawn()
        self.assertEqual(self.request(port, "/healthz")[0], 200)
        self.assertEqual(self.request(port, "/readyz")[0], 200)

        # No token, or a forged one: refused without detail.
        self.assertEqual(self.request(port, "/", headers={"X-Remote-User": OWNER})[0], 401)
        self.assertEqual(self.request(port, "/", headers={
            "X-Remote-User": OWNER, "X-Mn-Host-Token": "forged"})[0], 401)

        identity = {"X-Remote-User": OWNER, "X-Mn-Host-Token": self.TOKEN}
        status, page = self.request(port, "/", headers=identity)
        self.assertEqual(status, 200)
        self.assertIn(BLOCK_CATALOGS["en"]["heading"], page)

        # A non-reader identity is refused by the block.
        status, _ = self.request(port, "/", headers=dict(identity, **{"X-Remote-User": OUTSIDER}))
        self.assertEqual(status, 403)

        # A sensitive transition fails closed behind the core gateway.
        form = pick(page, "recovery-replace")
        form.update({"confirm": "yes", "password": PASSWORD})
        status, body = self.request(port, "/", "POST", headers=identity, form=form)
        self.assertEqual(status, 503)
        self.assertIn(BLOCK_CATALOGS["en"]["fail_fresh_auth_unavailable"], body)
        events = self.journal()
        self.assertEqual(events[-1]["action"], "auth_factors.recovery_replace")
        self.assertEqual(events[-1]["outcome"], "failed")
        self.assertEqual(events[-1]["data"], {"reason": "fresh_auth_unavailable"})
        self.assertEqual(self.state()["accounts"].get(OWNER, {}).get("recovery", {}).get("digests", []), [])

        # Non-sensitive ceremonies keep working behind the core.
        form = pick(body, "challenge-start")
        status, body = self.request(port, "/", "POST", headers=identity, form=form)
        self.assertEqual(status, 200)
        self.assertIn(("auth_factors.challenge_start", "success"), self.actions())

    def test_hosted_mode_requires_the_host_token(self):
        env = dict(os.environ, MN_ROOT=str(ROOT))
        env.pop("MN_HOST_TOKEN", None)
        result = subprocess.run(
            [str(BIN), "serve", "--config", str(self.config), "--port", "0"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15, env=env)
        self.assertEqual(result.returncode, 1)


class CatalogContract(unittest.TestCase):
    def test_block_catalogs_are_bilingual_and_paired(self):
        english, dutch = BLOCK_CATALOGS["en"], BLOCK_CATALOGS["nl"]
        self.assertEqual(english.keys(), dutch.keys())
        placeholders = lambda text: sorted(name for _, name, _, _ in Formatter().parse(text) if name)
        for key in english:
            with self.subTest(key=key):
                self.assertTrue(dutch[key].strip())
                self.assertNotEqual(english[key], dutch[key])
                self.assertEqual(placeholders(english[key]), placeholders(dutch[key]))

    def test_examples_load_and_match_the_documented_contract(self):
        if not BIN.is_file():
            self.skipTest("mn-factors not built")
        for solution, name in (("workshop", "Workshop"), ("library", "Library")):
            directory = ROOT / "examples" / solution
            config = json.loads((directory / "auth-factors.json").read_text(encoding="utf-8"))
            self.assertEqual(config["name"], name)
            self.assertEqual(sorted(config), ["events", "factors", "name", "policy", "readers", "version"])
            state = json.loads((directory / "auth-factors-state.json").read_text(encoding="utf-8"))
            self.assertEqual(state["version"], 1)
            self.assertEqual(json.loads((directory / "auth-factors-events.json").read_text()), [])
            result = subprocess.run(
                [str(BIN), str(directory / "auth-factors.json"), "--user", "probe", "--port", "0"],
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
                env={**os.environ, "MN_ROOT": str(ROOT), "MN_VALIDATE_ONLY": "1"})
            self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
