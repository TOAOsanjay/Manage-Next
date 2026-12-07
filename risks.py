"""Maintain a solution-local synthetic risk register and its decision history."""

import argparse
import fcntl
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, report_date, solution_path

MODE = "synthetic-test-only"
LEVELS = ("low", "medium", "high", "critical")
DETAIL_FIELDS = {"title", "description", "links"}
ACTIONS = {"add": "risks.registered", "update": "risks.updated", "reassess": "risks.reassessed",
           "accept": "risks.acceptance.recorded"}
OPERATIONS = {action: operation for operation, action in ACTIONS.items()}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
ID = r"[a-z][a-z0-9-]{0,63}"


@dataclass
class Risk:
    details: dict
    assessment: dict
    review: dict | None = None
    acceptance: dict | None = None
    superseded: bool = False


def _text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip()


def _id(value):
    return isinstance(value, str) and re.fullmatch(ID, value) is not None


def _fields(value, fields):
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError("Invalid object fields")
    return value


def _read_json(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _local_path(config, value):
    if not _text(value):
        raise ValueError("Invalid source path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or path in (Path("."), Path(config.name)):
        raise ValueError("Expected a separate solution-local path")
    return config.parent / path


def _validate(operation, data, day):
    if operation in ("add", "update"):
        if operation == "add":
            _fields(data, DETAIL_FIELDS | {"level", "review_on"})
        elif not isinstance(data, dict) or not data or not data.keys() <= DETAIL_FIELDS:
            raise ValueError("Expected a detail change")
        if ("title" in data and not _text(data["title"], 120)
                or "description" in data and not _text(data["description"], 1000)):
            raise ValueError("Invalid risk detail")
        if "links" in data:
            links = data["links"]
            if (not isinstance(links, list) or not all(isinstance(link, str) and
                    re.fullmatch(fr"{ID}:{ID}", link) for link in links) or len(links) != len(set(links))):
                raise ValueError("Invalid evidence references")
    elif operation == "reassess":
        _fields(data, {"level", "review_on", "reason"})
    else:
        _fields(data, {"until", "decision", "reason"})
        if not _text(data["decision"]) or report_date(data["until"]) < day:
            raise ValueError("Expected a current expiry and owner decision reference")
    if operation in ("add", "reassess"):
        if data["level"] not in LEVELS or report_date(data["review_on"]) < day:
            raise ValueError("Invalid assessment")
    if "reason" in data and not _text(data["reason"]):
        raise ValueError("Invalid reason")


def _history(config, journal, scope):
    if solution_path(journal, config) != journal:
        raise ValueError("Journal path changed")
    events = _read_json(journal)
    if not isinstance(events, list):
        raise ValueError("Invalid risk journal")
    risks = {}
    for event in events:
        _fields(event, {"scope", "time", "actor", "action", "outcome", "risk", "data"})
        day = _instant(event["time"]).date()
        key, action, data = event["risk"], event["action"], event["data"]
        if (event["scope"] != scope or event["outcome"] != "success" or not _text(event["actor"])
                or not _id(key) or not isinstance(action, str) or action not in OPERATIONS):
            raise ValueError("Invalid risk event")
        operation = OPERATIONS[action]
        _validate(operation, data, day)
        if (operation == "add") != (key not in risks):
            raise ValueError("Invalid risk event sequence")
        if operation == "add":
            risks[key] = Risk({field: data[field] for field in DETAIL_FIELDS}, data)
            continue
        risk = risks[key]
        if operation == "update":
            risk.details.update(data)
        elif operation == "reassess":
            risk.assessment = data
            risk.review = event
        else:
            risk.acceptance = event
            risk.superseded = False
            continue
        risk.superseded = risk.acceptance is not None
    return events, risks


def _append(config, journal, scope, expected, event, operation, max_days):
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events, _ = _history(config, journal, scope)
        if len(events) != expected:
            return "conflict"
        now = datetime.now(timezone.utc)
        if not _dates_allowed(operation, event["data"], now.date(), max_days):
            return "date_window"
        events.append({**event, "scope": scope, "outcome": "success",
                       "time": now.strftime("%Y-%m-%dT%H:%M:%SZ")})
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump(events, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temp.replace(journal)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        os.close(directory)
    return None


def _dates_allowed(operation, data, day, max_days):
    if operation == "accept":
        return 0 <= (report_date(data["until"]) - day).days < max_days
    return "review_on" not in data or report_date(data["review_on"]) >= day


def _evidence(config, path, scope):
    try:
        source = _fields(_read_json(solution_path(path, config)), {"mode", "scope", "records"})
        records = source["records"]
        if source["mode"] != MODE or source["scope"] != scope or not isinstance(records, dict):
            raise ValueError("Invalid evidence scope")
        for key, row in records.items():
            _fields(row, {"label", "url"})
            if (not _id(key) or not _text(row["label"]) or not _text(row["url"], 2048)
                    or any(char.isspace() or char == "\\" for char in row["url"])):
                raise ValueError("Invalid evidence record")
            url = urlsplit(row["url"])
            if url.scheme != "https" or url.hostname is None or url.username is not None:
                raise ValueError("Expected an HTTPS link without credentials")
        return records
    except SOURCE_ERRORS:
        return None


def _decision_status(risk, day):
    if risk.acceptance is None:
        return "no_decision"
    if risk.superseded:
        return "superseded"
    if day < _instant(risk.acceptance["time"]).date():
        return "not_effective"
    if day > report_date(risk.acceptance["data"]["until"]):
        return "expired"
    return "accepted"


def _summary(m, key, risk, day):
    print(m["risk"].format(id=key, title=risk.details["title"], level=m[risk.assessment["level"]],
                           status=m[_decision_status(risk, day)]))
    due = risk.assessment["review_on"]
    print(m["review_overdue" if day > report_date(due) else "review_due"].format(date=due))


def _detail(m, key, risk, day, config, sources, scope):
    _summary(m, key, risk, day)
    print(m["description"].format(**risk.details))
    if risk.review:
        print(m["reviewed"].format(**risk.review, **risk.review["data"]))
    if risk.acceptance:
        print(m["decision"].format(**risk.acceptance, **risk.acceptance["data"]))
    if not risk.details["links"]:
        print(m["no_links"])
    cache = {}
    for link in risk.details["links"]:
        source, key = link.split(":")
        if source not in cache:
            cache[source] = _evidence(config, sources[source], scope) if source in sources else None
        records = cache[source]
        if records is None:
            print(m["source_unavailable"].format(ref=link))
        elif key not in records:
            print(m["link_missing"].format(ref=link))
        else:
            print(m["link"].format(ref=link, **records[key]))


def _error(m, key, code=1):
    print(m[key], file=sys.stderr)
    return code


def _run(args, m):
    operation = args.operation
    writing = operation in ACTIONS
    try:
        now = datetime.now(timezone.utc).date()
        day = now if args.as_of is None else report_date(args.as_of)
        if (writing and args.as_of is not None or operation != "list" and not _id(args.risk)):
            return _error(m, "invalid_arguments", 2)
        if writing:
            data = {field: value for field, value in vars(args).items() if value is not None and
                    field in DETAIL_FIELDS | {"level", "review_on", "reason", "decision", "until"}}
    except ValueError:
        return _error(m, "invalid_arguments", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        name, journal, readers, mode, scope, editors, acceptors, max_days, sources = load_solution(
            config, "events", "mode", "scope", "editors", "acceptors", "max_acceptance_days", "sources")
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(m, "denied")
        if (mode != MODE or not _id(scope) or not _text(name) or not isinstance(editors, list)
                or not all(isinstance(user, str) and user in readers for user in editors)
                or not isinstance(acceptors, dict) or not all(user in readers and valid_verifier(credential)
                    for user, credential in acceptors.items()) or type(max_days) is not int or max_days < 1
                or not isinstance(sources, dict) or not all(_id(source) for source in sources)):
            raise ValueError("Invalid risk register configuration")
        if writing and actor not in (acceptors if operation == "accept" else editors):
            return _error(m, "denied")
        sources = {source: _local_path(config, path) for source, path in sources.items()}
    except (*SOURCE_ERRORS, KeyError):
        return _error(m, "invalid_solution", 2)

    if writing:
        try:
            _validate(operation, data, now)
            if not _dates_allowed(operation, data, now, max_days):
                return _error(m, "date_window", 2)
        except ValueError:
            return _error(m, "invalid_change", 2)
        if any(link.split(":", 1)[0] not in sources for link in data.get("links", ())):
            return _error(m, "unknown_source", 2)
    try:
        events, risks = _history(config, journal, scope)
    except SOURCE_ERRORS:
        return _error(m, "journal_unavailable")
    if operation != "list":
        risk = risks.get(args.risk)
        if operation != "add" and risk is None:
            return _error(m, "unknown_risk")
        if operation == "add" and risk is not None:
            return _error(m, "duplicate_risk")

    print(m["heading"].format(name=name, date=day))
    print(m["boundary"])
    if operation == "list":
        if not risks:
            print(m["empty"])
        for key in sorted(risks):
            _summary(m, key, risks[key], day)
        return 0
    if operation == "show":
        _detail(m, args.risk, risk, day, config, sources, scope)
        return 0
    if operation == "update" and all(risk.details[field] == value for field, value in data.items()):
        return _error(m, "unchanged")
    if operation == "accept":
        _detail(m, args.risk, risk, day, config, sources, scope)
        print(m["preview"].format(**data), flush=True)
        failure = confirm_and_authenticate(m, acceptors[actor])
        if failure is not None:
            return _error(m, failure)
    try:
        failure = _append(config, journal, scope, len(events),
                          {"risk": args.risk, "action": ACTIONS[operation], "actor": actor, "data": data},
                          operation, max_days)
    except SOURCE_ERRORS:
        return _error(m, "journal_unavailable")
    if failure:
        return _error(m, failure)
    print(m[ACTIONS[operation]].format(id=args.risk))
    return 0


def main():
    language = "nl" if os.environ.get("RISKS_LANG") == "nl" else "en"
    messages = _read_json(Path(__file__).with_name("locales") / f"risks.{language}.json")

    class RiskParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = RiskParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--as-of")
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("list", "show", *ACTIONS):
        command = commands.add_parser(operation, add_help=False, allow_abbrev=False)
        command.add_argument("-h", "--help", action="help")
        if operation != "list":
            command.add_argument("risk")
        if operation in ("add", "update"):
            command.add_argument("--title", required=operation == "add")
            command.add_argument("--description", required=operation == "add")
            links = command.add_mutually_exclusive_group()
            links.add_argument("--link", dest="links", action="append", default=[] if operation == "add" else None)
            if operation == "update":
                links.add_argument("--clear-links", dest="links", action="store_const", const=[])
        if operation in ("add", "reassess"):
            command.add_argument("--level", choices=LEVELS, required=True)
            command.add_argument("--review-on", required=True)
        if operation in ("reassess", "accept"):
            command.add_argument("--reason", required=True)
        if operation == "accept":
            command.add_argument("--decision", required=True)
            command.add_argument("--until", required=True)
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
