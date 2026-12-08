"""Solution-local automation emergency stop; synthetic actions only, no dispatch."""

import argparse
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

from auditlog import load_solution, unique_keys
from automation_stop_adapter import CASES, observe_executor
from local_auth import confirm_and_authenticate, valid_verifier
from snapshot import locked_directory, write_snapshot


MODE = "synthetic-test-only"
GRANTS = {"status": "observe", "stop": "stop", "resume": "resume", "run": "execute"}
CONTROL = ("stop", "resume")
MUTATIONS = ("stop", "resume", "run")
STATES = {"stop": "active", "resume": "inactive"}
PRIOR = {"stop": ("inactive",), "resume": ("active",), "run": ("inactive",)}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
SCOPE_ID = re.compile(r"[a-z][a-z0-9-]{0,47}")


@dataclass(frozen=True)
class _Project:
    name: str
    path: Path
    readers: frozenset
    scope: str
    operators: dict


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 120 and value.isprintable() and value == value.strip()


def _project(config):
    name, path, readers, mode, scope, operators = load_solution(
        config, "journal", "mode", "scope", "operators")
    if (mode != MODE or not _text(name) or not all(map(_text, readers)) or not isinstance(scope, str)
            or not SCOPE_ID.fullmatch(scope) or path.parent != config.parent
            or not isinstance(operators, dict)):
        raise ValueError("Invalid synthetic automation project")
    for actor, operator in operators.items():
        if (actor not in readers or not isinstance(operator, dict) or operator.keys() != {"grants", "credential"}
                or not isinstance(operator["grants"], list)
                or not all(isinstance(grant, str) and grant in GRANTS.values() for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid local automation operator")
    return _Project(name, path, readers, scope, operators)


def _granted(project, actor, command):
    return GRANTS[command] in project.operators.get(actor, {}).get("grants", ())


def _state(events):
    """The tri-state stop observation: active, inactive, or unknown by caller."""
    for event in reversed(events):
        if event["action"] in CONTROL:
            return STATES[event["action"]]
    return "inactive"


def _read(project):
    if not stat.S_ISREG(project.path.stat().st_mode):
        raise ValueError("Expected a regular journal")
    with project.path.open(encoding="utf-8") as file:
        journal = json.load(file, object_pairs_hook=unique_keys)
    if (not isinstance(journal, dict) or journal.keys() != {"scope", "events"}
            or journal["scope"] != project.scope or not isinstance(journal["events"], list)):
        raise ValueError("Missing or foreign automation stop journal")
    events = journal["events"]
    for index, event in enumerate(events):
        if not isinstance(event, dict) or not _text(event.get("actor")):
            raise ValueError("Invalid automation event")
        command = event.get("action")
        if command in CONTROL:
            fields = {"action", "actor", "reason"}
        elif command == "run":
            fields = {"action", "actor", "case"}
        else:
            raise ValueError("Invalid automation event action")
        if event.keys() != fields:
            raise ValueError("Invalid automation event")
        if command in CONTROL and not _text(event.get("reason")):
            raise ValueError("Invalid control reason")
        if command == "run" and event["case"] not in CASES:
            raise ValueError("Invalid automation case")
        if _state(events[:index]) not in PRIOR[command]:
            raise ValueError("Invalid automation event sequence")
    return journal


def _action(project, journal, args, actor, *, apply=False):
    events = journal["events"]
    command = args.command
    state = _state(events)
    if state not in PRIOR[command]:
        return "stopped" if command == "run" else "invalid_transition"
    if args.revision != len(events):
        return "changed"
    event = {"action": command, "actor": actor}
    if command in CONTROL:
        event["reason"] = args.reason
    else:
        event["case"] = args.case
        if apply:
            # Only this bounded status crosses the adapter boundary, and only
            # after the stop state allowed the action; unknown statuses deny.
            status = observe_executor(args.case).get("status")
            if status != "ready":
                return "stale_status" if status == "stale" else "executor_unavailable"
    if apply:
        events.append(event)
    return None


def _describe(messages, journal):
    events = journal["events"]
    print(messages["state"].format(state=messages[_state(events)], revision=len(events)))
    for event in events:
        if event["action"] in CONTROL:
            print(messages["history_control"].format(action=messages[event["action"]],
                                                     reason=event["reason"]))
        else:
            print(messages["history_run"].format(action=messages[event["action"]],
                                                 case=messages[event["case"]]))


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
    if actor not in project.readers or not _granted(project, actor, command):
        return error("denied")

    def heading():
        print(messages["heading"].format(name=project.name, scope=project.scope))
        print(messages["boundary"])

    if command == "status":
        heading()
        try:
            journal = _read(project)
        except SOURCE_ERRORS:
            # An unreadable journal is observed as unknown, never as a safe stop.
            print(messages["state"].format(state=messages["unknown"], revision=0))
            print(messages["unknown_explain"])
            return 0
        _describe(messages, journal)
        return 0

    try:
        journal = _read(project)
    except SOURCE_ERRORS:
        return error("state_unknown")
    failure = _action(project, journal, args, actor)
    if failure:
        return error(failure)
    heading()
    print(messages["preview"].format(action=messages[command]))
    if command == "run":
        print(messages[args.case])
    else:
        print(messages["reason_line"].format(reason=args.reason))
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, project.operators[actor]["credential"])
    if failure:
        return error(failure)

    try:
        with locked_directory(config.parent):
            if _project(config) != project:
                return error("changed")
            journal = _read(project)
            failure = _action(project, journal, args, actor, apply=True)
            if failure:
                return error(failure)
            write_snapshot(project.path, journal, mode=stat.S_IMODE(project.path.stat().st_mode))
    except SOURCE_ERRORS:
        return error("state_unknown")
    print(messages[{"stop": "engaged", "resume": "released", "run": "executed"}[command]])
    _describe(messages, journal)
    return 0


def main():
    lang = "nl" if os.environ.get("AUTOMATION_STOP_LANG") == "nl" else "en"
    catalog = Path(__file__).with_name("locales") / f"automation-stop.{lang}.json"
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
    for command in GRANTS:
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command in CONTROL:
            sub.add_argument("--reason", required=True)
        elif command == "run":
            sub.add_argument("case", choices=CASES)
        if command in MUTATIONS:
            sub.add_argument("--revision", required=True, type=int)
    args = parser.parse_args()
    if args.command in CONTROL and not _text(args.reason):
        parser.error("Invalid reason")
    if args.command in MUTATIONS and args.revision < 0:
        parser.error("Invalid revision")
    return _run(args, messages)


if __name__ == "__main__":
    sys.exit(main())
