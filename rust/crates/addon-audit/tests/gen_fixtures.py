"""Generate byte-parity fixtures from the Python judge.

Runs the real auditlog WSGI app in-process over fixed snapshots and writes
request/response fixtures for the Rust parity test (tests/parity.rs).
Deterministic: no clock, no randomness. Regenerate after any contract change:

    python3 tests/gen_fixtures.py <repo-root> <fixtures-dir> [solutions-dir]
"""
import json
import sys
from hashlib import sha256
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
sys.path.insert(0, str(ROOT))
import auditlog  # noqa: E402

OUT.mkdir(parents=True, exist_ok=True)
CASES = []


def call(app, route, query="", method="GET", remote_user="reader"):
    env = {
        "REQUEST_METHOD": method,
        "PATH_INFO": route,
        "QUERY_STRING": query,
        "wsgi.input": None,
    }
    if remote_user is not None:
        env["REMOTE_USER"] = remote_user
    captured = {}

    def start(status, headers):
        captured["status"] = int(status.split(" ", 1)[0])
        captured["headers"] = dict(headers)

    body = b"".join(app(env, start))
    return captured["status"], captured["headers"].get("Content-Type", ""), body


def add(name, config_path, snapshot_bytes, route, query="", method="GET", remote_user="reader", missing=False):
    config = json.loads(Path(config_path).read_text(encoding="utf-8"))
    app = auditlog.create_app(config_path)
    status, content_type, body = call(app, route, query, method, remote_user)
    snapshot_file = f"{name}.snapshot.json"
    body_file = f"{name}.body"
    (OUT / snapshot_file).write_bytes(snapshot_bytes)
    (OUT / body_file).write_bytes(body)
    CASES.append({
        "name": name,
        "snapshot_file": snapshot_file,
        "name_display": config["name"],
        "readers": config["readers"],
        "route": route,
        "query": query,
        "method": method,
        "remote_user": remote_user,
        "status": status,
        "content_type": content_type,
        "body_file": body_file,
        "snapshot_missing": missing,
    })


def make_config(directory, name, readers=("reader",)):
    directory.mkdir(parents=True, exist_ok=True)
    config = directory / "solution.json"
    config.write_text(json.dumps({"version": 1, "name": name, "events": "events.json", "readers": list(readers)}), encoding="utf-8")
    return config


# A. The two independent example solutions (real contract data).
for folder in ("workshop", "library"):
    example = ROOT / "examples" / folder
    config = example / "solution.json"
    snapshot = (example / json.loads(config.read_text())["events"]).read_bytes()
    revision = sha256(snapshot).hexdigest()
    rows = json.loads(snapshot)
    actions = sorted({row["action"] for row in rows})
    key = sha256(f"{revision}:{actions[0]}".encode()).hexdigest()
    add(f"{folder}-home", config, snapshot, "/")
    add(f"{folder}-home-nl", config, snapshot, "/", "lang=nl")
    add(f"{folder}-failed", config, snapshot, "/", "outcome=failed")
    add(f"{folder}-failed-nl", config, snapshot, "/", "outcome=failed&lang=nl")
    add(f"{folder}-success", config, snapshot, "/", "outcome=success")
    add(f"{folder}-api", config, snapshot, "/api/events")
    add(f"{folder}-api-failed", config, snapshot, "/api/events", "outcome=failed")
    add(f"{folder}-group", config, snapshot, "/", f"group={key}&snapshot={revision}")
    add(f"{folder}-group-nl", config, snapshot, "/", f"group={key}&snapshot={revision}&lang=nl")

# B. Synthetic pagination/ordering snapshot (fixed timestamps).
event = {"action": "Review <Workshop>", "outcome": "failed", "time": "2026-03-01T12:00:00Z"}
events = [dict(event, actor=f"Workshop-{i:02}") for i in range(22)]
events += [
    dict(event, actor="Workshop-newest", time="2026-03-01T13:00:00Z"),
    dict(event, actor="Workshop-other", action="Separate action"),
    dict(event, actor="Workshop-ok", outcome="success"),
    dict(event, actor="Workshop-other-ok", action="Separate action", outcome="success"),
    dict(event, actor="Workshop-only-ok", action="Success only", outcome="success"),
]
plain = json.dumps(events).encode()
sampled = json.dumps({"sample_every": 4, "events": events}).encode()
revision = sha256(plain).hexdigest()
key = sha256(f"{revision}:Review <Workshop>".encode()).hexdigest()
only_key = sha256(f"{revision}:Success only".encode()).hexdigest()

temp = Path(sys.argv[3]) if len(sys.argv) > 3 else OUT / "_solutions"
for label, data in (("paged", plain), ("sampled", sampled)):
    directory = temp / label
    config = make_config(directory, "Workshop")
    (directory / "events.json").write_bytes(data)
    rev = sha256(data).hexdigest()
    grp = sha256(f"{rev}:Review <Workshop>".encode()).hexdigest()
    only = sha256(f"{rev}:Success only".encode()).hexdigest()
    add(f"{label}-home", config, data, "/")
    add(f"{label}-failed", config, data, "/", "outcome=failed")
    add(f"{label}-failed-page2", config, data, "/", f"outcome=failed&page=2&snapshot={rev}")
    add(f"{label}-failed-page2-nl", config, data, "/", f"outcome=failed&page=2&snapshot={rev}&lang=nl")
    add(f"{label}-group", config, data, "/", f"outcome=failed&group={grp}&snapshot={rev}")
    add(f"{label}-group-page2", config, data, "/", f"outcome=failed&group={grp}&page=2&snapshot={rev}")
    add(f"{label}-group-success", config, data, "/", f"outcome=success&group={grp}&snapshot={rev}")
    add(f"{label}-group-empty", config, data, "/", f"outcome=failed&group={only}&snapshot={rev}")
    add(f"{label}-success", config, data, "/", "outcome=success")
    add(f"{label}-api-failed", config, data, "/api/events", "outcome=failed")
    escaped_dir = temp / f"{label}-escaped"
    escaped_config = make_config(escaped_dir, 'Workshop <& "quoted">')
    (escaped_dir / "events.json").write_bytes(data)
    add(f"{label}-escaped-name", escaped_config, data, "/")

# C. Error and empty states in both languages.
directory = temp / "errors"
config = make_config(directory, "Sample")
good = json.dumps([{"time": "2026-03-01T12:00:00Z", "actor": "Owner", "action": "Inspect", "outcome": "failed"}]).encode()
(directory / "events.json").write_bytes(good)
rev = sha256(good).hexdigest()
for lang in ("en", "nl"):
    suffix = f"lang={lang}"
    add(f"err-notfound-{lang}", config, good, "/missing", suffix)
    add(f"err-method-{lang}", config, good, "/", suffix, method="POST")
    add(f"err-outcome-{lang}", config, good, "/", f"outcome=typo&{suffix}")
    add(f"err-page0-{lang}", config, good, "/", f"page=0&{suffix}")
    add(f"err-dup-page-{lang}", config, good, "/", f"page=1&page=2&{suffix}")
    add(f"err-bigpage-{lang}", config, good, "/", f"page=1000000000&{suffix}")
    add(f"err-group-bad-{lang}", config, good, "/", f"group=bad&{suffix}")
    add(f"err-snapshot-blank-{lang}", config, good, "/", f"snapshot=&{suffix}")
    add(f"err-page404-{lang}", config, good, "/", f"page=99&{suffix}")
    add(f"err-group404-{lang}", config, good, "/", f"group={'0' * 64}&{suffix}")
    add(f"err-stale-{lang}", config, good, "/", f"snapshot={'0' * 64}&{suffix}")
    add(f"err-forbidden-{lang}", config, good, "/api/events", suffix, remote_user="outsider")
    add(f"err-noauth-{lang}", config, good, "/", suffix, remote_user=None)
    add(f"err-api-success-{lang}", config, good, "/api/events", f"outcome=success&{suffix}")
    add(f"err-api-page-{lang}", config, good, "/api/events", f"page=1&{suffix}")
    add(f"err-lang-bad-{lang}", config, good, "/", f"lang=xx&{suffix}")
    add(f"err-lang-dup-{lang}", config, good, "/", f"lang=en&lang=nl&{suffix}")
    add(f"err-unknown-param-{lang}", config, good, "/", f"surprise=1&{suffix}")
broken = b"{"
(directory / "events.json").write_bytes(broken)
for lang in ("en", "nl"):
    add(f"err-unavailable-{lang}", config, broken, "/", f"lang={lang}")
    add(f"err-unavailable-api-{lang}", config, broken, "/api/events", f"lang={lang}")
(directory / "events.json").write_bytes(b"[]")
empty = b"[]"
for lang in ("en", "nl"):
    add(f"empty-home-{lang}", config, empty, "/", f"lang={lang}")
    add(f"empty-failed-{lang}", config, empty, "/", f"outcome=failed&lang={lang}")
    add(f"empty-api-{lang}", config, empty, "/api/events", f"lang={lang}")
missing_dir = temp / "missing"
missing_config = make_config(missing_dir, "Sample")
for lang in ("en", "nl"):
    add(f"err-missing-{lang}", missing_config, b"", "/", f"lang={lang}", missing=True)

(OUT / "index.json").write_text(json.dumps(CASES, indent=2) + "\n", encoding="utf-8")
print(f"wrote {len(CASES)} fixtures to {OUT}")