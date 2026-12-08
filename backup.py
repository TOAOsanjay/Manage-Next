"""Local-only backup execution and isolated restore drills for solution-owned datasets.

Synthetic rehearsal of protected backup and recovery: a dataset (records plus access
grants) is snapshotted into an authenticated, encrypted artifact inside the solution's
own store, and a restore drill rebuilds it in a fresh isolated target while verifying
record and access integrity. Outcomes publish into the existing recovery status and
drill contract read by recovery.py; this block adds no second recovery store.

Protection uses a SHAKE256 keystream with HMAC-SHA256 encrypt-then-MAC from the standard
library. It is a local synthetic adapter, not a production cipher; production encryption
policy remains an approved service decision.
"""

import argparse
import json
import os
import pwd
import re
import secrets
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256, shake_256
from hmac import compare_digest, new as hmac_new
from pathlib import Path

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from recovery import CHECKS
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


CATALOG = {
    lang: json.loads((Path(__file__).with_name("locales") / f"backup.{lang}.json").read_text(encoding="utf-8"))
    for lang in ("en", "nl")
}
ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
REASONS = {"run": ("exercise", "scheduled")}
GRANTS = {"prepare-store": "backup", "run": "backup", "restore": "restore"}
OUTCOMES = ("success", "failed", "interrupted")
RUN_FAILURES = ("write_failed", "integrity_mismatch", "bad_key")
RESTORE_FAILURES = ("tampered", "bad_key", "integrity_mismatch", "grants_mismatch", "write_failed")
EVENT_FIELDS = {"scope", "time", "actor", "action", "outcome", "revision", "data"}
KEY_FILE = "protection.key"


@dataclass(frozen=True)
class _Solution:
    name: str
    dataset: Path
    readers: frozenset
    journal: Path
    store: Path
    scope: str
    scenario: str
    status: Path
    drills: Path
    operators: dict


def _identifier(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(value):
    return sha256(_canonical(value).encode("utf-8")).hexdigest()


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _timestamp(moment):
    return moment.isoformat().replace("+00:00", "Z")


def _read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _load(config):
    if not config.is_file():
        raise ValueError("Expected a regular manifest")
    name, dataset, readers, journal, store, scope, scenario, operators, publish = load_solution(
        config, "dataset", "journal", "store", "scope", "scenario", "operators", "publish")
    if (not _identifier(scope) or not _identifier(scenario) or not name.isprintable()
            or not isinstance(journal, str) or not isinstance(store, str)
            or not isinstance(operators, dict) or not isinstance(publish, dict)
            or publish.keys() != {"status", "drills"}):
        raise ValueError("Invalid backup configuration")
    journal = solution_path(config.parent / journal, config)
    store = solution_path(config.parent / store, config)
    status = solution_path(config.parent / publish["status"], config)
    drills = solution_path(config.parent / publish["drills"], config)
    for actor, operator in operators.items():
        if (actor not in readers or not actor.isprintable() or not isinstance(operator, dict)
                or operator.keys() != {"grants", "credential"} or not isinstance(operator["grants"], list)
                or not all(grant in ("backup", "restore") for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid backup operator grants")
    return _Solution(name, dataset, readers, journal, store, scope, scenario, status, drills, operators)


def _read_dataset(source, config, scope):
    resolved = solution_path(source, config)
    data = _read_json(resolved)
    if (not isinstance(data, dict) or data.keys() != {"scope", "records", "access"}
            or data["scope"] != scope or not isinstance(data["records"], dict) or not data["records"]
            or not all(_identifier(key) for key in data["records"])
            or not isinstance(data["access"], dict) or not data["access"]):
        raise ValueError("Invalid backup dataset")
    for subject, permissions in data["access"].items():
        if (not isinstance(subject, str) or not subject.strip() or not isinstance(permissions, list)
                or not permissions or not all(isinstance(p, str) and p.strip() for p in permissions)
                or len(set(permissions)) != len(permissions)):
            raise ValueError("Invalid dataset access grants")
    return data


def _key_id(key):
    return sha256(key).hexdigest()[:16]


def _read_key(store):
    path = store / KEY_FILE
    if not path.is_file():
        raise ValueError("store_missing")
    try:
        key = bytes.fromhex(path.read_text(encoding="utf-8").strip())
    except ValueError:
        raise ValueError("bad_key") from None
    if len(key) != 32:
        raise ValueError("bad_key")
    return key


def _protect(key, plaintext):
    nonce = secrets.token_bytes(16)
    enc = sha256(key + b":enc").digest()
    stream = shake_256(enc + nonce).digest(len(plaintext))
    cipher = bytes(a ^ b for a, b in zip(plaintext, stream))
    return nonce.hex(), cipher.hex()


def _unprotect(key, nonce_hex, cipher_hex):
    enc = sha256(key + b":enc").digest()
    cipher = bytes.fromhex(cipher_hex)
    stream = shake_256(enc + bytes.fromhex(nonce_hex)).digest(len(cipher))
    return bytes(a ^ b for a, b in zip(cipher, stream))


def _mac(key, body):
    return hmac_new(sha256(key + b":mac").digest(), _canonical(body).encode("utf-8"), sha256).hexdigest()


def _build_envelope(solution, run_id, key, payload, moment):
    plaintext = _canonical(payload).encode("utf-8")
    nonce, cipher = _protect(key, plaintext)
    body = {"version": 1, "scope": solution.scope, "run": run_id, "created_at": _timestamp(moment),
            "key_id": _key_id(key), "nonce": nonce, "record_count": len(payload["records"]),
            "records_digest": _digest(payload["records"]), "access_digest": _digest(payload["access"]),
            "ciphertext": cipher}
    return dict(body, mac=_mac(key, body))


def _authenticate(envelope, key):
    if not isinstance(envelope, dict) or envelope.get("key_id") != _key_id(key):
        raise ValueError("bad_key")
    mac = envelope.get("mac")
    body = {field: value for field, value in envelope.items() if field != "mac"}
    if not isinstance(mac, str) or not compare_digest(_mac(key, body), mac):
        raise ValueError("tampered")
    payload = json.loads(_unprotect(key, envelope["nonce"], envelope["ciphertext"]),
                         object_pairs_hook=unique_keys)
    if (not isinstance(payload, dict) or payload.keys() != {"scope", "records", "access"}
            or len(payload["records"]) != envelope["record_count"]
            or _digest(payload["records"]) != envelope["records_digest"]
            or _digest(payload["access"]) != envelope["access_digest"]):
        raise ValueError("tampered")
    return payload


def _history(config, solution):
    path = solution.journal
    if solution_path(path, config) != path or not path.is_file():
        raise ValueError("Expected a solution-local regular journal")
    events = _read_json(path)
    if not isinstance(events, list):
        raise ValueError("Invalid backup journal")
    runs, restores, prepared = {}, {}, False
    for event in events:
        if (not isinstance(event, dict) or event.keys() != EVENT_FIELDS or event["scope"] != solution.scope
                or event["outcome"] not in OUTCOMES or not isinstance(event["actor"], str)
                or not event["actor"].isprintable() or not event["actor"].strip()
                or not isinstance(event["action"], str) or not event["action"].startswith("backup.")
                or type(event["revision"]) is not int or event["revision"] < 1
                or not isinstance(event["data"], dict)):
            raise ValueError("Invalid or foreign backup event")
        _instant(event["time"])
        action, data = event["action"], event["data"]
        if action == "backup.prepare-store":
            if prepared or event["revision"] != 1 or event["outcome"] != "success" or data.keys() != {"store"}:
                raise ValueError("Invalid store preparation event")
            prepared = True
        elif action.startswith("backup.run:"):
            key = action.removeprefix("backup.run:")
            if (not _identifier(key) or key in runs or event["revision"] != 1
                    or event["outcome"] not in ("success", "failed")):
                raise ValueError("Invalid backup run event")
            if event["outcome"] == "success":
                if (data.keys() != {"reason", "expected", "protected", "digest"}
                        or data["reason"] not in REASONS["run"] or data["expected"] != data["protected"]
                        or type(data["expected"]) is not int or data["expected"] < 1
                        or not isinstance(data["digest"], str) or not re.fullmatch(r"[0-9a-f]{64}", data["digest"])):
                    raise ValueError("Invalid successful run record")
            elif (data.keys() != {"reason", "expected", "protected", "failure"}
                  or data["reason"] not in REASONS["run"] or data["protected"] != 0
                  or type(data["expected"]) is not int or data["expected"] < 0
                  or data["failure"] not in RUN_FAILURES):
                raise ValueError("Invalid failed run record")
            runs[key] = event
        elif action.startswith("backup.restore:"):
            key = action.removeprefix("backup.restore:")
            if not _identifier(key) or key not in runs or event["revision"] != len(restores.get(key, [])) + 1:
                raise ValueError("Invalid restore event reference")
            if event["outcome"] == "success":
                if (data.keys() != {"target", "drill", "restore_minutes", "data_loss_minutes"}
                        or not _identifier(data["target"]) or not _identifier(data["drill"])
                        or data["restore_minutes"] != 0 or data["data_loss_minutes"] != 0):
                    raise ValueError("Invalid successful restore record")
            elif (event["outcome"] not in ("failed", "interrupted")
                  or data.keys() != {"target", "failure"} or not _identifier(data["target"])
                  or data["failure"] not in RESTORE_FAILURES + ("interrupted",)):
                raise ValueError("Invalid failed restore record")
            restores.setdefault(key, []).append(event)
        else:
            raise ValueError("Unknown backup action")
    return events, runs, restores


def _append_event(config, solution, events, actor, action, outcome, revision, data):
    events.append({"scope": solution.scope, "time": _timestamp(_now()), "actor": actor,
                   "action": action, "outcome": outcome, "revision": revision, "data": data})
    write_snapshot(solution.journal, events)


def _publish_status(solution, check, observation):
    try:
        current = _read_json(solution.status)
    except SOURCE_ERRORS:
        current = {}
    if not isinstance(current, dict):
        current = {}
    current = {field: value for field, value in current.items() if field in CHECKS}
    current[check] = observation
    write_snapshot(solution.status, current)


def _publish_drill(solution, drill):
    try:
        current = _read_json(solution.drills)
    except SOURCE_ERRORS:
        current = None
    if not (isinstance(current, dict) and current.get("scope") == solution.scope
            and isinstance(current.get("drills"), dict)):
        current = {"scope": solution.scope, "drills": {}}
    current["drills"][solution.scenario] = drill
    write_snapshot(solution.drills, current)


def _execute_prepare(config, solution, actor):
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed"
        events, _, _ = _history(config, solution)
        if solution.store.exists():
            return "store_exists"
        solution.store.mkdir(mode=0o700)
        key = secrets.token_bytes(32)
        fd = os.open(solution.store / KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(key.hex())
        _append_event(config, solution, events, actor, "backup.prepare-store", "success", 1,
                      {"store": solution.store.name})
    return None


def _execute_run(config, solution, actor, reason):
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed", None
        events, runs, _ = _history(config, solution)
        key = _read_key(solution.store)
        payload = _read_dataset(solution.dataset, config, solution.scope)
        run_id = f"run-{len(runs) + 1:04d}"
        expected = len(payload["records"])
        moment = _now()
        envelope = _build_envelope(solution, run_id, key, payload, moment)
        artifact = solution.store / f"{run_id}.backup"
        try:
            write_snapshot(artifact, envelope, mode=0o600)
            _authenticate(_read_json(artifact), key)
        except (OSError, ValueError) as error:
            artifact.unlink(missing_ok=True)
            if isinstance(error, ValueError):
                failure = str(error) if str(error) in RUN_FAILURES else "integrity_mismatch"
            else:
                failure = "write_failed"
            _append_event(config, solution, events, actor, f"backup.run:{run_id}", "failed", 1,
                          {"reason": reason, "expected": expected, "protected": 0, "failure": failure})
            return failure, None
        _append_event(config, solution, events, actor, f"backup.run:{run_id}", "success", 1,
                      {"reason": reason, "expected": expected, "protected": expected,
                       "digest": envelope["records_digest"]})
        _publish_status(solution, "backup_coverage",
                        {"observed_at": _timestamp(moment), "protected": expected, "expected": expected})
    return None, run_id


def _stage_dataset(path, scope, payload, write_record):
    records = payload["records"]
    with path.open("w", encoding="utf-8") as file:
        file.write('{"scope": ' + json.dumps(scope) + ', "records": {')
        for index, (key, value) in enumerate(records.items()):
            if index:
                file.write(", ")
            file.write(json.dumps(key) + ": " + json.dumps(value, ensure_ascii=False))
            file.flush()
            if write_record is not None:
                write_record(index, key, file)
        file.write('}, "access": ' + json.dumps(payload["access"], ensure_ascii=False) + "}\n")
        file.flush()
        if write_record is not None:
            write_record(len(records), None, file)


def _execute_restore(config, solution, actor, run_id, target_name, *, write_record=None):
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed", None
        events, runs, restores = _history(config, solution)
        run = runs.get(run_id)
        if run is None or run["outcome"] != "success":
            return "unknown", None
        target = solution_path(config.parent / target_name, config)
        if target.exists():
            return "target_exists", None
        envelope = _read_json(solution.store / f"{run_id}.backup")
        if not isinstance(envelope, dict) or envelope.get("scope") != solution.scope:
            return "foreign_scope", None
        revision = len(restores.get(run_id, [])) + 1
        drill_id = f"drill-{run_id}-{revision}"
        moment = _now()
        staging = target.parent / f"{target_name}.staging-{secrets.token_hex(4)}"
        failure = None
        try:
            key = _read_key(solution.store)
            payload = _authenticate(envelope, key)
            staging.mkdir(mode=0o700)
            _stage_dataset(staging / "dataset.json", solution.scope, payload, write_record)
            staged = _read_json(staging / "dataset.json")
            if (staged.keys() != {"scope", "records", "access"} or staged["scope"] != solution.scope
                    or len(staged["records"]) != envelope["record_count"]
                    or _digest(staged["records"]) != envelope["records_digest"]):
                failure = "integrity_mismatch"
            elif _digest(staged["access"]) != envelope["access_digest"]:
                failure = "grants_mismatch"
            else:
                staging.rename(target)
        except InterruptedError:
            failure = "interrupted"
        except ValueError as error:
            failure = str(error) if str(error) in RESTORE_FAILURES else "integrity_mismatch"
        except OSError:
            failure = "write_failed"
        if failure:
            shutil.rmtree(staging, ignore_errors=True)
            outcome = "interrupted" if failure == "interrupted" else "failed"
            _append_event(config, solution, events, actor, f"backup.restore:{run_id}", outcome, revision,
                          {"target": target_name, "failure": failure})
            _publish_status(solution, "recovery_test", {"observed_at": _timestamp(moment), "result": "failed"})
            return failure, None
        report = {lang: CATALOG[lang]["drill_report"].format(
            records=envelope["record_count"], grants=len(payload["access"]), run=run_id, target=target_name)
            for lang in CATALOG}
        drill = {"id": drill_id, "observed_at": _timestamp(moment), "restore_minutes": 0,
                 "data_loss_minutes": 0, "report": report}
        _append_event(config, solution, events, actor, f"backup.restore:{run_id}", "success", revision,
                      {"target": target_name, "drill": drill_id, "restore_minutes": 0, "data_loss_minutes": 0})
        _publish_drill(solution, drill)
        _publish_status(solution, "recovery_test", {"observed_at": _timestamp(moment), "result": "passed"})
    return None, drill_id


def _run(args, messages):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    command = args.command
    writing = command in GRANTS
    try:
        config = Path(args.solution).resolve(strict=True)
        solution = _load(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    if actor not in solution.readers:
        return error("denied")
    operator = solution.operators.get(actor)
    if writing and (operator is None or GRANTS[command] not in operator["grants"]):
        return error("denied")
    try:
        _, runs, restores = _history(config, solution)
    except SOURCE_ERRORS:
        return error("unavailable")

    if command == "list":
        print(messages["heading"].format(name=solution.name))
        print(messages["boundary"])
        if not runs:
            print(messages["empty"])
        for key in sorted(runs):
            event = runs[key]
            print(messages["run_summary"].format(
                id=key, outcome=messages["outcome_" + event["outcome"]], records=event["data"]["expected"],
                reason=messages[event["data"]["reason"]], time=event["time"]))
        return 0
    if command == "show":
        if not _identifier(args.key):
            return error("invalid_arguments", 2)
        if args.key not in runs:
            return error("unknown")
        event = runs[args.key]
        print(messages["heading"].format(name=solution.name))
        print(messages["run_summary"].format(
            id=args.key, outcome=messages["outcome_" + event["outcome"]], records=event["data"]["expected"],
            reason=messages[event["data"]["reason"]], time=event["time"]))
        for restore in restores.get(args.key, []):
            print(messages["restore_summary"].format(
                outcome=messages["outcome_" + restore["outcome"]], target=restore["data"]["target"],
                time=restore["time"], revision=restore["revision"]))
        return 0

    if command == "prepare-store":
        if solution.store.exists():
            return error("store_exists")
        preview = messages["preview_store"].format(store=solution.store.name)
    elif command == "run":
        if not (solution.store / KEY_FILE).is_file():
            return error("store_missing")
        try:
            payload = _read_dataset(solution.dataset, config, solution.scope)
        except SOURCE_ERRORS:
            return error("unavailable")
        preview = messages["preview_run"].format(records=len(payload["records"]),
                                                 grants=len(payload["access"]), reason=messages[args.reason],
                                                 digest=_digest(payload["records"]))
    else:  # restore
        if not _identifier(args.key):
            return error("invalid_arguments", 2)
        if args.key not in runs or runs[args.key]["outcome"] != "success":
            return error("unknown")
        if not _identifier(args.target):
            return error("invalid_target", 2)
        if solution_path(config.parent / args.target, config).exists():
            return error("target_exists")
        if not (solution.store / KEY_FILE).is_file():
            return error("store_missing")
        try:
            envelope = _read_json(solution.store / f"{args.key}.backup")
        except SOURCE_ERRORS:
            return error("unavailable")
        if not isinstance(envelope, dict) or envelope.get("scope") != solution.scope:
            return error("foreign_scope")
        preview = messages["preview_restore"].format(run=args.key, records=envelope.get("record_count", 0),
                                                     target=args.target, scenario=solution.scenario)

    print(messages["heading"].format(name=solution.name))
    print(messages["boundary"])
    print(preview)
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    if command == "prepare-store":
        failure = _execute_prepare(config, solution, actor)
        if failure:
            return error(failure)
        print(messages["recorded_store"].format(store=solution.store.name))
    elif command == "run":
        failure, run_id = _execute_run(config, solution, actor, args.reason)
        if failure:
            return error(failure)
        print(messages["recorded_run"].format(id=run_id))
    else:
        failure, drill_id = _execute_restore(config, solution, actor, args.key, args.target)
        if failure:
            return error(failure)
        print(messages["recorded_restore"].format(run=args.key, target=args.target, drill=drill_id))
    return 0


def main():
    lang = "nl" if os.environ.get("BACKUP_LANG") == "nl" else "en"
    messages = CATALOG[lang]

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", "prepare-store", "run", "restore"):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command in ("show", "restore"):
            sub.add_argument("key")
        if command == "run":
            sub.add_argument("--reason", choices=REASONS["run"], required=True)
        if command == "restore":
            sub.add_argument("--target", required=True)
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())