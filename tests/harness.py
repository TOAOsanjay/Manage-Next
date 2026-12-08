"""Additive backend adapter for the acceptance suite (strangler-fig migration).

The Python test files, assertions, catalogs, examples and doc contracts are
untouched; only the launch layer adapts. With ``MN_BACKEND=rust`` the audit
block's ``create_app``/``local_login`` are served by the Rust addon binary
(``MN_RUST_BIN``, default ``rust/target/debug/mn``); every other ``auditlog``
primitive is re-exported from the real Python module, so unported blocks keep
their exact semantics. Ported CLI blocks (``CLI_BLOCKS``, currently the
reports block) are remapped at the ``subprocess.Popen`` seam: an unmodified
test spawning ``[sys.executable, ROOT/<block>.py, ...]`` judges the Rust
addon binary instead. The analytics block's ``create_app`` is served by a
spawned hosted addon that the harness drives as the core would. Run other
families on the default backend until they port (per-block parity matrix,
design report section 14).

Usage (from the project root):
    python3 tests/harness.py discover -s tests -p test_auditlog.py
    MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auditlog.py
    MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_analytics.py

``python3 -m unittest discover ...`` remains the default-backend command.
The stdlib unittest runner has no pre-import hook under ``-m``, so this
additive runner is the launch seam for the Rust backend.
"""

import atexit
import errno
import importlib.util
import json
import os
import pty
import re
import secrets
import select
import signal
import subprocess
import sys
import time
import types
import unittest
import weakref
import warnings
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
BACKEND = os.environ.get("MN_BACKEND", "python")
CATALOGS = {lang: json.loads((ROOT / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
            for lang in ("en", "nl")}

# Ported CLI blocks: script name -> block name (binary per the
# RUST_BLOCK_BINARIES convention). Acceptance tests that spawn
# `[sys.executable, ROOT/<block>.py, ...]` keep judging the Rust addon
# unmodified because the launch is remapped here (design report §10.2:
# "Command map only").
CLI_BLOCKS = {"reports.py": "reports"}


# Rust-native blocks: born on the Rust side (no Python module exists), each
# with its own isolated binary on the fixed addon contract (report §14.1,
# phase 2). They run on every backend selection.
RUST_NATIVE = {"auth_factors": "mn-factors", "onboarding": "mn-onboarding",
               "retention": "mn-retention", "partner_intake": "mn-partner-intake"}


def rust_binary(name="mn"):
    """The Rust addon binary `name` (MN_RUST_BIN overrides the default `mn`)."""
    override = os.environ.get("MN_RUST_BIN")
    if override:
        path = Path(override) if name == "mn" else Path(override).with_name(name)
    else:
        path = ROOT / "rust" / "target" / "debug" / name
    if not path.is_file():
        raise RuntimeError(f"Rust binary not found at {path}; build it with "
                           f"'cargo build' in rust/ or set MN_RUST_BIN")
    return str(path)


# Later families get their own isolated binaries on the same contract; the
# audit block keeps the original multi-call `mn` binary.
RUST_BLOCK_BINARIES = {"audit": "mn"}


def rust_block_command(block, args):
    """The Rust launch of a ported block: its own binary, or the multi-call."""
    binary = rust_binary(RUST_BLOCK_BINARIES.get(block, f"mn-{block}"))
    if RUST_BLOCK_BINARIES.get(block) == "mn":
        return [binary, block, *args]
    return [binary, *args]


def block_command(block, config, *args):
    """Command map: Python module by default, Rust addon when selected.
    Rust-native blocks always launch their dedicated binary."""
    if block in RUST_NATIVE:
        return [rust_binary(RUST_NATIVE[block]), str(config), *args]
    if BACKEND == "rust":
        return rust_block_command(block, [str(config), *args])
    return [sys.executable, str(ROOT / f"{block}.py"), str(config), *args]


def _map_command(command):
    """Remap a ported block's Python launch onto its Rust addon binary."""
    if BACKEND != "rust" or not isinstance(command, (list, tuple)) or len(command) < 2:
        return command
    if str(command[0]) != sys.executable:
        return command
    try:
        script = Path(os.fspath(command[1]))
    except TypeError:
        return command
    block = CLI_BLOCKS.get(script.name)
    if block is None or script != ROOT / script.name:
        return command
    return rust_block_command(block, list(command[2:]))


def _install_cli_map():
    """subprocess.run/call/check_* all funnel through the module-level Popen,
    so one wrapper remaps every ported CLI launch, including Popen users.
    Remapped launches also get MN_ROOT so the addon finds the shared catalogs
    regardless of the caller's working directory."""
    real_popen = subprocess.Popen

    def popen(command, *args, **kwargs):
        mapped = _map_command(command)
        if mapped is not command:
            env = dict(kwargs.get("env") or os.environ)
            env.setdefault("MN_ROOT", str(ROOT))
            kwargs["env"] = env
        return real_popen(mapped, *args, **kwargs)

    subprocess.Popen = popen


def _child_env(**extra):
    env = dict(os.environ, MN_ROOT=str(ROOT))
    env.pop("MN_VALIDATE_ONLY", None)
    env.update(extra)
    return env


def _language():
    lang = os.environ.get("AUDITLOG_LANG", "en")
    return lang if lang in CATALOGS else "en"


def _load_real_auditlog():
    spec = importlib.util.spec_from_file_location("_auditlog_python", ROOT / "auditlog.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["_auditlog_python"] = module
    spec.loader.exec_module(module)
    return module


_REAL = None
_LIVE = weakref.WeakSet()


def _rust_create_app(config_path):
    """Validate through the Rust binary itself (test-only validate seam)."""
    config_path = Path(config_path)
    result = subprocess.run(
        [rust_binary(), "audit", str(config_path), "--user", "probe", "--port", "0"],
        stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15,
        env=_child_env(MN_VALIDATE_ONLY="1"))
    if result.returncode == 2:
        raise ValueError(result.stderr.strip() or "invalid solution configuration")
    if result.returncode != 0:
        raise RuntimeError(f"Rust validation failed ({result.returncode}): {result.stderr.strip()}")
    return _RustSolution(config_path)


def _rust_local_login(app, user, password, *, catalog=None):
    """Launch the Rust parity CLI under a PTY; the gateway lives in Rust."""
    if not isinstance(app, _RustSolution):
        # Unported block: keep the real Python gateway semantics.
        return _REAL.local_login(app, user, password, catalog=catalog or _REAL.MESSAGES)
    if not user or ":" in user or not password:
        raise ValueError("Choose a username without a colon and a non-empty password.")
    return app.launch(user, password)


class _RustSolution:
    def __init__(self, config):
        self.config = Path(config)

    def launch(self, user, password):
        command = [rust_binary(), "audit", str(self.config), "--user", user, "--port", "0"]
        env = _child_env()
        messages = CATALOGS[_language()]
        pid, master = pty.fork()
        if pid == 0:
            try:
                os.execve(command[0], command, env)
            finally:
                os._exit(127)
        transcript = bytearray()
        deadline = time.monotonic() + 15

        def read_until(pattern):
            while not re.search(pattern, bytes(transcript)):
                if time.monotonic() > deadline:
                    raise RuntimeError(f"timeout waiting for {pattern!r}: {bytes(transcript)!r}")
                if not select.select([master], [], [], 0.5)[0]:
                    continue
                try:
                    chunk = os.read(master, 8192)
                except OSError as error:
                    if error.errno == errno.EIO:
                        raise RuntimeError(f"Rust addon exited early: {bytes(transcript)!r}") from None
                    raise
                if not chunk:
                    raise RuntimeError(f"Rust addon closed output: {bytes(transcript)!r}")
                transcript.extend(chunk)

        try:
            read_until(re.escape(messages["cli_password"].encode()))
            os.write(master, (password + "\n").encode())
            prefix = messages["cli_ready"].split("{url}")[0].encode()
            read_until(re.escape(prefix) + rb"http://127\.0\.0\.1:\d+")
            match = re.search(re.escape(prefix) + rb"(http://127\.0\.0\.1:\d+\S*)", bytes(transcript))
            port = urlsplit(match.group(1).decode()).port
        except BaseException:
            _terminate(pid, master)
            raise
        forwarder = _Forwarder(pid, master, port)
        _LIVE.add(forwarder)
        return forwarder


def _terminate(pid, master):
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        try:
            done, _ = os.waitpid(pid, os.WNOHANG)
            if done:
                break
        except ChildProcessError:
            break
        time.sleep(0.02)
    else:
        try:
            os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
        except (ProcessLookupError, ChildProcessError):
            pass
    try:
        os.close(master)
    except OSError:
        pass


class _Forwarder:
    """WSGI app forwarding each request to the spawned Rust addon."""

    def __init__(self, pid, master, port):
        self.pid = pid
        self.master = master
        self.port = port
        self.closed = False

    def __call__(self, env, start):
        path = env["PATH_INFO"]
        if env.get("QUERY_STRING"):
            path += "?" + env["QUERY_STRING"]
        headers = {key[5:].replace("_", "-").title(): value
                   for key, value in env.items() if key.startswith("HTTP_")}
        if env.get("CONTENT_TYPE"):
            headers["Content-Type"] = env["CONTENT_TYPE"]
        length = int(env.get("CONTENT_LENGTH") or 0)
        body = env["wsgi.input"].read(length) if length else None
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request(env["REQUEST_METHOD"], path, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read()
            start(f"{response.status} {response.reason}", list(response.getheaders()))
            return [data]
        finally:
            conn.close()

    def close(self):
        if not self.closed:
            self.closed = True
            _terminate(self.pid, self.master)

    def __del__(self):
        self.close()


@atexit.register
def _cleanup():
    for forwarder in list(_LIVE):
        forwarder.close()


# --- Family addons (resources, service_catalog): hosted-mode bridge ---------
#
# These blocks are judged in-process: the tests call ``create_app(config)`` and
# drive the returned WSGI callable directly (resources) or through the real
# Python ``auditlog.local_login`` gateway (service_catalog). Neither goes
# through a PTY password prompt, so the parity CLI is not the judged path.
# Instead ``create_app`` returns a forwarder that spawns the Rust addon in
# hosted mode (``serve --config … --port 0`` behind a per-spawn host token) and
# bridges each WSGI environ to an HTTP request:
#   * ``REMOTE_USER``            -> ``X-Remote-User`` (identity the gateway injected)
#   * ``manage_next.reauthenticate`` verdict -> ``X-MN-Verify`` (pass/fail/absent)
#   * an active ``unittest.mock.patch`` fault -> ``X-MN-Fault`` (test seam)
# The Rust child honors the fault/verify headers only with ``MN_TEST_SEAMS=1``.

BLOCK_BINARIES = {"resources": "mn-resources", "service-catalog": "mn-service-catalog",
                  "analytics": "mn-analytics"}


def rust_block_binary(block):
    """The per-family addon binary (its own isolated failure domain)."""
    return ROOT / "rust" / "target" / "debug" / BLOCK_BINARIES[block]


def _is_mock(attribute):
    return attribute is not None and type(attribute).__module__ == "unittest.mock"


def _canonical_header(name):
    """Title-case each dash token: 'cache-control' -> 'Cache-Control'."""
    return "-".join(part[:1].upper() + part[1:].lower() for part in name.split("-"))


def _path_replace_patched():
    """True while ``patch('snapshot.Path.replace', …)`` is active."""
    import pathlib
    return _is_mock(getattr(pathlib.Path, "replace", None))


def _observer_read_patched():
    """True while ``patch.object(SyntheticObservationAdapter, 'read', …)`` is active."""
    module = sys.modules.get("resources")
    adapter = getattr(module, "SyntheticObservationAdapter", None) if module else None
    return adapter is not None and _is_mock(getattr(adapter, "read", None))


def _extract_password(body):
    if not body:
        return ""
    try:
        text = body.decode("ascii")
    except (UnicodeDecodeError, AttributeError):
        return ""
    from urllib.parse import parse_qs
    values = parse_qs(text, keep_blank_values=True).get("password", [])
    return values[0] if len(values) == 1 else ""


class _HostedForwarder:
    """WSGI app forwarding each request to a spawned hosted Rust addon."""

    def __init__(self, block, config_path, clock_var=None, today=None):
        self.block = block
        self.config = Path(config_path)
        self.clock_var = clock_var
        self.today = today
        self.token = secrets.token_hex(16)
        self.closed = False
        self.proc, self.port = self._spawn()
        _LIVE.add(self)

    def _spawn(self):
        env = _child_env(MN_HOST_TOKEN=self.token, MN_TEST_SEAMS="1")
        if self.today is not None:
            # The judge's fixed clock travels through the addon's test seam.
            env[self.clock_var] = self.today
        command = [str(rust_block_binary(self.block)), "serve",
                   "--config", str(self.config), "--port", "0"]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, env=env)
        line = proc.stdout.readline()
        if not line:
            # Exited before readiness: a configuration error (exit 2 -> ValueError).
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
            detail = (proc.stderr.read() or "").strip()
            if proc.returncode == 2:
                raise ValueError(detail or "invalid solution configuration")
            raise RuntimeError(f"Rust {self.block} addon exited "
                               f"({proc.returncode}): {detail}")
        match = re.search(r"Ready: http://127\.0\.0\.1:(\d+)", line)
        if not match:
            proc.kill()
            raise RuntimeError(f"Rust {self.block} addon ready line not found: {line!r}")
        return proc, int(match.group(1))

    def _headers(self, env, body):
        headers = {"X-MN-Host-Token": self.token}
        user = env.get("REMOTE_USER")
        if user:
            headers["X-Remote-User"] = user
        if env.get("CONTENT_TYPE"):
            headers["Content-Type"] = env["CONTENT_TYPE"]
        if body:
            headers["Content-Length"] = str(len(body))
        faults = []
        if self.block == "service-catalog":
            hook = env.get("manage_next.reauthenticate")
            if callable(hook):
                password = _extract_password(body)
                headers["X-MN-Verify"] = "pass" if (password and hook(password)) else "fail"
            else:
                headers["X-MN-Verify"] = "absent"
            if _path_replace_patched():
                faults.append("replace-eio")
        elif self.block == "resources" and _observer_read_patched():
            faults.append("observer-read")
        if faults:
            headers["X-MN-Fault"] = ",".join(faults)
        return headers

    def __call__(self, env, start):
        length = int(env.get("CONTENT_LENGTH") or 0)
        body = env["wsgi.input"].read(length) if length else None
        path = env["PATH_INFO"]
        if env.get("QUERY_STRING"):
            path += "?" + env["QUERY_STRING"]
        headers = self._headers(env, body)
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(env["REQUEST_METHOD"], path, body=body, headers=headers)
            response = conn.getresponse()
            data = response.read()
            # axum lowercases header names; restore the canonical casing the
            # Python block's `reply` emits (the judge indexes headers by name).
            out_headers = [(_canonical_header(name), value)
                           for name, value in response.getheaders()]
            start(f"{response.status} {response.reason}", out_headers)
            return [data]
        finally:
            conn.close()

    def close(self):
        if not self.closed:
            self.closed = True
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
            if self.proc:
                for stream in (self.proc.stdout, self.proc.stderr):
                    try:
                        if stream:
                            stream.close()
                    except OSError:
                        pass

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


def _rust_block_create_app(block, clock_var=None):
    """A `create_app` proxy for one hosted Rust block.

    `clock_var` names the addon's test-only calendar seam, the stand-in for the
    Python `create_app(config, clock=…)` injection. A block without such a seam
    refuses a clock instead of silently ignoring it, so a fixed-clock test can
    never pass against a live clock.
    """
    def create_app(config_path, **kwargs):
        clock = kwargs.pop("clock", None)
        if kwargs:
            raise TypeError(f"unexpected create_app arguments: {sorted(kwargs)}")
        today = None
        if clock is not None:
            if clock_var is None:
                raise RuntimeError(f"the Rust {block} addon has no clock seam")
            today = clock().date().isoformat()
        return _HostedForwarder(block, config_path, clock_var=clock_var, today=today)
    return create_app


def _load_real_module(private_name, filename):
    spec = importlib.util.spec_from_file_location(private_name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    sys.modules[private_name] = module
    spec.loader.exec_module(module)
    return module


def _block_proxy(module_name, private_name, filename, create_app):
    real = _load_real_module(private_name, filename)
    proxy = types.ModuleType(module_name)
    proxy.__dict__.update({key: value for key, value in vars(real).items()
                           if not key.startswith("__")})
    proxy.__file__ = str(ROOT / filename)
    proxy.create_app = create_app
    sys.modules[module_name] = proxy


def _install_proxy():
    global _REAL
    _REAL = _load_real_auditlog()
    proxy = types.ModuleType("auditlog")
    proxy.__dict__.update({key: value for key, value in vars(_REAL).items()
                           if not key.startswith("__")})
    proxy.__file__ = str(ROOT / "auditlog.py")
    proxy.create_app = _rust_create_app
    proxy.local_login = _rust_local_login
    sys.modules["auditlog"] = proxy
    # Family blocks: resources first (service_catalog imports from it).
    _block_proxy("resources", "_resources_python", "resources.py",
                 _rust_block_create_app("resources"))
    _block_proxy("service_catalog", "_service_catalog_python", "service_catalog.py",
                 _rust_block_create_app("service-catalog"))
    # The analytics proxy imports the auditlog proxy above, so the primitives it
    # re-exports are the real Python ones. Its judge injects a fixed clock.
    _block_proxy("analytics", "_analytics_python", "analytics.py",
                 _rust_block_create_app("analytics", clock_var="MN_TODAY_UTC"))


def main():
    # forkpty is safe here: the child execs immediately (known Python 3.14 warning).
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="pty")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if BACKEND == "rust":
        _install_proxy()
        _install_cli_map()
        print(f"harness: MN_BACKEND=rust, audit block served by {rust_binary()}; "
              f"analytics block served by {rust_binary('mn-analytics')}; "
              f"CLI blocks remapped: {', '.join(sorted(CLI_BLOCKS))}", file=sys.stderr)
    elif BACKEND != "python":
        raise SystemExit(f"Unknown MN_BACKEND: {BACKEND!r} (use 'python' or 'rust')")
    unittest.main(module=None, argv=["harness", *sys.argv[1:]])


if __name__ == "__main__":
    main()