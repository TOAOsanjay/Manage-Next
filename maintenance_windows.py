"""Record synthetic maintenance windows without publishing or executing maintenance."""

import argparse
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


MODE = "synthetic-test-only"
ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
REASONS = {
    "create": ("planned-upkeep", "exercise"),
    "progress": ("observation",),
    "cancel": ("capacity-unavailable", "no-longer-needed"),
}
PROGRESS = {"in-progress": "planned", "completed": "in-progress"}
EVENT_FIELDS = {"scope", "time", "actor", "action", "outcome", "revision", "data"}


@dataclass(frozen=True)
class _Solution:
    name: str
    path: Path
    readers: frozenset
    scope: str
    targets: frozenset
    operators: dict


def _identifier(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _load(config):
    if not config.is_file():
        raise ValueError("Expected a regular manifest")
    name, path, readers, mode, scope, targets, operators = load_solution(
        config, "events", "mode", "scope", "targets", "operators")
    if (mode != MODE or not _identifier(scope) or not name.isprintable()
            or not isinstance(targets, list) or not targets or not all(map(_identifier, targets))
            or not isinstance(operators, dict)):
        raise ValueError("Invalid maintenance window configuration")
    for actor, operator in operators.items():
        if (actor not in readers or not actor.isprintable() or not isinstance(operator, dict)
                or operator.keys() != {"grants", "credential"} or not isinstance(operator["grants"], list)
                or not all(isinstance(grant, str) and grant in REASONS for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid maintenance window grants")
    return _Solution(name, path, readers, scope, frozenset(targets), operators)


def _interval(data):
    start, end = _instant(data["start"]), _instant(data["end"])
    if start >= end:
        raise ValueError("Expected a positive window")
    return start, end


def _state(event):
    command = event["action"].split(":", 1)[0].removeprefix("windows.")
    if command == "progress":
        return event["data"]["state"]
    return "planned" if command == "create" else "cancelled"


def _refusal(records, command, key, revision, data, now):
    history = records.get(key)
    if command == "create":
        if history is not None:
            return "duplicate"
        if _instant(data["start"]) <= now:
            return "future"
        start, end = data["start"], data["end"]
        for other in records.values():
            slot = other[0]["data"]
            if (slot["target"] == data["target"] and start < slot["end"] and slot["start"] < end
                    and _state(other[-1]) != "cancelled"):
                return "overlap"
        return None
    if history is None:
        return "unknown"
    if history[-1]["revision"] != revision:
        return "changed"
    prior = _state(history[-1])
    if command == "progress" and PROGRESS[data["state"]] != prior:
        return "invalid_transition"
    if command == "cancel" and prior not in ("planned", "in-progress"):
        return "invalid_transition"
    return None


def _history(config, solution):
    path = solution.path
    if solution_path(path, config) != path or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a solution-local regular journal")
    with path.open(encoding="utf-8") as file:
        events = json.load(file, object_pairs_hook=unique_keys)
    if not isinstance(events, list):
        raise ValueError("Invalid maintenance window journal")
    records = {}
    for event in events:
        if (not isinstance(event, dict) or event.keys() != EVENT_FIELDS or event["scope"] != solution.scope
                or event["outcome"] != "success" or not isinstance(event["actor"], str)
                or not event["actor"].isprintable() or not event["actor"].strip()
                or not isinstance(event["action"], str) or not event["action"].startswith("windows.")
                or type(event["revision"]) is not int or event["revision"] < 1):
            raise ValueError("Invalid or foreign maintenance window event")
        command, _, key = event["action"].removeprefix("windows.").partition(":")
        data = event["data"]
        fields = {"reason"}
        if command == "create":
            fields.update(("target", "start", "end"))
        elif command == "progress":
            fields.add("state")
        if (command not in REASONS or not _identifier(key) or not isinstance(data, dict)
                or data.keys() != fields or data["reason"] not in REASONS[command]):
            raise ValueError("Invalid maintenance window action")
        if command == "create":
            _interval(data)
            if not _identifier(data["target"]) or event["revision"] != 1:
                raise ValueError("Invalid window creation")
        if command == "progress" and (not isinstance(data["state"], str) or data["state"] not in PROGRESS):
            raise ValueError("Invalid progress state")
        if _refusal(records, command, key, event["revision"] - 1, data, _instant(event["time"])):
            raise ValueError("Invalid maintenance window history")
        records.setdefault(key, []).append(event)
    return events, records


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _record(config, solution, actor, command, key, revision, data, seen):
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed"
        events, records = _history(config, solution)
        if records.get(key) != seen:
            return "changed"
        now = _now()
        failure = _refusal(records, command, key, revision, data, now)
        if failure:
            return failure
        events.append({"scope": solution.scope, "time": now.isoformat().replace("+00:00", "Z"),
                       "actor": actor, "action": f"windows.{command}:{key}", "outcome": "success",
                       "revision": revision + 1, "data": data})
        write_snapshot(solution.path, events)
    return None


def _describe(messages, key, history, *, detail=False):
    interval = history[0]["data"]
    print(messages["summary"].format(id=key, state=messages[_state(history[-1])],
                                    revision=history[-1]["revision"], **interval))
    if detail:
        for event in history:
            print(messages["event"].format(actor=event["actor"], time=event["time"],
                                           state=messages[_state(event)], reason=messages[event["data"]["reason"]]))


def _run(args, messages):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    command = args.command
    writing = command in REASONS
    try:
        config = Path(args.solution).resolve(strict=True)
        solution = _load(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    operator = solution.operators.get(actor)
    if actor not in solution.readers or (writing and (operator is None or command not in operator["grants"])):
        return error("denied")
    try:
        _, records = _history(config, solution)
    except SOURCE_ERRORS:
        return error("unavailable")

    if command != "list" and not _identifier(args.key):
        return error("invalid_arguments", 2)
    if command == "show" and args.key not in records:
        return error("unknown")
    if writing:
        revision = 0 if command == "create" else args.revision
        data = {"reason": args.reason}
        if command == "create":
            if args.target not in solution.targets:
                return error("unknown_target")
            data.update(target=args.target, start=args.start, end=args.end)
            try:
                _interval(data)
            except ValueError:
                return error("invalid_interval", 2)
        elif command == "progress":
            data["state"] = args.state
        failure = _refusal(records, command, args.key, revision, data, _now())
        if failure:
            return error(failure)

    print(messages["heading"].format(name=solution.name))
    print(messages["boundary"])
    if command == "list":
        if not records:
            print(messages["empty"])
        for key in sorted(records):
            _describe(messages, key, records[key])
        return 0
    if command != "create":
        _describe(messages, args.key, records[args.key], detail=command == "show")
    if not writing:
        return 0

    state = {"create": "planned", "cancel": "cancelled"}.get(command) or args.state
    print(messages["preview"].format(id=args.key, state=messages[state], reason=messages[args.reason],
                                     revision=revision + 1))
    if command == "create":
        print(messages["interval"].format(**data))
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    try:
        failure = _record(config, solution, actor, command, args.key, revision, data, records.get(args.key))
    except SOURCE_ERRORS:
        return error("unavailable")
    if failure:
        return error(failure)
    print(messages["recorded"].format(id=args.key, revision=revision + 1, state=messages[state]))
    return 0


def main():
    lang = "nl" if os.environ.get("MAINTENANCE_WINDOWS_LANG") == "nl" else "en"
    path = Path(__file__).with_name("locales") / f"maintenance-windows.{lang}.json"
    messages = json.loads(path.read_text(encoding="utf-8"))

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", *REASONS):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command != "list":
            sub.add_argument("key")
        if command in REASONS:
            sub.add_argument("--reason", choices=REASONS[command], required=True)
            if command != "create":
                sub.add_argument("--revision", required=True, type=int)
        if command == "create":
            for field in ("target", "start", "end"):
                sub.add_argument(f"--{field}", required=True)
        elif command == "progress":
            sub.add_argument("--state", required=True, choices=PROGRESS)
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
