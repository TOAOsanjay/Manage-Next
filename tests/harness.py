"""Additive backend adapter for the acceptance suite (strangler-fig migration).

The Python test files, assertions, catalogs, examples and doc contracts are
untouched; only the launch layer adapts. With ``MN_BACKEND=rust`` the audit
block's ``create_app``/``local_login`` are served by the Rust addon binary
(``MN_RUST_BIN``, default ``rust/target/debug/mn``); every other ``auditlog``
primitive is re-exported from the real Python module, so unported blocks keep
their exact semantics. Ported CLI blocks (``CLI_BLOCKS``, currently the
reports block) are remapped at the ``subprocess.Popen`` seam: an unmodified
test spawning ``[sys.executable, ROOT/<block>.py, ...]`` judges the Rust
addon binary instead. Run other families on the default backend until
they port (per-block parity matrix, design report section 14).

Usage (from the project root):
    python3 tests/harness.py discover -s tests -p test_auditlog.py
    MN_BACKEND=rust python3 tests/harness.py discover -s tests -p test_auditlog.py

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
RUST_NATIVE = {"auth_factors": "mn-factors"}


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


def main():
    # forkpty is safe here: the child execs immediately (known Python 3.14 warning).
    warnings.filterwarnings("ignore", category=DeprecationWarning, module="pty")
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    if BACKEND == "rust":
        _install_proxy()
        _install_cli_map()
        print(f"harness: MN_BACKEND=rust, audit block served by {rust_binary()}; "
              f"CLI blocks remapped: {', '.join(sorted(CLI_BLOCKS))}", file=sys.stderr)
    elif BACKEND != "python":
        raise SystemExit(f"Unknown MN_BACKEND: {BACKEND!r} (use 'python' or 'rust')")
    unittest.main(module=None, argv=["harness", *sys.argv[1:]])


if __name__ == "__main__":
    main()