"""Solution-owned membership and relationship register for synthetic solutions."""

import argparse
import fcntl
import json
import os
import pwd
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from re import fullmatch
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, solution_path

MODE = "synthetic-test-only"
ROLES = ("administrator", "editor", "viewer")
KINDS = ("partner", "client", "community")
ADDED = "memberships.member.added"
ROLE = "memberships.member.role"
REMOVED = "memberships.member.removed"
LINKED = "memberships.relationship.linked"
ENDED = "memberships.relationship.ended"
COMMON = ("scope", "time", "actor", "action", "outcome", "reason")
SUBJECTS = {ADDED: ("member", "name", "role"), ROLE: ("member", "role", "previous"),
            REMOVED: ("member",), LINKED: ("relationship", "member", "organization", "kind"),
            ENDED: ("relationship",)}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)


def _object(value, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError("Invalid object fields")
    return value


def _text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip()


def _matches(value, pattern):
    return isinstance(value, str) and fullmatch(pattern, value) is not None


def _identifier(value):
    return _matches(value, r"[a-z][a-z0-9-]{0,63}")


def _json(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _validate(event, scope):
    action = event.get("action") if isinstance(event, dict) else None
    if action not in SUBJECTS:
        raise ValueError("Invalid membership event action")
    _object(event, *(set(COMMON) | set(SUBJECTS[action])))
    _instant(event["time"])
    if (event["scope"] != scope or event["outcome"] != "success" or not _text(event["actor"])
            or not _text(event["reason"])):
        raise ValueError("Invalid membership event")
    if action in (ADDED, ROLE, REMOVED):
        if not _identifier(event["member"]):
            raise ValueError("Invalid member ID")
    if action == ADDED and not (_text(event["name"]) and event["role"] in ROLES):
        raise ValueError("Invalid member")
    if action == ROLE and not (event["role"] in ROLES and event["previous"] in ROLES
                               and event["role"] != event["previous"]):
        raise ValueError("Invalid role change")
    if action in (LINKED, ENDED) and not _identifier(event["relationship"]):
        raise ValueError("Invalid relationship ID")
    if action == LINKED and not (_identifier(event["member"]) and _text(event["organization"])
                                 and event["kind"] in KINDS):
        raise ValueError("Invalid relationship")
    return event


def _events(config, path, scope):
    if solution_path(path, config) != path:
        raise ValueError("Journal must not be a symlink")
    try:
        events = _json(path)
    except FileNotFoundError:
        return []
    if not isinstance(events, list):
        raise ValueError("Invalid membership journal")
    return [_validate(event, scope) for event in events]


def _fold(events):
    """Replay the journal into current members and relationships; reject an impossible history."""
    members, relationships = {}, {}
    for event in events:
        action = event["action"]
        if action == ADDED:
            member = members.get(event["member"])
            if member is not None and member["status"] == "active":
                raise ValueError("Member added twice without removal")
            # Reuse of a removed ID starts a fresh membership; the old role never returns.
            members[event["member"]] = {"name": event["name"], "role": event["role"],
                                        "joined": event["time"], "status": "active"}
        elif action == ROLE:
            member = members.get(event["member"])
            if member is None or member["status"] != "active" or member["role"] != event["previous"]:
                raise ValueError("Role change without matching active member")
            member["role"] = event["role"]
        elif action == REMOVED:
            member = members.get(event["member"])
            if member is None or member["status"] != "active":
                raise ValueError("Removal without active member")
            member.update(status="removed", removed=event["time"], actor=event["actor"],
                          reason=event["reason"])
        elif action == LINKED:
            key = event["relationship"]
            member = members.get(event["member"])
            if key in relationships or member is None or member["status"] != "active":
                raise ValueError("Link without fresh ID and active member")
            relationships[key] = {"member": event["member"], "organization": event["organization"],
                                  "kind": event["kind"], "since": event["time"], "status": "active"}
        elif action == ENDED:
            relationship = relationships.get(event["relationship"])
            if relationship is None or relationship["status"] != "active":
                raise ValueError("End without active relationship")
            relationship.update(status="ended", ended=event["time"])
    return members, relationships


def _record(config, journal, scope, additions, expected):
    # Journal growth and the recorded change are one atomic step, as in the supplier review journal.
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events = _events(config, journal, scope)
        if len(events) != expected:
            return False
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        events.extend({**event, "scope": scope, "outcome": "success", "time": now} for event in additions)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump(events, file, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temp.replace(journal)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        os.close(directory)
    return True


def _show(messages, members, relationships):
    active = {key: row for key, row in members.items() if row["status"] == "active"}
    removed = {key: row for key, row in members.items() if row["status"] == "removed"}
    print(messages["members_heading"])
    if not active:
        print(messages["no_members"])
    for key, row in active.items():
        print(messages["member"].format(id=key, **row))
    if removed:
        print(messages["removed_heading"])
        for key, row in removed.items():
            print(messages["removed_member"].format(id=key, **row))
    print(messages["relationships_heading"])
    if not relationships:
        print(messages["no_relationships"])
    for key, row in relationships.items():
        print(messages["ended_relationship" if row["status"] == "ended" else "relationship"]
              .format(id=key, **row))


def _error(messages, key, code=1):
    print(messages[key], file=sys.stderr)
    return code


def _operation(args):
    choices = [("add", args.add), ("role", args.set_role), ("remove", args.remove_member),
               ("link", args.link), ("end", args.end_link)]
    selected = [(name, value) for name, value in choices if value is not None]
    if len(selected) != 1:
        return "multiple" if selected else None, None
    return selected[0]


def _valid(operation, value, reason):
    if not _text(reason):
        return False
    if operation == "add":
        return _identifier(value[0]) and _text(value[1]) and value[2] in ROLES
    if operation == "role":
        return _identifier(value[0]) and value[1] in ROLES
    if operation == "remove":
        return _identifier(value)
    if operation == "link":
        return _identifier(value[0]) and _identifier(value[1]) and _text(value[2]) and value[3] in KINDS
    return operation == "end" and _identifier(value)


def _run(args, messages):
    operation, value = _operation(args)
    if operation == "multiple" or (operation is None) != (args.reason is None) or (
            operation is not None and not _valid(operation, value, args.reason)):
        return _error(messages, "invalid_change", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        name, journal, readers, mode, scope, reviewers = load_solution(
            config, "events", "mode", "scope", "reviewers")
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers or (operation is not None and actor not in reviewers):
            return _error(messages, "denied")
        if mode != MODE or not _identifier(scope) or not _text(name) or not isinstance(reviewers, dict):
            raise ValueError("Invalid solution scope or reviewers")
        for user, credential in reviewers.items():
            if user not in readers or not valid_verifier(credential):
                raise ValueError("Invalid reviewer credential")
    except (*SOURCE_ERRORS, KeyError):
        return _error(messages, "invalid_solution", 2)

    try:
        events = _events(config, journal, scope)
        members, relationships = _fold(events)
    except SOURCE_ERRORS:
        return _error(messages, "journal_unavailable")

    if operation is None:
        print(messages["title"].format(name=name))
        print(messages["boundary"])
        if not members and not relationships:
            print(messages["empty"])
        _show(messages, members, relationships)
        return 0

    additions, preview = _plan(messages, operation, value, args.reason, members, relationships)
    if additions is None:
        return _error(messages, preview)
    print(messages["title"].format(name=name))
    print(messages["boundary"])
    print(preview)
    print(messages["reason"].format(reason=args.reason), flush=True)
    failure = confirm_and_authenticate(messages, reviewers[actor])
    if failure is not None:
        return _error(messages, failure)
    try:
        if not _record(config, journal, scope, [{"actor": actor, "reason": args.reason, **addition}
                                                for addition in additions], len(events)):
            return _error(messages, "conflict")
    except SOURCE_ERRORS:
        return _error(messages, "journal_unavailable")
    print(messages["recorded"])
    return 0


def _plan(messages, operation, value, reason, members, relationships):
    """Return (journal additions, preview text) or (None, error key) for the current state."""
    if operation == "add":
        key, name, role = value
        member = members.get(key)
        if member is not None and member["status"] == "active":
            return None, "already_active"
        return ([{"action": ADDED, "member": key, "name": name, "role": role}],
                messages["add_preview"].format(id=key, name=name, role=role))
    if operation == "role":
        key, role = value
        member = members.get(key)
        if member is None or member["status"] != "active":
            return None, "unknown_member"
        if member["role"] == role:
            return None, "no_change"
        return ([{"action": ROLE, "member": key, "role": role, "previous": member["role"]}],
                messages["role_preview"].format(id=key, previous=member["role"], role=role))
    if operation == "remove":
        member = members.get(value)
        if member is None or member["status"] != "active":
            return None, "unknown_member"
        linked = [key for key, row in relationships.items()
                  if row["status"] == "active" and row["member"] == value]
        return ([{"action": REMOVED, "member": value}]
                + [{"action": ENDED, "relationship": key} for key in linked],
                messages["remove_preview"].format(id=value, count=len(linked)))
    if operation == "link":
        key, member_key, organization, kind = value
        member = members.get(member_key)
        if key in relationships:
            return None, "relationship_exists"
        if member is None or member["status"] != "active":
            return None, "unknown_member"
        return ([{"action": LINKED, "relationship": key, "member": member_key,
                  "organization": organization, "kind": kind}],
                messages["link_preview"].format(id=key, member=member_key,
                                                organization=organization, kind=kind))
    relationship = relationships.get(value)
    if relationship is None or relationship["status"] != "active":
        return None, "unknown_relationship"
    return ([{"action": ENDED, "relationship": value}],
            messages["end_preview"].format(id=value, **relationship))


def main():
    language = "nl" if os.environ.get("MEMBERSHIPS_LANG") == "nl" else "en"
    messages = _json(Path(__file__).with_name("locales") / f"memberships.{language}.json")

    class MembershipParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = MembershipParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--add", nargs=3, metavar=("MEMBER", "NAME", "ROLE"))
    parser.add_argument("--set-role", nargs=2, metavar=("MEMBER", "ROLE"))
    parser.add_argument("--remove-member", metavar="MEMBER")
    parser.add_argument("--link", nargs=4, metavar=("RELATIONSHIP", "MEMBER", "ORGANIZATION", "KIND"))
    parser.add_argument("--end-link", metavar="RELATIONSHIP")
    parser.add_argument("--reason")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
