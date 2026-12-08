"""Solution-local register for stalled synthetic uploads; recovery and disposal stay separate."""

import argparse
import json
import os
import pwd
import re
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant
from snapshot import locked_directory, write_snapshot
from upload_adapter import KINDS, resume_upload


MODE = "synthetic-test-only"
GRANTS = {"recover": "recover", "dispose": "dispose"}
STATES = ("stalled", "completed", "disposed")
RESULTS = ("recovered", "disposed", "failed", "unchanged", "changed",
           "not_stalled", "irreversible", "not_due", "unknown")
NOOPS = {"recovered", "disposed", "unchanged"}
WRITES = ("recovered", "disposed", "failed")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
SCOPE_ID = re.compile(r"[a-z][a-z0-9-]{0,47}")
TARGET = re.compile(r"[0-9a-f]{32}:[1-9][0-9]{0,6}")
REASON_LIMIT = 240


@dataclass(frozen=True)
class _Project:
    name: str
    path: Path
    readers: frozenset
    scope: str
    operators: dict
    retention: dict | None


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 120 and value.isprintable() and value == value.strip()


def _reason(value):
    return (isinstance(value, str) and 0 < len(value) <= REASON_LIMIT and bool(value.strip())
            and all(c.isprintable() or c in "\n\r\t" for c in value))


def _project(config):
    name, path, readers, mode, scope, operators, retention = load_solution(
        config, "journal", "mode", "scope", "operators", optional=("retention",))
    if (mode != MODE or not _text(name) or not all(map(_text, readers)) or not isinstance(scope, str)
            or not SCOPE_ID.fullmatch(scope) or path.parent != config.parent
            or not isinstance(operators, dict)):
        raise ValueError("Invalid synthetic upload solution")
    for actor, operator in operators.items():
        if (actor not in readers or not isinstance(operator, dict) or operator.keys() != {"grants", "credential"}
                or not isinstance(operator["grants"], list)
                or not all(isinstance(grant, str) and grant in GRANTS.values() for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid local upload operator")
    if retention is not None and not _policy(scope, retention):
        raise ValueError("Invalid upload retention policy")
    return _Project(name, path, readers, scope, operators, retention)


def _policy(scope, retention):
    return (isinstance(retention, dict) and retention.keys() == {"scope", "approval", "days"}
            and retention["scope"] == scope and retention["approval"] == MODE
            and type(retention["days"]) is int and retention["days"] > 0)


def _granted(project, actor, command):
    return GRANTS[command] in project.operators.get(actor, {}).get("grants", ())


def _state(record):
    last = record[-1]
    if last["action"] == "dispose":
        return "disposed"
    if last["action"] == "recover" and last["outcome"] == "success":
        return "completed"
    return "stalled"


def _validate(record):
    for index, event in enumerate(record):
        if not isinstance(event, dict) or not _text(event.get("actor")):
            raise ValueError("Invalid upload event")
        command = event.get("action")
        if index == 0:
            if (event.keys() != {"action", "actor", "name", "kind", "bytes", "stalled_at"}
                    or command != "intake" or not _text(event["name"]) or event["kind"] not in KINDS
                    or type(event["bytes"]) is not int or event["bytes"] <= 0):
                raise ValueError("Invalid upload intake")
            _instant(event["stalled_at"])
        else:
            fields = {"action", "actor", "reason", "outcome"} if command == "recover" else {"action", "actor", "reason"}
            if (event.keys() != fields or command not in GRANTS or not _reason(event["reason"])
                    or (command == "recover" and event["outcome"] not in ("success", "failed"))
                    or _state(record[:index]) != "stalled"):
                raise ValueError("Invalid upload event sequence")


def _read(project):
    if not stat.S_ISREG(project.path.stat().st_mode):
        raise ValueError("Expected a regular journal")
    with project.path.open(encoding="utf-8") as file:
        journal = json.load(file, object_pairs_hook=unique_keys)
    if (not isinstance(journal, dict) or journal.keys() != {"scope", "uploads"}
            or journal["scope"] != project.scope or not isinstance(journal["uploads"], dict)):
        raise ValueError("Missing or foreign upload journal")
    for key, record in journal["uploads"].items():
        if not re.fullmatch(r"[0-9a-f]{32}", key) or not isinstance(record, list) or not record:
            raise ValueError("Invalid upload record")
        _validate(record)
    return journal


def _stalled(record):
    return _instant(record[0]["stalled_at"])


def _plan(project, journal, command, targets, actor, reason, now, *, apply=False):
    """Return per-target result codes; with apply, append audited events for actionable targets."""
    uploads = journal["uploads"]
    policy = project.retention if command == "dispose" else None
    if command == "dispose" and not _policy(project.scope, policy):
        return None
    results = []
    for key, revision in targets:
        record = uploads.get(key)
        if record is None:
            results.append((key, "unknown"))
            continue
        state = _state(record)
        if state != "stalled":
            if command == "recover":
                results.append((key, "unchanged" if state == "completed" else "irreversible"))
            else:
                results.append((key, "unchanged" if state == "disposed" else "not_stalled"))
            continue
        if revision != len(record):
            results.append((key, "changed"))
            continue
        if command == "dispose" and now < _stalled(record).timestamp() + policy["days"] * 86400:
            results.append((key, "not_due"))
            continue
        if not apply:
            results.append((key, "recovered" if command == "recover" else "disposed"))
            continue
        if command == "recover":
            outcome = "success" if resume_upload(record[0]["kind"])["outcome"] == "completed" else "failed"
            record.append({"action": "recover", "actor": actor, "reason": reason, "outcome": outcome})
            results.append((key, "recovered" if outcome == "success" else "failed"))
        else:
            record.append({"action": "dispose", "actor": actor, "reason": reason})
            results.append((key, "disposed"))
    return results


def _describe(messages, key, record, *, detail=False):
    print(messages["summary"].format(id=key, name=record[0]["name"], state=messages["state_" + _state(record)],
                                     revision=len(record)))
    if detail:
        print(messages["stalled_since"].format(stalled_at=record[0]["stalled_at"]))
        print(messages["fixture"].format(kind=messages[record[0]["kind"]]))
        print(messages["size"].format(bytes=record[0]["bytes"]))
        for event in record:
            action = event["action"]
            if action == "intake":
                print(messages["history"].format(action=messages["intake"]))
                continue
            outcome = f" ({messages['outcome_' + event['outcome']]})" if action == "recover" else ""
            print(messages["history"].format(action=messages[action] + outcome))
            print(messages["reason"].format(reason=event["reason"]))


def _report(messages, results):
    for key, code in results:
        print(messages["outcome_line"].format(id=key, outcome=messages[code]))
    counts = {code: sum(item[1] == code for item in results) for code in RESULTS}
    summary = ", ".join(f"{messages['count_' + code]}: {count}" for code in RESULTS if (count := counts[code]))
    print(messages["bulk_summary"].format(summary=summary))


def _run(args, messages):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    try:
        config = Path(args.solution).resolve(strict=True)
        project = _project(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    command = args.command
    if actor not in project.readers or (command in GRANTS and not _granted(project, actor, command)):
        return error("denied")
    try:
        journal = _read(project)
    except SOURCE_ERRORS:
        return error("register_unavailable")
    uploads = journal["uploads"]

    def heading():
        print(messages["heading"].format(name=project.name, scope=project.scope))
        print(messages["boundary"])

    if command in ("list", "show"):
        if command == "show" and args.id not in uploads:
            return error("unknown")
        heading()
        if command == "show":
            _describe(messages, args.id, uploads[args.id], detail=True)
        elif uploads:
            for key, record in sorted(uploads.items()):
                _describe(messages, key, record)
        else:
            print(messages["empty"])
        return 0

    targets = [tuple(item.split(":")) for item in args.targets]
    targets = [(key, int(revision)) for key, revision in targets]
    heading()
    print(messages["preview"].format(action=messages[command]))
    for key, revision in targets:
        record = uploads.get(key)
        if record is None:
            print(messages["outcome_line"].format(id=key, outcome=messages["unknown"]))
        else:
            _describe(messages, key, record)
    results = _plan(project, journal, command, targets, actor, args.reason, int(time.time()))
    if results is None:
        return error("missing_policy")
    actionable = [code in ("recovered", "disposed") for _, code in results]
    if not any(actionable):
        _report(messages, results)
        return 0 if all(code == "unchanged" for _, code in results) else 1
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, project.operators[actor]["credential"])
    if failure:
        return error(failure)

    try:
        with locked_directory(config.parent):
            if _project(config) != project:
                return error("changed")
            journal = _read(project)
            results = _plan(project, journal, command, targets, actor, args.reason,
                            int(time.time()), apply=True)
            if results is None:
                return error("missing_policy")
            if any(code in WRITES for _, code in results):
                write_snapshot(project.path, journal, mode=stat.S_IMODE(project.path.stat().st_mode))
    except SOURCE_ERRORS:
        return error("register_unavailable")
    _report(messages, results)
    return 0 if all(code in NOOPS for _, code in results) else 1


def main():
    lang = "nl" if os.environ.get("UPLOAD_RECOVERY_LANG") == "nl" else "en"
    catalog = Path(__file__).with_name("locales") / f"upload-recovery.{lang}.json"
    messages = json.loads(catalog.read_text(encoding="utf-8"))

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", *GRANTS):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command == "show":
            sub.add_argument("id")
        elif command in GRANTS:
            sub.add_argument("targets", nargs="+")
            sub.add_argument("--reason", required=True)
    args = parser.parse_args()
    if args.command == "show" and not re.fullmatch(r"[0-9a-f]{32}", args.id):
        parser.error("Invalid upload ID")
    if args.command in GRANTS:
        for target in args.targets:
            if not TARGET.fullmatch(target):
                parser.error("Invalid target; expected ID:REVISION")
        keys = [target.split(":")[0] for target in args.targets]
        if len(set(keys)) != len(keys):
            parser.error("Repeated upload ID in one command")
        if not _reason(args.reason):
            parser.error("Invalid reason")
    return _run(args, messages)


if __name__ == "__main__":
    sys.exit(main())
