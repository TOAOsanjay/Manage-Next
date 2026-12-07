"""Project-local register for synthetic work requests; no external execution."""

import argparse
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from snapshot import locked_directory, write_snapshot
from work_request_adapter import CASES, inspect_sample


MODE = "synthetic-test-only"
GRANTS = {"submit": "request", "cancel": "request", "approve": "approve",
          "revoke": "approve", "run": "execute"}
PRIOR = {"approve": ("pending", "revoked"), "revoke": ("approved",),
         "run": ("approved",), "cancel": ("pending", "approved", "revoked")}
STATES = {"submit": "pending", "approve": "approved", "revoke": "revoked", "cancel": "cancelled"}
RESULTS = ("unavailable", "partial", "completed")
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


def _hex(value, length):
    return isinstance(value, str) and len(value) == length and all(c in "0123456789abcdef" for c in value)


def _project(config):
    name, path, readers, mode, scope, operators = load_solution(
        config, "journal", "mode", "scope", "operators")
    if (mode != MODE or not _text(name) or not all(map(_text, readers)) or not isinstance(scope, str)
            or not SCOPE_ID.fullmatch(scope) or path.parent != config.parent
            or not isinstance(operators, dict)):
        raise ValueError("Invalid synthetic work project")
    for actor, operator in operators.items():
        if (actor not in readers or not isinstance(operator, dict) or operator.keys() != {"grants", "credential"}
                or not isinstance(operator["grants"], list)
                or not all(isinstance(grant, str) and grant in GRANTS.values() for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid local work operator")
    return _Project(name, path, readers, scope, operators)


def _granted(project, actor, command):
    return GRANTS[command] in project.operators.get(actor, {}).get("grants", ())


def _transition(record, command, actor, previous):
    if previous is None:
        return "unknown"
    if command == "approve" and record[0]["actor"] == actor:
        return "independent"
    if command == "cancel" and record[0]["actor"] != actor:
        return "denied"
    if _state(previous) not in PRIOR[command]:
        return "invalid_transition"
    return None


def _state(last):
    return RESULTS[last["checked"]] if last["action"] == "run" else STATES[last["action"]]


def _read(project):
    if not stat.S_ISREG(project.path.stat().st_mode):
        raise ValueError("Expected a regular journal")
    with project.path.open(encoding="utf-8") as file:
        journal = json.load(file, object_pairs_hook=unique_keys)
    if (not isinstance(journal, dict) or journal.keys() != {"scope", "requests"}
            or journal["scope"] != project.scope or not isinstance(journal["requests"], dict)):
        raise ValueError("Missing or foreign work request journal")
    tokens = {}
    for key, record in journal["requests"].items():
        if not _hex(key, 32) or not isinstance(record, list) or not record:
            raise ValueError("Invalid work request")
        for index, event in enumerate(record):
            if not isinstance(event, dict) or not _text(event.get("actor")):
                raise ValueError("Invalid work event")
            command, actor = event.get("action"), event["actor"]
            if index == 0:
                if (event.keys() != {"action", "actor", "case", "token"} or command != "submit"
                        or event["case"] not in CASES or not _hex(event["token"], 64)):
                    raise ValueError("Invalid submission")
                binding = (actor, event["token"])
                if binding in tokens:
                    raise ValueError("Repeated submission in journal")
                tokens[binding] = key
            else:
                fields = {"action", "actor", "checked"} if command == "run" else {"action", "actor"}
                if (event.keys() != fields or not isinstance(command, str) or command not in PRIOR
                        or (command == "run" and (type(event["checked"]) is not int or not 0 <= event["checked"] <= 2))
                        or _transition(record, command, actor, record[index - 1])):
                    raise ValueError("Invalid work event sequence")
    return journal, tokens


def _action(project, journal, tokens, args, actor, *, apply=False):
    requests = journal["requests"]
    command = args.command
    if command == "submit":
        digest = sha256(args.token.encode("ascii")).hexdigest()
        key = tokens.get((actor, digest))
        if key is not None:
            record = requests[key]
            return ("repeated", key) if record[0]["case"] == args.case else ("conflict", None)
        if apply:
            key = uuid4().hex
            requests[key] = [{"action": command, "actor": actor, "case": args.case, "token": digest}]
        return None, key

    key = args.id
    record = requests.get(key)
    error = _transition(record, command, actor, record[-1] if record else None)
    if error:
        return error, None
    if args.revision != len(record):
        return "changed", None
    event = {"action": command, "actor": actor}
    if command == "run":
        if not _granted(project, record[-1]["actor"], "approve"):
            return "approval_inactive", None
        if apply:
            observed = inspect_sample(record[0]["case"])
            # Only these two bounded observations cross the adapter boundary.
            event["checked"] = sum(observed.get(check) == "passed" for check in ("manifest", "sample"))
    if apply:
        record.append(event)
    return None, key


def _describe(messages, key, record, *, detail=False):
    state = _state(record[-1])
    print(messages["summary"].format(id=key, case=messages[record[0]["case"]],
                                     state=messages[state], revision=len(record)))
    if detail:
        for event in record:
            print(messages["history"].format(action=messages[event["action"]]))
        if record[-1]["action"] == "run":
            print(messages["result"].format(checked=record[-1]["checked"]))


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
        journal, tokens = _read(project)
    except SOURCE_ERRORS:
        return error("register_unavailable")
    requests = journal["requests"]

    def heading():
        print(messages["heading"].format(name=project.name, scope=project.scope))
        print(messages["boundary"])

    if command in ("list", "show"):
        if command == "show" and args.id not in requests:
            return error("unknown")
        heading()
        if command == "show":
            _describe(messages, args.id, requests[args.id], detail=True)
        elif requests:
            for key, record in sorted(requests.items()):
                _describe(messages, key, record)
        else:
            print(messages["empty"])
        return 0

    def repeated(key):
        print(messages["repeated"])
        _describe(messages, key, journal["requests"][key])
        return 0

    failure, key = _action(project, journal, tokens, args, actor)
    if failure == "repeated":
        return repeated(key)
    if failure:
        return error(failure)
    heading()
    print(messages["preview"].format(action=messages[command]))
    if command == "submit":
        print(messages[args.case])
    else:
        _describe(messages, key, requests[key])
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, project.operators[actor]["credential"])
    if failure:
        return error(failure)

    try:
        with locked_directory(config.parent):
            if _project(config) != project:
                return error("changed")
            journal, tokens = _read(project)
            failure, key = _action(project, journal, tokens, args, actor, apply=True)
            if failure == "repeated":
                return repeated(key)
            if failure:
                return error(failure)
            write_snapshot(project.path, journal, mode=stat.S_IMODE(project.path.stat().st_mode))
    except SOURCE_ERRORS:
        return error("register_unavailable")
    _describe(messages, key, journal["requests"][key])
    return 0


def main():
    lang = "nl" if os.environ.get("WORK_REQUESTS_LANG") == "nl" else "en"
    catalog = Path(__file__).with_name("locales") / f"work-requests.{lang}.json"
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
        if command == "submit":
            sub.add_argument("case", choices=CASES)
            sub.add_argument("--token", required=True)
        elif command != "list":
            sub.add_argument("id")
            if command != "show":
                sub.add_argument("--revision", required=True, type=int)
    args = parser.parse_args()
    if (command := args.command) == "submit" and not _hex(args.token, 32):
        parser.error("Invalid submission token")
    if command not in ("list", "submit") and not _hex(args.id, 32):
        parser.error("Invalid request ID")
    if command in PRIOR and args.revision < 1:
        parser.error("Invalid revision")
    return _run(args, messages)


if __name__ == "__main__":
    sys.exit(main())
