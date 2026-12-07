"""Draft, review and dispatch synthetic publications in one solution."""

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
from publication_provider import ProviderFailure, Publication, deliver
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


MODE = "synthetic-test-only"
ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
LANGUAGES = ("en", "nl")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
# Command: (grant, required state, resulting state, event data fields).
COMMANDS = {
    "draft": ("author", None, "draft", {"channel", "copy"}),
    "edit": ("author", "draft", "draft", {"copy"}),
    "submit": ("author", "draft", "pending", set()),
    "approve": ("review", "pending", "approved", set()),
    "reject": ("review", "pending", "rejected", set()),
    "schedule": ("schedule", "approved", "scheduled", {"due"}),
    "dispatch": ("publish", "scheduled", None, {"result", "receipt"}),
}
GRANTS = {rule[0] for rule in COMMANDS.values()}


@dataclass(frozen=True)
class _Solution:
    name: str
    path: Path
    readers: frozenset
    scope: str
    channels: dict
    operators: dict


def _identifier(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _identity(value):
    return isinstance(value, str) and bool(value) and value.isprintable() and value == value.strip()


def _read(path, limit=None):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        raw = file.read() if limit is None else file.read(limit + 1)
    if limit is not None and len(raw) > limit:
        raise ValueError("File exceeds limit")
    return json.loads(raw, object_pairs_hook=unique_keys)


def _load(config):
    name, path, readers, mode, scope, channels, operators = load_solution(
        config, "journal", "mode", "scope", "channels", "operators")
    if (mode != MODE or not _identifier(scope) or not _identity(name) or not all(map(_identity, readers))
            or not isinstance(channels, dict) or not channels or not isinstance(operators, dict)):
        raise ValueError("Invalid publication configuration")
    for key, channel in channels.items():
        if (not _identifier(key) or not isinstance(channel, dict) or channel.keys() != {"provider", "behavior"}
                or channel["provider"] != "local-test" or channel["behavior"] not in ("accept", "refuse", "fail")):
            raise ValueError("Only the local test provider is permitted")
    for actor, operator in operators.items():
        if (actor not in readers or not isinstance(operator, dict) or operator.keys() != {"grants", "credential"}
                or not isinstance(operator["grants"], list)
                or not all(isinstance(grant, str) and grant in GRANTS for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid operator grants")
    return _Solution(name, path, readers, scope, channels, operators)


def _copy(data):
    if not isinstance(data, dict) or data.keys() != set(LANGUAGES):
        raise ValueError("Expected two translations")
    for text in data.values():
        if not isinstance(text, dict) or text.keys() != {"title", "body"}:
            raise ValueError("Expected title and body")
        for field, limit in (("title", 120), ("body", 4000)):
            value = text[field]
            if (not isinstance(value, str) or not value.strip() or len(value) > limit
                    or not all(char.isprintable() or (field == "body" and char == "\n") for char in value)):
                raise ValueError("Invalid publication text")
    return data


def _publication(scope, key, record):
    return Publication(scope, record["channel"], key, record["copy"])


def _signature(record):
    return (record["channel"], *(record["copy"][lang][field] for lang in LANGUAGES for field in ("title", "body")))


def _refusal(command, actor, record, data, now, published):
    _, prior, _, _ = COMMANDS[command]
    if command == "draft":
        return "duplicate" if record is not None else None
    if record is None or record["state"] != prior:
        return "invalid_transition"
    if command in ("edit", "submit") and actor != record["author"]:
        return "denied"
    if command in ("approve", "reject") and actor == record["author"]:
        return "independent"
    if command == "schedule" and _instant(data["due"]) <= now:
        return "future"
    if command == "dispatch":
        if _instant(record["due"]) > now:
            return "early"
        if _signature(record) in published:
            return "duplicate"
    return None


def _apply(records, published, entry):
    key, command, actor, data = (entry[field] for field in ("key", "command", "actor", "data"))
    if command == "draft":
        records[key] = {"author": actor, "channel": data["channel"], "copy": data["copy"], "history": []}
    record = records[key]
    record["history"].append(entry)
    record["state"] = COMMANDS[command][2] or data["result"]
    if command == "edit":
        record["copy"] = data["copy"]
    if command == "schedule":
        record["due"] = data["due"]
    if record["state"] == "published":
        published.add(_signature(record))


def _history(config, solution):
    if solution_path(solution.path, config) != solution.path:
        raise ValueError("Journal path changed")
    journal = _read(solution.path)
    if (not isinstance(journal, dict) or journal.keys() != {"scope", "events"}
            or journal["scope"] != solution.scope or not isinstance(journal["events"], list)):
        raise ValueError("Invalid or foreign publication journal")
    records, published = {}, set()
    for entry in journal["events"]:
        if not isinstance(entry, dict) or entry.keys() != {"key", "command", "actor", "time", "data"}:
            raise ValueError("Invalid publication event")
        key, command, actor, data = (entry[field] for field in ("key", "command", "actor", "data"))
        if (not _identifier(key) or not _identity(actor) or not isinstance(command, str) or command not in COMMANDS
                or not isinstance(data, dict) or data.keys() != COMMANDS[command][3]):
            raise ValueError("Invalid publication event data")
        if command in ("draft", "edit"):
            _copy(data["copy"])
        if command == "draft" and not _identifier(data["channel"]):
            raise ValueError("Invalid channel")
        record = records.get(key)
        if _refusal(command, actor, record, data, _instant(entry["time"]), published):
            raise ValueError("Invalid publication sequence")
        if command == "dispatch":
            result = data["result"]
            if (result not in ("published", "refused", "failed") or data["receipt"] != (
                    _publication(solution.scope, key, record).receipt if result == "published" else None)):
                raise ValueError("Invalid local delivery result")
        _apply(records, published, entry)
    return journal, records, published


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _commit(config, solution, key, command, actor, seen, data):
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed", None
        journal, records, published = _history(config, solution)
        current = records.get(key)
        if current != seen:
            return "changed", None
        now = _now()
        failure = _refusal(command, actor, current, data, now, published)
        if failure:
            return failure, None
        if command == "dispatch":
            request = _publication(solution.scope, key, current)
            try:
                receipt = deliver(request, solution.channels[request.channel]["behavior"])
            except ProviderFailure:
                data = {"result": "failed", "receipt": None}
            else:
                data = {"result": "published" if receipt is not None else "refused", "receipt": receipt}
        journal["events"].append({"key": key, "command": command, "actor": actor,
                                  "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "data": data})
        write_snapshot(solution.path, journal)
        return None, data.get("result")


def _describe(messages, key, record, lang, *, detail=False):
    print(messages["summary"].format(id=key, channel=record["channel"], state=messages[record["state"]],
                                    revision=len(record["history"]), title=record["copy"][lang]["title"]))
    if not detail:
        return
    for locale, text in record["copy"].items():
        print(f"\n[{locale}] {text['title']}\n{text['body']}")
    print()
    for event in record["history"]:
        print(messages["event"].format(actor=event["actor"], time=event["time"], decision=messages[event["command"]]))
    if "due" in record:
        print(messages["due"].format(time=record["due"]))
    receipt = record["history"][-1]["data"].get("receipt")
    if receipt is not None:
        print(messages["receipt"].format(receipt=receipt))


def _run(args, messages, lang):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    command = args.command
    try:
        config = Path(args.solution).resolve(strict=True)
        solution = _load(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    operator = solution.operators.get(actor)
    if actor not in solution.readers or (command in COMMANDS and (
            operator is None or COMMANDS[command][0] not in operator["grants"])):
        return error("denied")
    try:
        _, records, published = _history(config, solution)
    except SOURCE_ERRORS:
        return error("unavailable")
    if command in ("list", "show"):
        if command == "show" and args.key not in records:
            return error("unknown")
        print(messages["heading"].format(name=solution.name))
        print(messages["boundary"])
        if command == "show":
            _describe(messages, args.key, records[args.key], lang, detail=True)
        elif records:
            for key, record in sorted(records.items()):
                _describe(messages, key, record, lang)
        else:
            print(messages["empty"])
        return 0

    key, data = args.key, {}
    if not _identifier(key):
        return error("invalid_arguments", 2)
    record = records.get(key)
    if command != "draft":
        if record is None:
            return error("unknown")
        if args.revision != len(record["history"]):
            return error("changed")
    if command in ("draft", "edit"):
        try:
            data["copy"] = _copy(_read(Path(args.copy), 60000))
        except SOURCE_ERRORS:
            return error("invalid_copy", 2)
    channel = args.channel if command == "draft" else record["channel"]
    if command in ("draft", "schedule", "dispatch") and channel not in solution.channels:
        return error("unknown_channel")
    if command == "draft":
        data["channel"] = channel
    if command == "schedule":
        try:
            _instant(args.at)
        except ValueError:
            return error("invalid_time", 2)
        data["due"] = args.at
    failure = _refusal(command, actor, record, data, _now(), published)
    if failure:
        return error(failure)

    print(messages["heading"].format(name=solution.name))
    print(messages["boundary"])
    print(messages["preview"].format(command=messages[command], id=key, channel=channel))
    if command in ("draft", "edit"):
        for locale, text in data["copy"].items():
            print(f"\n[{locale}] {text['title']}\n{text['body']}")
    else:
        _describe(messages, key, record, lang, detail=True)
    if command == "schedule":
        print(messages["due"].format(time=data["due"]))
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    try:
        failure, result = _commit(config, solution, key, command, actor, record, data)
    except SOURCE_ERRORS:
        return error("unavailable")
    if failure:
        return error(failure)
    if result in ("failed", "refused"):
        return error(result)
    print(messages["recorded"].format(state=messages[result or COMMANDS[command][2]], id=key))
    return 0


def main():
    lang = "nl" if os.environ.get("PUBLICATIONS_LANG") == "nl" else "en"
    messages = _read(Path(__file__).with_name("locales") / f"publications.{lang}.json")

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", *COMMANDS):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command != "list":
            sub.add_argument("key")
        if command == "draft":
            sub.add_argument("--channel", required=True)
        if command in ("draft", "edit"):
            sub.add_argument("--copy", required=True)
        if command in COMMANDS and command != "draft":
            sub.add_argument("--revision", required=True, type=int)
        if command == "schedule":
            sub.add_argument("--at", required=True)
    return _run(parser.parse_args(), messages, lang)


if __name__ == "__main__":
    sys.exit(main())
