"""Record synthetic change decisions; never execute a change or rollback."""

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
from hashlib import sha256
from pathlib import Path

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, solution_path
from snapshot import write_snapshot

MODE = "synthetic-test-only"
ID = r"[a-z][a-z0-9-]{0,63}"
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
# Command: (grant, prior states, allowed reasons).
DECISIONS = {
    "approve": ("review", ("pending",), ("ready", "risk-mitigated")),
    "reject": ("review", ("pending",), ("risk-unresolved", "plan-incomplete")),
    "schedule": ("schedule", ("approve",), ("capacity-available", "maintenance-window")),
    "succeed": ("outcome", ("schedule",), ("checks-passed",)),
    "fail": ("outcome", ("schedule",), ("checks-failed", "exercise-interrupted")),
    "approve-rollback": ("rollback", ("succeed", "fail"), ("restore-baseline",)),
    "decline-rollback": ("rollback", ("succeed", "fail"), ("baseline-intact", "rollback-risk")),
}
GRANTS = {grant for grant, _, _ in DECISIONS.values()}


@dataclass(frozen=True)
class _Solution:
    name: str
    source: Path
    journal: Path
    readers: frozenset
    scope: str
    operators: dict


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(ID, value) is not None


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 240 and value.isprintable() and value == value.strip()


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
        if not _identifier(key) or not isinstance(row, dict) or not _identifier(row.get("target")):
            raise ValueError("Invalid proposal")
        label = row.get("label")
        if not isinstance(label, dict) or label.keys() != {"en", "nl"} or not all(map(_text, label.values())):
            raise ValueError("Expected bilingual proposal labels")
        public[key] = {"target": row["target"], "label": label}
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


def _transition(history, windows, command, target, data):
    state = _command(history[-1]) if history else "pending"
    if command not in DECISIONS or state not in DECISIONS[command][1]:
        return "invalid_transition"
    if command == "schedule":
        start, end = _window(data)
        if any(start < other_end and other_start < end for other_start, other_end in windows.get(target, ())):
            return "window_conflict"
    return None


def _history(config, solution, proposals):
    if solution_path(solution.journal, config) != solution.journal:
        raise ValueError("Journal path changed")
    events = _read_json(solution.journal)
    if not isinstance(events, list):
        raise ValueError("Invalid change journal")
    histories, windows = {}, {}
    revisions = {key: _revision(row) for key, row in proposals.items()}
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
        if key not in proposals or event["revision"] != revisions[key]:
            raise ValueError("Invalid change revision")
        if (command not in DECISIONS or event["outcome"] != ("failed" if command == "fail" else "success")
                or data.keys() != ({"reason", "start", "end"} if command == "schedule" else {"reason"})
                or data["reason"] not in DECISIONS[command][2]):
            raise ValueError("Invalid decision data")
        target = proposals[key]["target"]
        history = histories.setdefault(key, [])
        if _transition(history, windows, command, target, data):
            raise ValueError("Invalid decision sequence")
        if command == "schedule":
            if _instant(data["start"]) <= time:
                raise ValueError("Not a future window at time of decision")
            windows.setdefault(target, []).append((data["start"], data["end"]))
        history.append(event)
    return events, histories, windows


def _record(config, solution, key, proposal, command, actor, data):
    fd = os.open(solution.journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if _load(config) != solution:
            return "changed"
        proposals = _proposals(config, solution)
        if proposals.get(key) != proposal:
            return "changed"
        events, histories, windows = _history(config, solution, proposals)
        failure = _transition(histories.get(key, ()), windows, command, proposal["target"], data)
        if failure:
            return failure
        now = datetime.now(timezone.utc)
        if command == "schedule" and _instant(data["start"]) <= now:
            return "future_window"
        events.append({"scope": solution.scope, "revision": _revision(proposal),
                       "actor": actor, "time": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "action": f"changes.{command}:{key}", "outcome": "failed" if command == "fail" else "success",
                       "data": data})
        write_snapshot(solution.journal, events)
    finally:
        os.close(fd)
    return None


def _describe(messages, key, proposal, history, lang, *, detail=False):
    state = _command(history[-1]) if history else "pending"
    print(messages["summary"].format(id=key, label=proposal["label"][lang], target=proposal["target"],
                                    state=messages[state]))
    if detail:
        for event in history:
            command = _command(event)
            print(messages["event"].format(actor=event["actor"], time=event["time"], decision=messages[command],
                                           reason=messages[event["data"]["reason"]]))
            if command == "schedule":
                print(messages["window"].format(**event["data"]))


def _run(args, messages, lang):
    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    command = args.command
    writing = command in DECISIONS
    try:
        config = Path(args.solution).resolve(strict=True)
        solution = _load(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        return error("invalid_solution", 2)
    operator = solution.operators.get(actor)
    if actor not in solution.readers or (writing and (operator is None or DECISIONS[command][0] not in operator["grants"])):
        return error("denied")
    try:
        proposals = _proposals(config, solution)
        _, histories, windows = _history(config, solution, proposals)
    except SOURCE_ERRORS:
        return error("unavailable")
    if command != "list" and args.change not in proposals:
        return error("unknown_change")
    if writing:
        data = {"reason": args.reason}
        if command == "schedule":
            data.update(start=args.start, end=args.end)
            try:
                _window(data)
            except ValueError:
                return error("invalid_window", 2)
            if _instant(args.start) <= datetime.now(timezone.utc):
                return error("future_window")
        failure = _transition(histories.get(args.change, ()), windows, command, proposals[args.change]["target"], data)
        if failure:
            return error(failure)

    print(messages["heading"].format(name=solution.name))
    print(messages["boundary"])
    if command == "list":
        if not proposals:
            print(messages["empty"])
        for key in sorted(proposals):
            _describe(messages, key, proposals[key], histories.get(key, ()), lang)
        return 0
    proposal = proposals[args.change]
    _describe(messages, args.change, proposal, histories.get(args.change, ()), lang, detail=True)
    if not writing:
        return 0

    print(messages["preview"].format(decision=messages[command], reason=messages[args.reason]))
    if command == "schedule":
        print(messages["window"].format(**data))
    sys.stdout.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    try:
        failure = _record(config, solution, args.change, proposal, command, actor, data)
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
            for command, (_, _, codes) in DECISIONS.items():
                options = "; ".join(f"{code}: {messages[code]}" for code in codes)
                reasons.append(f"  {command} — {messages[command]}\n    {options}")
            return messages["help"].format(reasons="\n".join(reasons)) + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", "show", *DECISIONS):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command != "list":
            sub.add_argument("change")
        if command in DECISIONS:
            sub.add_argument("--reason", choices=DECISIONS[command][2], required=True)
        if command == "schedule":
            sub.add_argument("--start", required=True)
            sub.add_argument("--end", required=True)
    return _run(parser.parse_args(), messages, lang)


if __name__ == "__main__":
    sys.exit(main())
