"""Maintain synthetic change dossiers; never execute a change or rollback."""

import argparse
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot

MODE = "synthetic-test-only"
ID = r"[a-z][a-z0-9-]{0,63}"
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
# Write command: (grant, prior states, allowed reasons).
WRITES = {
    "create": ("dossier", (), ()),
    "note": ("dossier", (), ()),
    "link": ("dossier", (), ()),
    "approve": ("review", ("pending",), ("ready", "risk-mitigated")),
    "reject": ("review", ("pending",), ("risk-unresolved", "plan-incomplete")),
    "schedule": ("schedule", ("approve",), ("capacity-available", "maintenance-window")),
    "succeed": ("outcome", ("schedule",), ("checks-passed",)),
    "fail": ("outcome", ("schedule",), ("checks-failed", "exercise-interrupted")),
    "approve-rollback": ("rollback", ("succeed", "fail"), ("restore-baseline",)),
    "decline-rollback": ("rollback", ("succeed", "fail"), ("baseline-intact", "rollback-risk")),
    "post-review": ("post-review", ("succeed", "fail", "approve-rollback", "decline-rollback"), ()),
    "close": ("close", ("post-review",), ()),
}
GRANTS = {grant for grant, _, _ in WRITES.values()}
ANNOTATIONS = {"note", "link"}
FORM_FIELDS = {
    "create": ("target", "label-en", "label-nl"),
    "note": ("text",),
    "link": ("url",),
    "post-review": ("summary",),
}
WINDOW_COMMANDS = {"schedule", "check-window"}


@dataclass(frozen=True)
class _Solution:
    name: str
    source: Path
    journal: Path
    readers: frozenset
    scope: str
    operators: dict


@dataclass
class _Dossier:
    proposal: dict
    revision: str
    state: str = "pending"
    history: list = field(default_factory=list)

    def append(self, command, event):
        self.history.append(event)
        if command not in ANNOTATIONS and command != "create":
            self.state = command


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(ID, value) is not None


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 240 and value.isprintable() and value == value.strip()


def _proposal(row):
    label = row.get("label")
    if not _identifier(row.get("target")):
        raise ValueError("Invalid change target")
    if not isinstance(label, dict) or label.keys() != {"en", "nl"} or not all(map(_text, label.values())):
        raise ValueError("Expected bilingual dossier labels")
    return {"target": row["target"], "label": label}


def _link(value):
    if not _text(value) or "\\" in value or any(char.isspace() for char in value):
        return False
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        return False
    return url.scheme == "https" and bool(url.hostname) and url.username is None and port != 0


def _read_json(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _load(config):
    name, journal, readers, mode, scope, source, operators = load_solution(
        config, "events", "mode", "scope", "proposals", "operators")
    if (mode != MODE or not _identifier(scope) or not _text(name) or not _text(source)
            or not isinstance(operators, dict)):
        raise ValueError("Invalid change register configuration")
    relative = Path(source)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Expected a local proposal source")
    source = solution_path(config.parent / relative, config)
    if source == journal or not all(
            user in readers and _text(user) and isinstance(entry, dict)
            and entry.keys() == {"grants", "credential"} and isinstance(entry["grants"], list)
            and all(isinstance(grant, str) and grant in GRANTS for grant in entry["grants"])
            and valid_verifier(entry["credential"]) for user, entry in operators.items()):
        raise ValueError("Invalid change operator configuration")
    return _Solution(name, source, journal, readers, scope, operators)


def _proposals(config, solution):
    if solution_path(solution.source, config) != solution.source:
        raise ValueError("Proposal path changed")
    data = _read_json(solution.source)
    if (not isinstance(data, dict) or data.keys() != {"mode", "scope", "proposals"}
            or data["mode"] != MODE or data["scope"] != solution.scope or not isinstance(data["proposals"], dict)):
        raise ValueError("Invalid proposal source")
    public = {}
    for key, row in data["proposals"].items():
        if not _identifier(key) or not isinstance(row, dict):
            raise ValueError("Invalid proposal")
        public[key] = _proposal(row)
    return public


def _revision(proposal):
    return sha256(json.dumps(proposal, sort_keys=True).encode("ascii")).hexdigest()


def _window(data):
    start, end = data["start"], data["end"]
    if _instant(start) >= _instant(end):
        raise ValueError("Expected a positive window")
    return start, end


def _command(event):
    return event["action"].removeprefix("changes.").partition(":")[0]


def _overlaps(windows, target, data):
    start, end = data["start"], data["end"]
    return any(start < other_end and other_start < end for other_start, other_end in windows.get(target, ()))


def _transition(dossier, windows, command, data):
    if command == "create":
        return "duplicate_change" if dossier is not None else None
    if dossier is None:
        return "unknown_change"
    state = dossier.state
    if command in ANNOTATIONS:
        return "invalid_transition" if state in ("reject", "close") else None
    if state not in WRITES[command][1]:
        if command == "post-review" and state in ("pending", "approve", "schedule"):
            return "outcome_required"
        if command == "close" and state not in ("reject", "close"):
            return "review_required"
        return "invalid_transition"
    if command == "schedule" and _overlaps(windows, dossier.proposal["target"], data):
        return "window_conflict"
    return None


def _validate_data(command, data):
    if command == "create":
        if data.keys() != {"target", "label"}:
            raise ValueError("Invalid dossier")
        _proposal(data)
    elif command in FORM_FIELDS:
        (key,) = FORM_FIELDS[command]
        valid = _link if command == "link" else _text
        if data.keys() != {key} or not valid(data[key]):
            raise ValueError("Invalid dossier content")
    elif command == "close":
        if data:
            raise ValueError("Unexpected closure data")
    else:
        if (data.keys() != ({"reason", "start", "end"} if command == "schedule" else {"reason"})
                or data["reason"] not in WRITES[command][2]):
            raise ValueError("Invalid decision data")
        if command == "schedule":
            _window(data)


def _history(config, solution, proposals):
    if solution_path(solution.journal, config) != solution.journal:
        raise ValueError("Journal path changed")
    events = _read_json(solution.journal)
    if not isinstance(events, list):
        raise ValueError("Invalid change journal")
    dossiers = {key: _Dossier(row, _revision(row)) for key, row in proposals.items()}
    windows = {}
    for event in events:
        if not isinstance(event, dict) or event.keys() != {
                "scope", "revision", "actor", "time", "action", "outcome", "data"}:
            raise ValueError("Invalid change event")
        action, data = event["action"], event["data"]
        time = _instant(event["time"])
        if (event["scope"] != solution.scope or not _text(event["actor"]) or not isinstance(action, str)
                or not action.startswith("changes.") or not isinstance(data, dict)):
            raise ValueError("Invalid change event")
        command, _, key = action.removeprefix("changes.").partition(":")
        if (command not in WRITES or not _identifier(key)
                or event["outcome"] != ("failed" if command == "fail" else "success")):
            raise ValueError("Invalid change action")
        _validate_data(command, data)
        dossier = dossiers.get(key)
        if _transition(dossier, windows, command, data):
            raise ValueError("Invalid change sequence")
        if command == "create":
            dossier = dossiers[key] = _Dossier(data, _revision(data))
        if event["revision"] != dossier.revision:
            raise ValueError("Invalid change revision")
        if command == "schedule":
            if _instant(data["start"]) <= time:
                raise ValueError("Not a future window at time of decision")
            windows.setdefault(dossier.proposal["target"], []).append((data["start"], data["end"]))
        dossier.append(command, event)
    return events, dossiers, windows


def _record(config, solution, key, preview, command, actor, data):
    with locked_directory(solution.journal.parent):
        if _load(config) != solution:
            return "changed"
        events, dossiers, windows = _history(config, solution, _proposals(config, solution))
        dossier = dossiers.get(key)
        if preview is not None and (dossier is None or dossier.revision != preview.revision):
            return "changed"
        failure = _transition(dossier, windows, command, data)
        if failure:
            return failure
        if preview is not None and command not in ANNOTATIONS and len(dossier.history) != len(preview.history):
            return "changed"
        revision = _revision(data) if command == "create" else dossier.revision
        now = datetime.now(timezone.utc)
        if command == "schedule" and _instant(data["start"]) <= now:
            return "future_window"
        events.append({"scope": solution.scope, "revision": revision,
                       "actor": actor, "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "action": f"changes.{command}:{key}", "outcome": "failed" if command == "fail" else "success",
                       "data": data})
        write_snapshot(solution.journal, events)
    return None


def _details(messages, command, data, lang, *, preview=False):
    if "reason" in data:
        print(messages["reason"].format(value=messages[data["reason"]]))
    if command == "schedule":
        print(messages["window"].format(**data))
    elif command in ANNOTATIONS or command == "post-review":
        print(messages["content"].format(value=data[FORM_FIELDS[command][0]]))
    elif command == "create" and preview:
        other = "nl" if lang == "en" else "en"
        print(messages["label"].format(language=other, value=data["label"][other]))


def _summary(messages, key, proposal, state, lang):
    print(messages["summary"].format(id=key, label=proposal["label"][lang], target=proposal["target"],
                                    state=messages[state]))


def _describe(messages, key, dossier, lang, *, detail=False):
    _summary(messages, key, dossier.proposal, dossier.state, lang)
    if detail:
        for event in dossier.history:
            command = _command(event)
            print(messages["event"].format(actor=event["actor"], time=event["time"], decision=messages[command]))
            _details(messages, command, event["data"], lang)


def _run(args, messages, lang):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    command = args.command
    writing = command in WRITES
    try:
        config = Path(args.solution).resolve(strict=True)
        solution = _load(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    operator = solution.operators.get(actor)
    if actor not in solution.readers or (writing and (operator is None or WRITES[command][0] not in operator["grants"])):
        return error("denied")
    try:
        _, dossiers, windows = _history(config, solution, _proposals(config, solution))
    except SOURCE_ERRORS:
        return error("unavailable")
    dossier = dossiers.get(args.change) if command != "list" else None
    if command not in ("list", "create") and dossier is None:
        return error("unknown_change")
    data = {}
    if command in WINDOW_COMMANDS:
        data.update(start=args.start, end=args.end)
        try:
            _window(data)
        except ValueError:
            return error("invalid_window", 2)
        if _instant(args.start) <= datetime.now(timezone.utc):
            return error("future_window")
    if command == "check-window":
        if _overlaps(windows, dossier.proposal["target"], data):
            return error("window_conflict")
        print(messages["window_clear"])
        return 0
    if writing:
        if command == "create":
            data = {"target": args.target, "label": {"en": args.label_en, "nl": args.label_nl}}
            if not _identifier(args.change):
                return error("invalid_content", 2)
        elif command in FORM_FIELDS:
            (key,) = FORM_FIELDS[command]
            data[key] = getattr(args, key)
        elif WRITES[command][2]:
            data["reason"] = args.reason
        try:
            _validate_data(command, data)
        except ValueError:
            return error("invalid_link" if command == "link" else "invalid_content", 2)
        failure = _transition(dossier, windows, command, data)
        if failure:
            return error(failure)

    print(messages["heading"].format(name=solution.name))
    print(messages["boundary"])
    if command == "list":
        if not dossiers:
            print(messages["empty"])
        for key in sorted(dossiers):
            _describe(messages, key, dossiers[key], lang)
        return 0
    if command == "create":
        _summary(messages, args.change, data, "pending", lang)
    else:
        _describe(messages, args.change, dossier, lang, detail=True)
    if not writing:
        return 0

    print(messages["preview"].format(decision=messages[command]))
    _details(messages, command, data, lang, preview=True)
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    try:
        failure = _record(config, solution, args.change, dossier, command, actor, data)
    except SOURCE_ERRORS:
        return error("unavailable")
    if failure:
        return error(failure)
    print(messages["recorded"].format(decision=messages[command], id=args.change))
    return 0


def main():
    lang = "nl" if os.environ.get("CHANGES_LANG") == "nl" else "en"
    messages = _read_json(Path(__file__).with_name("locales") / f"changes.{lang}.json")

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            reasons = []
            for command, (_, _, codes) in WRITES.items():
                if codes:
                    options = "; ".join(f"{code}: {messages[code]}" for code in codes)
                    reasons.append(f"  {command} — {messages[command]}\n    {options}")
            return messages["help"].format(reasons="\n".join(reasons)) + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", "check-window", *WRITES):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command != "list":
            sub.add_argument("change")
        grant = WRITES.get(command)
        if grant and grant[2]:
            sub.add_argument("--reason", choices=grant[2], required=True)
        for option in FORM_FIELDS.get(command, ()):
            sub.add_argument(f"--{option}", required=True)
        if command in WINDOW_COMMANDS:
            sub.add_argument("--start", required=True)
            sub.add_argument("--end", required=True)
    return _run(parser.parse_args(), messages, lang)


if __name__ == "__main__":
    sys.exit(main())
