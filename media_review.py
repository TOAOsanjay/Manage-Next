"""Review synthetic media and dispatch it only to a solution's local test provider."""

import argparse
import hashlib
import json
import os
import pwd
import re
import stat
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from media_library import BULK, RECEIVE, RESULTS, LibraryItem
from media_library import EVENT_FIELDS as LIBRARY_FIELDS, GRANTS as LIBRARY_COMMANDS
from publication_provider import ProviderFailure, Publication, deliver
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
DIGEST = re.compile(r"[0-9a-f]{64}")
BITMAP = re.compile(rb"(?:[.#]{8}\n){8}")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
GRANTS = {"preview", "consent", "review", "publish", "audit"}
COMMAND_GRANT = {"preview": "preview", "consent": "consent", "withdraw": "consent",
                 "approve": "review", "reject": "review", "publish": "publish", "audit": "audit"}
EVENT_FIELDS = {"preview": {"digest"}, "consent": {"digest", "destination"}, "withdraw": set(),
                "approve": set(), "reject": set(), "publish": {"result", "receipt"}}
LIBRARY_GRANTS = set(LIBRARY_COMMANDS.values()) | set(RECEIVE.values())
BITMAP_ACTIONS = {"preview", "consent", "approve", "publish", "download", "share", "rehearse"}
PRIOR = {"consent": ("pending",), "approve": ("consented",), "reject": ("pending", "consented"),
         "publish": ("approved",), "withdraw": ("consented", "approved", "rejected",
                                                 "published", "refused", "failed")}


@dataclass(frozen=True)
class _Solution:
    name: str
    journal: Path
    readers: frozenset
    scope: str
    destinations: dict
    items: dict
    operators: dict
    library: bool


@dataclass
class _ItemState:
    state: str = "pending"
    revision: int = 0
    consent: dict | None = None
    owner: str | None = None
    library: LibraryItem = field(default_factory=LibraryItem)


def _matches(value, pattern=ID):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _identity(value):
    return isinstance(value, str) and value.isprintable() and value == value.strip()


def _load(config):
    name, journal, readers, mode, scope, destinations, items, operators, library = load_solution(
        config, "journal", "mode", "scope", "destinations", "items", "operators", optional=("library",))
    if (mode != "synthetic-test-only" or (library is not None and type(library) is not bool)
            or not _matches(scope) or not _identity(name)
            or not all(map(_identity, readers)) or not isinstance(destinations, dict) or not destinations
            or not isinstance(items, dict) or not isinstance(operators, dict)):
        raise ValueError("Invalid media solution")
    for key, destination in destinations.items():
        if (not _matches(key) or not isinstance(destination, dict)
                or destination.keys() != {"provider", "behavior"} or destination["provider"] != "local-test"
                or destination["behavior"] not in ("accept", "refuse", "fail")):
            raise ValueError("Invalid local destination")
    for key, item in items.items():
        if (not _matches(key) or not isinstance(item, dict) or item.keys() != {"owner", "bitmap", "destinations"}
                or not _identity(item["owner"]) or not isinstance(item["bitmap"], str)
                or not isinstance(item["destinations"], list) or not item["destinations"]
                or not all(_matches(dest) and dest in destinations for dest in item["destinations"])):
            raise ValueError("Invalid media item")
        path = Path(item["bitmap"])
        if path.is_absolute() or ".." in path.parts or path.suffix != ".bitmap":
            raise ValueError("Invalid bitmap path")
    grants = GRANTS | LIBRARY_GRANTS if library else GRANTS
    for actor, operator in operators.items():
        if (actor not in readers or not isinstance(operator, dict) or operator.keys() != {"grants", "credential"}
                or not isinstance(operator["grants"], list)
                or not all(isinstance(grant, str) and grant in grants for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid media operator")
    return _Solution(name, journal, readers, scope, destinations, items, operators, bool(library))


def _bitmap(config, item):
    path = solution_path(config.parent / item["bitmap"], config)
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a bitmap file")
    with path.open("rb") as file:
        pixels = file.read(73)
    if not BITMAP.fullmatch(pixels):
        raise ValueError("Expected an 8 × 8 synthetic bitmap")
    return pixels.decode("ascii"), hashlib.sha256(pixels).hexdigest()


def _publication(scope, key, state, pixels=None):
    return Publication(scope, state.consent["destination"], key, {"pixels": pixels})


def _library_event(state, previews, key, command, actor, data):
    if command in ("share", "download") and not _matches(data["digest"], DIGEST):
        raise ValueError("Invalid library digest")
    if command in ("share", "revoke") and not _identity(data["recipient"]):
        raise ValueError("Invalid library recipient")
    if command == "share" and (actor == data["recipient"] or previews.get((key, actor)) != data["digest"]):
        raise ValueError("Invalid sharing consent")
    if command == "rehearse" and (state.state != "approved" or data["result"] not in RESULTS):
        raise ValueError("Invalid rehearsal outcome")
    state.library.apply(command, actor, data)
    if command != "download":
        state.revision += 1


def _history(config, solution):
    path = solution.journal
    if solution_path(path, config) != path or not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Invalid media journal path")
    with path.open(encoding="utf-8") as file:
        journal = json.load(file, object_pairs_hook=unique_keys)
    if (not isinstance(journal, dict) or journal.keys() != {"scope", "events"}
            or journal["scope"] != solution.scope or not isinstance(journal["events"], list)):
        raise ValueError("Invalid or foreign media journal")
    states, previews = {}, {}
    fields = EVENT_FIELDS | LIBRARY_FIELDS if solution.library else EVENT_FIELDS
    for event in journal["events"]:
        if not isinstance(event, dict) or event.keys() != {"key", "command", "actor", "time", "data"}:
            raise ValueError("Invalid media event")
        key, command, actor, data = (event[field] for field in ("key", "command", "actor", "data"))
        _instant(event["time"])
        if (not _matches(key) or not _identity(actor) or not isinstance(command, str) or command not in fields
                or not isinstance(data, dict) or data.keys() != fields[command]):
            raise ValueError("Invalid media event data")
        if key not in states:
            states[key] = _ItemState()
        state = states[key]
        if command in LIBRARY_FIELDS:
            _library_event(state, previews, key, command, actor, data)
            continue
        if state.library.archived and command != "withdraw":
            raise ValueError("Invalid archived media action")
        if command == "preview":
            if not _matches(data["digest"], DIGEST):
                raise ValueError("Invalid preview digest")
            previews[key, actor] = data["digest"]
            continue
        if state.state not in PRIOR[command]:
            raise ValueError("Invalid media decision sequence")
        if command == "consent":
            if (not _matches(data["destination"]) or not _matches(data["digest"], DIGEST)
                    or previews.get((key, actor)) != data["digest"]):
                raise ValueError("Invalid media consent")
            state.consent, state.owner = data, actor
        if command == "approve" and (actor == state.owner or previews.get((key, actor)) != state.consent["digest"]):
            raise ValueError("Invalid media review")
        if command == "withdraw" and (state.consent is None or actor != state.owner):
            raise ValueError("Invalid media withdrawal")
        if command == "publish":
            result = data["result"]
            if result not in ("published", "refused", "failed") or data["receipt"] != (
                    _publication(solution.scope, key, state).receipt if result == "published" else None):
                raise ValueError("Invalid media delivery")
            state.state = result
            state.library.delivery = data
        else:
            state.state = {"consent": "consented", "approve": "approved", "reject": "rejected",
                           "withdraw": "withdrawn"}[command]
        state.revision += 1
    return journal, states, previews


def _grants(solution, actor):
    operator = solution.operators.get(actor)
    return operator["grants"] if operator else ()


def _share_for(item, state, actor):
    share = state.library.shares.get(actor)
    return share if share and share[0] == item["owner"] else None


def _direct_access(item, actor, grants, command):
    return command in grants and (command == "preview" or actor == item["owner"])


def _refusal(args, solution, item, state, actor):
    command = args.command
    if solution.library:
        library, recipient = state.library, getattr(args, "recipient", None)
        if command in RECEIVE:
            grants = _grants(solution, actor)
            if not (_direct_access(item, actor, grants, command)
                    or (RECEIVE[command] in grants and _share_for(item, state, actor))):
                return "denied"
        if command in ("share", "revoke") and actor != item["owner"]:
            return "denied"
        if command == "share" and (recipient == actor or not any(
                permission in _grants(solution, recipient) for permission in RECEIVE.values())):
            return "recipient_unavailable"
        if command in LIBRARY_COMMANDS:
            if command == "rehearse" and (state.state != "approved" or state.owner != item["owner"]
                    or state.consent["destination"] not in item["destinations"]):
                return "invalid_transition"
            return None if library.transition(command, actor, recipient) else "invalid_transition"
        if library.archived and command != "withdraw":
            return "invalid_transition"
        if command in ("approve", "publish") and state.consent and state.owner != item["owner"]:
            return "denied"
    if command == "preview":
        return None
    if args.revision != state.revision:
        return "changed"
    if command == "withdraw":
        if state.owner != actor:
            return "denied"
    elif command == "consent" and item["owner"] != actor:
        return "denied"
    elif command in ("approve", "reject") and actor in (item["owner"], state.owner):
        return "independent"
    if state.state not in PRIOR[command] or (command == "withdraw" and state.consent is None):
        return "invalid_transition"
    if command in ("consent", "approve", "publish"):
        destination = state.consent["destination"] if command == "publish" else args.destination
        if destination not in item["destinations"]:
            return "invalid_destination"
        if command == "approve" and destination != state.consent["destination"]:
            return "different_destination"
    return None


def _check_media(args, solution, item, state, previews, actor, digest):
    command = args.command
    if solution.library and command in RECEIVE and not _direct_access(item, actor, _grants(solution, actor), command):
        if _share_for(item, state, actor) != (item["owner"], digest):
            return "denied"
    if command in ("approve", "publish", "rehearse") and state.consent["digest"] != digest:
        return "media_changed"
    if command in ("consent", "approve", "share") and previews.get((args.key, actor)) != digest:
        return "preview_required"
    return None


def _event(key, command, actor, data):
    now = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return {"key": key, "command": command, "actor": actor, "time": now, "data": data}


def _save(solution, journal):
    # A private setgid directory lets distinct operators share the journal across replacements.
    write_snapshot(solution.journal, journal, mode=solution.journal.stat().st_mode & 0o660)


def _deliver(solution, key, state, pixels):
    request = _publication(solution.scope, key, state, pixels)
    try:
        receipt = deliver(request, solution.destinations[request.channel]["behavior"])
    except ProviderFailure:
        return {"result": "failed", "receipt": None}
    return {"result": "published" if receipt is not None else "refused", "receipt": receipt}


def _commit(config, solution, args, actor, expected_digest, expected_revision):
    command, key = args.command, args.key
    with locked_directory(config.parent):
        if _load(config) != solution:
            return "changed", None, None
        journal, states, previews = _history(config, solution)
        item, state = solution.items[key], states.get(key) or _ItemState()
        if expected_revision is not None and state.revision != expected_revision:
            return "changed", None, None
        failure = _refusal(args, solution, item, state, actor)
        if failure:
            return failure, None, None
        data, pixels = {}, None
        if command in BITMAP_ACTIONS:
            pixels, digest = _bitmap(config, item)
            if expected_digest is not None and expected_digest != digest:
                return "media_changed", None, None
            failure = _check_media(args, solution, item, state, previews, actor, digest)
            if failure:
                return failure, None, None
            if command in ("preview", "consent", "download", "share"):
                data["digest"] = digest
        if command == "consent":
            data["destination"] = args.destination
        elif command in ("share", "revoke"):
            data["recipient"] = args.recipient
        elif command in ("publish", "rehearse"):
            data = _deliver(solution, key, state, pixels)
            if command == "rehearse":
                del data["receipt"]
        journal["events"].append(_event(key, command, actor, data))
        _save(solution, journal)
        return None, data, pixels


def _bulk(config, solution, args, actor, operator, states, messages):
    keys = dict.fromkeys(args.keys)
    eligible = {}
    outcomes = {}
    for key in keys:
        state = states.get(key) or _ItemState()
        if key not in solution.items:
            outcomes[key] = "unknown"
        elif not state.library.transition(args.command, actor, None):
            outcomes[key] = "invalid_transition"
        else:
            eligible[key] = state.revision

    if eligible:
        print(messages["boundary"])
        print(messages["action"].format(command=messages[args.command], id=", ".join(eligible)), flush=True)
        failure = confirm_and_authenticate(messages, operator["credential"])
        if failure:
            print(messages[failure], file=sys.stderr)
            return 1
        with locked_directory(config.parent):
            if _load(config) != solution:
                print(messages["changed"], file=sys.stderr)
                return 1
            journal, current, _ = _history(config, solution)
            for key, revision in eligible.items():
                state = current.get(key)
                if (state.revision if state else 0) != revision:
                    outcomes[key] = "changed"
                else:
                    journal["events"].append(_event(key, args.command, actor, {}))
            if len(outcomes) < len(keys):
                _save(solution, journal)
    for key in keys:
        if key in outcomes:
            print(messages["bulk_failure"].format(id=key, reason=messages[outcomes[key]]), file=sys.stderr)
        else:
            print(messages["recorded"].format(id=key, command=messages[args.command]))
    return int(bool(outcomes))


def _describe_library(messages, item, state, actor):
    library = state.library
    print(messages["library_status"].format(owner=item["owner"], curation=messages[
        "archived" if library.archived else "active"], work=messages[
        "planned" if actor in library.planned else "not_planned"]))
    if library.delivery is not None:
        print(messages["delivery_state"].format(result=messages[library.delivery["result"]]))
    if actor in library.rehearsals:
        print(messages["rehearsal_state"].format(result=messages[f"rehearsal_{library.rehearsals[actor]}"]))
    if actor == item["owner"]:
        recipients = sorted(recipient for recipient, (owner, _) in library.shares.items() if owner == actor)
        if recipients:
            print(messages["sharing_state"].format(recipients=", ".join(recipients)))


def _run(args, messages):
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
    grant = COMMAND_GRANT.get(command) or LIBRARY_COMMANDS.get(command)
    grants = _grants(solution, actor)
    if actor not in solution.readers or (command in LIBRARY_COMMANDS and not solution.library):
        return error("denied")
    if grant and grant not in grants and not (solution.library and RECEIVE.get(command) in grants):
        return error("denied")
    try:
        journal, states, previews = _history(config, solution)
    except SOURCE_ERRORS:
        return error("unavailable")
    if command == "audit":
        events = [{"time": event["time"], "actor": event["actor"],
                   "action": f"media.{event['command']}.{event['key']}",
                   "outcome": "failed" if event["data"].get("result") in ("refused", "failed") else "success"}
                  for event in journal["events"]]
        print(json.dumps(events, ensure_ascii=False))
        return 0
    if command == "list":
        print(messages["library_heading" if solution.library else "heading"].format(name=solution.name))
        print(messages["boundary"])
        for key, item in sorted(solution.items.items()):
            state = states.get(key) or _ItemState()
            print(messages["summary"].format(id=key, state=messages[state.state], revision=state.revision,
                                             choices=", ".join(item["destinations"])))
            if state.consent is not None:
                print(messages["consented_destination"].format(destination=state.consent["destination"]))
            if solution.library:
                _describe_library(messages, item, state, actor)
        if not solution.items:
            print(messages["empty"])
        return 0

    if command in BULK:
        try:
            return _bulk(config, solution, args, actor, operator, states, messages)
        except SOURCE_ERRORS:
            return error("unavailable")

    key = args.key
    item = solution.items.get(key)
    if item is None:
        return error("unknown")
    state = states.get(key) or _ItemState()
    failure = _refusal(args, solution, item, state, actor)
    if failure:
        return error(failure)
    digest = None
    if command in ("consent", "approve", "publish") or (solution.library and command in BITMAP_ACTIONS):
        try:
            _, digest = _bitmap(config, item)
        except SOURCE_ERRORS:
            return error("media_unavailable")
        failure = _check_media(args, solution, item, state, previews, actor, digest)
        if failure:
            return error(failure)
    notice = sys.stderr if command == "download" else sys.stdout
    print(messages["boundary"], file=notice)
    print(messages["action"].format(command=messages[command], id=key), file=notice)
    if hasattr(args, "recipient"):
        print(messages["selected_recipient"].format(recipient=args.recipient), file=notice)
    destination = getattr(args, "destination", None)
    if command in ("publish", "rehearse") and state.consent:
        destination = state.consent["destination"]
    if destination is not None:
        print(messages["selected_destination"].format(destination=destination), file=notice)
    notice.flush()
    failure = confirm_and_authenticate(messages, operator["credential"])
    if failure:
        return error(failure)
    try:
        failure, data, pixels = _commit(config, solution, args, actor, digest,
                                        state.revision if solution.library else None)
    except SOURCE_ERRORS:
        return error("unavailable")
    if failure:
        return error(failure)
    if command in RECEIVE:
        print(pixels, end="")
    elif command == "publish":
        if data["receipt"] is None:
            return error(f"delivery_{data['result']}")
        print(messages["receipt"].format(receipt=data["receipt"]))
    elif command == "rehearse":
        print(messages["rehearsal_state"].format(result=messages[f"rehearsal_{data['result']}"]))
        return int(data["result"] != "published")
    else:
        print(messages["recorded"].format(id=key, command=messages[command]))
    return 0


def _argument_id(value):
    if not _matches(value):
        raise argparse.ArgumentTypeError
    return value


def _argument_identity(value):
    if not _identity(value):
        raise argparse.ArgumentTypeError
    return value


def main():
    lang = "nl" if os.environ.get("MEDIA_REVIEW_LANG") == "nl" else "en"
    with (Path(__file__).with_name("locales") / f"media-review.{lang}.json").open(encoding="utf-8") as file:
        messages = json.load(file)

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("list", *COMMAND_GRANT, *LIBRARY_COMMANDS):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command in BULK:
            sub.add_argument("keys", nargs="+", type=_argument_id)
        elif command not in ("list", "audit"):
            sub.add_argument("key")
        if command in PRIOR:
            sub.add_argument("--revision", required=True, type=int)
        if command in ("consent", "approve"):
            sub.add_argument("--destination", required=True)
        if command in ("share", "revoke"):
            sub.add_argument("recipient", type=_argument_identity)
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
