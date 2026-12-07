"""Review and publish synthetic release notes in a solution-local journal."""

import argparse
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from publication_copy import LANGUAGES, bilingual_copy
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


MODE = "synthetic-test-only"
ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
# Command: (grant, required state, resulting state, event data fields).
COMMANDS = {
    "draft": ("author", None, "drafted", {"release", "copy"}),
    "edit": ("author", "drafted", "drafted", {"release", "copy"}),
    "submit": ("author", "drafted", "pending", {"evidence"}),
    "approve": ("review", "pending", "approved", set()),
    "reject": ("review", "pending", "rejected", set()),
    "publish": ("publish", "approved", "published", set()),
    "withdraw": ("withdraw", "published", "withdrawn", set()),
}
GRANTS = {rule[0] for rule in COMMANDS.values()}
CHECK_EVIDENCE = {"submit", "approve", "publish"}


@dataclass(frozen=True)
class _Solution:
    name: str
    journal: Path
    readers: frozenset
    scope: str
    evidence: Path
    operators: dict


def _identifier(value):
    return isinstance(value, str) and ID.fullmatch(value) is not None


def _identity(value):
    return isinstance(value, str) and value.isprintable() and value == value.strip()


def _relative(value):
    if not _identity(value):
        raise ValueError("Invalid source path")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts or not relative.parts:
        raise ValueError("Expected a solution-local source path")
    return relative


def _read(path, limit=None):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        raw = file.read() if limit is None else file.read(limit + 1)
    if limit is not None and len(raw) > limit:
        raise ValueError("Input exceeds limit")
    return json.loads(raw, object_pairs_hook=unique_keys)

def _load(config):
    name, journal, readers, mode, scope, evidence, operators = load_solution(
        config, "journal", "mode", "scope", "evidence", "operators")
    evidence = config.parent / _relative(evidence)
    if (mode != MODE or not _identifier(scope) or not _identity(name) or not all(map(_identity, readers))
            or evidence == journal or not isinstance(operators, dict)):
        raise ValueError("Invalid release note configuration")
    for actor, operator in operators.items():
        if (actor not in readers or not isinstance(operator, dict) or operator.keys() != {"grants", "credential"}
                or not isinstance(operator["grants"], list) or not operator["grants"]
                or not all(isinstance(grant, str) and grant in GRANTS for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid operator grants")
    return _Solution(name, journal, readers, scope, evidence, operators)


def _validate_evidence(record):
    if (not isinstance(record, dict) or record.keys() != {"commit", "sha256"}
            or not isinstance(record["commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", record["commit"])
            or not isinstance(record["sha256"], str) or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])):
        raise ValueError("Invalid release evidence")

def _evidence(config, solution, release):
    path = solution_path(solution.evidence, config)
    if path == solution.journal:
        raise ValueError("Expected a separate release evidence source")
    source = _read(path)
    if (not isinstance(source, dict) or source.keys() != {"mode", "scope", "releases"}
            or source["mode"] != MODE or source["scope"] != solution.scope or not isinstance(source["releases"], dict)):
        raise ValueError("Invalid release evidence source")
    row = source["releases"].get(release)
    if not isinstance(row, dict) or row.keys() != {"artifact", "commit", "sha256"}:
        raise ValueError("Missing or invalid release evidence")
    evidence = {"commit": row["commit"], "sha256": row["sha256"]}
    _validate_evidence(evidence)
    artifact = solution_path(config.parent / _relative(row["artifact"]), config)
    if artifact in (solution.journal, path) or not stat.S_ISREG(artifact.stat().st_mode):
        raise ValueError("Expected a separate release artifact")
    digest = sha256()
    with artifact.open("rb") as file:
        while chunk := file.read(65536):
            digest.update(chunk)
    if digest.hexdigest() != evidence["sha256"]:
        raise ValueError("Artifact does not match release evidence")
    return evidence


def _refusal(command, actor, record):
    if command == "draft":
        return "duplicate" if record is not None else None
    if record is None or record["state"] != COMMANDS[command][1]:
        return "invalid_transition"
    if command in ("edit", "submit") and actor != record["author"]:
        return "denied"
    if command in ("approve", "reject") and actor == record["author"]:
        return "independent"
    return None


def _history(config, solution):
    path = solution.journal
    if solution_path(path, config) != path:
        raise ValueError("Journal path changed")
    info = path.stat()
    mode = stat.S_IMODE(info.st_mode)
    if mode == 0o660:
        parent = path.parent.stat()
        if not parent.st_mode & stat.S_ISGID or info.st_gid != parent.st_gid:
            raise ValueError("Shared journal must be in its setgid group directory")
    elif mode != 0o600:
        raise ValueError("Journal must be private")
    events = _read(path)
    if not isinstance(events, list):
        raise ValueError("Invalid release note journal")
    records = {}
    for event in events:
        if not isinstance(event, dict) or event.keys() != {"scope", "actor", "time", "action", "outcome", "data"}:
            raise ValueError("Invalid release note event")
        action, actor, data = (event[field] for field in ("action", "actor", "data"))
        _instant(event["time"])
        if (event["scope"] != solution.scope or event["outcome"] != "success" or not _identity(actor)
                or not isinstance(action, str) or not action.startswith("release-notes.") or not isinstance(data, dict)):
            raise ValueError("Invalid release note event")
        command, _, key = action.removeprefix("release-notes.").partition(":")
        if command not in COMMANDS or not _identifier(key) or data.keys() != COMMANDS[command][3]:
            raise ValueError("Invalid release note event data")
        if command in ("draft", "edit"):
            bilingual_copy(data["copy"])
            if not _identifier(data["release"]):
                raise ValueError("Invalid release reference")
        elif command == "submit":
            _validate_evidence(data["evidence"])
        if _refusal(command, actor, records.get(key)):
            raise ValueError("Invalid release note sequence")
        if command == "draft":
            records[key] = {"author": actor, "history": []}
        record = records[key]
        record.update(data, state=COMMANDS[command][2])
        record["history"].append((command, event))
    return events, records, mode


def _commit(config, solution, key, command, actor, seen, data, evidence):
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed"
        events, records, mode = _history(config, solution)
        if records.get(key) != seen:
            return "changed"
        if command in CHECK_EVIDENCE:
            try:
                current = _evidence(config, solution, seen["release"])
            except SOURCE_ERRORS:
                return "missing_evidence"
            if current != evidence:
                return "changed_evidence"
        events.append({"scope": solution.scope, "actor": actor, "action": f"release-notes.{command}:{key}",
                       "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "outcome": "success",
                       "data": data})
        write_snapshot(solution.journal, events, mode=mode)
    return None


def _describe(messages, key, record, lang, *, detail=False, private=False):
    print(messages["summary"].format(id=key, release=record["release"], state=messages[record["state"]],
                                    revision=len(record["history"]), title=record["copy"][lang]["title"]))
    if detail:
        for locale in LANGUAGES if private else (lang,):
            text = record["copy"][locale]
            print(f"\n[{locale}] {text['title']}\n{text['body']}")
        if "evidence" in record:
            print(messages["pinned_evidence"].format(**record["evidence"]))
        if private:
            for command, event in record["history"]:
                print(messages["event"].format(decision=messages[command], **event))


def _run(args, messages, lang):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    def heading():
        print(messages["heading"].format(name=solution.name))
        print(messages["boundary"])

    command = args.command
    private = command.startswith("review-")
    try:
        config = Path(args.solution).resolve(strict=True)
        solution = _load(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    operator = solution.operators.get(actor)
    if (actor not in solution.readers or (private and operator is None) or (command in COMMANDS and (
            operator is None or COMMANDS[command][0] not in operator["grants"]))):
        return error("denied")
    try:
        _, records, _ = _history(config, solution)
    except SOURCE_ERRORS:
        return error("unavailable")

    if command not in COMMANDS:
        def visible(record):
            if private:
                return record["state"] != "drafted" or record["author"] == actor
            return record["state"] == "published"

        if command.endswith("show"):
            record = records.get(args.key)
            if record is None or not visible(record):
                return error("unknown")
            heading()
            _describe(messages, args.key, record, lang, detail=True, private=private)
        else:
            heading()
            keys = sorted(key for key, record in records.items() if visible(record))
            if not keys:
                print(messages["empty"])
            for key in keys:
                _describe(messages, key, records[key], lang)
        return 0

    key, data, evidence = args.key, {}, None
    if not _identifier(key):
        return error("invalid_arguments", 2)
    seen = records.get(key)
    if command != "draft":
        if seen is None or (seen["state"] == "drafted" and seen["author"] != actor):
            return error("unknown")
        if args.revision != len(seen["history"]):
            return error("changed")
    failure = _refusal(command, actor, seen)
    if failure:
        return error(failure)
    if command in ("draft", "edit"):
        if not _identifier(args.release):
            return error("invalid_arguments", 2)
        try:
            data = {"release": args.release, "copy": bilingual_copy(_read(Path(args.copy), 60000))}
        except SOURCE_ERRORS:
            return error("invalid_copy", 2)
    if command in CHECK_EVIDENCE:
        try:
            evidence = _evidence(config, solution, seen["release"])
        except SOURCE_ERRORS:
            return error("missing_evidence")
        if command == "submit":
            data["evidence"] = evidence
        elif seen["evidence"] != evidence:
            return error("changed_evidence")

    heading()
    preview = {"history": [], "state": "drafted", **data} if seen is None else {**seen, **data}
    print(messages["preview"].format(decision=messages[command]))
    _describe(messages, key, preview, lang, detail=True, private=True)
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    try:
        failure = _commit(config, solution, key, command, actor, seen, data, evidence)
    except SOURCE_ERRORS:
        return error("unavailable")
    if failure:
        return error(failure)
    print(messages["recorded"].format(id=key, state=messages[COMMANDS[command][2]]))
    return 0


def main():
    lang = "nl" if os.environ.get("RELEASE_NOTES_LANG") == "nl" else "en"
    messages = _read(Path(__file__).with_name("locales") / f"release-notes.{lang}.json")

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", "review-list", "review-show", *COMMANDS):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if not command.endswith("list"):
            sub.add_argument("key")
        if command in COMMANDS and command != "draft":
            sub.add_argument("--revision", required=True, type=int)
        if command in ("draft", "edit"):
            sub.add_argument("--release", required=True)
            sub.add_argument("--copy", required=True)
    return _run(parser.parse_args(), messages, lang)


if __name__ == "__main__":
    sys.exit(main())
