"""Governance register of verification decisions and time-bounded exceptions."""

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
REGISTERED = "verification.subject.registered"
APPROVED = "verification.decision.approved"
DENIED = "verification.decision.denied"
GRANTED = "verification.exception.granted"
REVOKED = "verification.exception.revoked"
COMMON = ("scope", "time", "actor", "action", "outcome", "reason")
SUBJECTS = {REGISTERED: ("subject", "name"), APPROVED: ("subject",), DENIED: ("subject",),
            GRANTED: ("subject", "expires"), REVOKED: ("subject", "expires")}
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
        raise ValueError("Invalid verification event action")
    _object(event, *(set(COMMON) | set(SUBJECTS[action])))
    _instant(event["time"])
    if (event["scope"] != scope or event["outcome"] != "success" or not _text(event["actor"])
            or not _text(event["reason"])):
        raise ValueError("Invalid verification event")
    if not _identifier(event["subject"]):
        raise ValueError("Invalid subject ID")
    if action == REGISTERED and not _text(event["name"]):
        raise ValueError("Invalid subject name")
    if action in (GRANTED, REVOKED):
        _instant(event["expires"])
    return event


def _events(config, path, scope):
    if solution_path(path, config) != path:
        raise ValueError("Journal must not be a symlink")
    try:
        events = _json(path)
    except FileNotFoundError:
        return []
    if not isinstance(events, list):
        raise ValueError("Invalid verification journal")
    return [_validate(event, scope) for event in events]


def _fold(events):
    """Replay the journal into subjects and exception slots; reject an impossible history.

    Fold rules use only journal data, so replays stay deterministic: a grant is
    refused when an earlier grant was still unexpired at the grant's own time,
    and a revocation is refused unless the exception was unexpired then.
    Expiry against the current clock is enforced at read and plan time only.
    """
    subjects, exceptions = {}, {}
    for event in events:
        action, key = event["action"], event["subject"]
        if action == REGISTERED:
            subject = subjects.get(key)
            if subject is not None and subject["status"] != "denied":
                raise ValueError("Subject registered twice without denial")
            # Re-registration after denial starts a fresh request; the old exception never returns.
            subjects[key] = {"name": event["name"], "status": "pending", "requested": event["time"]}
            exceptions.pop(key, None)
        elif action in (APPROVED, DENIED):
            subject = subjects.get(key)
            if subject is None or subject["status"] != "pending":
                raise ValueError("Decision without pending subject")
            subject.update(status="verified" if action == APPROVED else "denied",
                           decided=event["time"], actor=event["actor"], reason=event["reason"])
        elif action == GRANTED:
            subject = subjects.get(key)
            if subject is None or subject["status"] != "pending":
                raise ValueError("Exception without pending subject")
            previous = exceptions.get(key)
            if (previous is not None and previous["status"] == "granted"
                    and previous["expires"] > event["time"]):
                raise ValueError("Overlapping exception grant")
            exceptions[key] = {"status": "granted", "expires": event["expires"],
                               "granted": event["time"], "actor": event["actor"],
                               "reason": event["reason"]}
        elif action == REVOKED:
            previous = exceptions.get(key)
            if (previous is None or previous["status"] != "granted"
                    or previous["expires"] <= event["time"]):
                raise ValueError("Revocation without active exception")
            previous.update(status="revoked", revoked=event["time"],
                            actor=event["actor"], reason=event["reason"])
    return subjects, exceptions


def _record(config, journal, scope, additions, expected):
    # Journal growth and the recorded change are one atomic step, as in the membership register.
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


def _show(messages, subjects, exceptions, now):
    print(messages["subjects_heading"])
    if not subjects:
        print(messages["no_subjects"])
    for key, row in subjects.items():
        if row["status"] == "pending":
            print(messages["subject_pending"].format(id=key, **row))
        else:
            print(messages[f"subject_{row['status']}"].format(id=key, **row))
    print(messages["exceptions_heading"])
    if not exceptions:
        print(messages["no_exceptions"])
    for key, row in exceptions.items():
        if row["status"] == "revoked":
            print(messages["exception_revoked"].format(id=key, **row))
        else:
            print(messages["exception_active" if row["expires"] > now else "exception_expired"]
                  .format(id=key, **row))


def _error(messages, key, code=1):
    print(messages[key], file=sys.stderr)
    return code


def _operation(args):
    choices = [("register", args.register), ("approve", args.approve), ("deny", args.deny),
               ("grant", args.grant_exception), ("revoke", args.revoke_exception)]
    selected = [(name, value) for name, value in choices if value is not None]
    if len(selected) != 1:
        return "multiple" if selected else None, None
    return selected[0]


def _valid(operation, value, reason, expires):
    if not _text(reason):
        return False
    if operation == "register":
        return _identifier(value[0]) and _text(value[1])
    if operation == "grant":
        if not _identifier(value):
            return False
        try:
            _instant(expires)
        except (TypeError, ValueError):
            return False
        return True
    return operation in ("approve", "deny", "revoke") and _identifier(value)


def _run(args, messages):
    operation, value = _operation(args)
    if operation == "multiple" or (operation is None) != (args.reason is None) or (
            operation is not None and not _valid(operation, value, args.reason, args.expires)) or (
            (args.expires is not None) != (operation == "grant")):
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
        subjects, exceptions = _fold(events)
    except SOURCE_ERRORS:
        return _error(messages, "journal_unavailable")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if operation is None:
        print(messages["title"].format(name=name))
        print(messages["boundary"])
        if not subjects:
            print(messages["empty"])
        _show(messages, subjects, exceptions, now)
        return 0

    if operation == "grant":
        value = (value, args.expires)
    additions, preview = _plan(messages, operation, value, args.reason, subjects, exceptions, now)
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


def _plan(messages, operation, value, reason, subjects, exceptions, now):
    """Return (journal additions, preview text) or (None, error key) for the current state."""
    key = value[0] if operation in ("register", "grant") else value
    subject = subjects.get(key)
    if operation == "register":
        if subject is not None and subject["status"] == "pending":
            return None, "already_pending"
        if subject is not None and subject["status"] == "verified":
            return None, "verified_final"
        return ([{"action": REGISTERED, "subject": key, "name": value[1]}],
                messages["register_preview"].format(id=key, name=value[1]))
    if subject is None:
        return None, "unknown_subject"
    if operation in ("approve", "deny"):
        if subject["status"] != "pending":
            return None, "not_pending"
        action = APPROVED if operation == "approve" else DENIED
        return ([{"action": action, "subject": key}],
                messages[f"{operation}_preview"].format(id=key, name=subject["name"]))
    exception = exceptions.get(key)
    active = exception is not None and exception["status"] == "granted" and exception["expires"] > now
    if operation == "grant":
        if subject["status"] != "pending":
            return None, "not_pending"
        if value[1] <= now:
            return None, "expiry_past"
        if active:
            return None, "exception_exists"
        return ([{"action": GRANTED, "subject": key, "expires": value[1]}],
                messages["grant_preview"].format(id=key, expires=value[1]))
    if not active:
        return None, "unknown_exception"
    return ([{"action": REVOKED, "subject": key, "expires": exception["expires"]}],
            messages["revoke_preview"].format(id=key, expires=exception["expires"]))


def main():
    language = "nl" if os.environ.get("VERIFICATION_LANG") == "nl" else "en"
    messages = _json(Path(__file__).with_name("locales") / f"verification.{language}.json")

    class VerificationParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = VerificationParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--register", nargs=2, metavar=("SUBJECT", "NAME"))
    parser.add_argument("--approve", metavar="SUBJECT")
    parser.add_argument("--deny", metavar="SUBJECT")
    parser.add_argument("--grant-exception", metavar="SUBJECT")
    parser.add_argument("--revoke-exception", metavar="SUBJECT")
    parser.add_argument("--expires", metavar="TIMESTAMP")
    parser.add_argument("--reason")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
