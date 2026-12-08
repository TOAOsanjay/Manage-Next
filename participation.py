"""Govern a solution-local synthetic participation register.

The block keeps the capability and the content separate: an invitation is a
scoped access link whose token is shown once and stored only as a SHA-256
digest, participant messages and submissions stay in permission-protected
solution-local files, and the journal records references — never tokens,
never content. Consent gates participation: without an explicit consented
response, submission and calendar access stay closed. Reminders are
rate-limited and go through the local messaging receiver; a missing receiver
is an honest failure, not a silent drop. Erasing participant data and
exporting private content require a typed confirmation and a fresh
passphrase. Synthetic exercise only: synthetic participants, local
delivery, no live invitations.
"""

import argparse
import fcntl
import hashlib
import json
import os
import pwd
import re
import secrets
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from messaging import deliver_local
from reporting import _instant, report_date, solution_path
from snapshot import write_snapshot

MODE = "synthetic-test-only"
GREETING_LIMIT = 2000
TEXT_LIMIT = 2000
CONTENT_LIMIT = 4000
IMPORT_LIMIT = 50
REMINDER_DAYS = range(1, 31)
RETENTION_DAYS = range(1, 366)
ORIGINS = ("invite", "import")
CONTENT_KINDS = ("message", "feedback", "submission")
CONTENT_FIELDS = {"version", "scope", "participant", "time", "kind", "text"}
ACTIONS = {
    "design": "participation.design.updated",
    "invite": "participation.invitation.issued",
    "export": "participation.register.exported",
    "remind": "participation.reminder.sent",
    "respond": "participation.response.recorded",
    "submit": "participation.content.submitted",
    "calendar": "participation.calendar.accessed",
    "revoke": "participation.capability.revoked",
    "erase": "participation.data.erased",
}
OPERATIONS = {action: operation for operation, action in ACTIONS.items()}
ORGANIZER_OPERATIONS = ("design", "invite", "import", "export", "remind", "revoke", "erase")
MUTATIONS = ("design", "invite", "import", "revoke", "erase")
SOURCE_ERRORS = (OSError, ValueError, RuntimeError, UnicodeDecodeError)
ID = r"[a-z][a-z0-9-]{0,63}"
HEX64 = re.compile(r"[0-9a-f]{64}")
PROMPTS = {"erase": ("erase_prompt", "erase_word"), "export": ("export_prompt", "export_word")}


def _text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip()


def _id(value):
    return isinstance(value, str) and re.fullmatch(ID, value) is not None


def _bool(value):
    return type(value) is bool


def _int(value):
    return type(value) is int


def _fields(value, fields):
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError("Invalid object fields")
    return value


def _read_json(path):
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _local_path(config, value):
    if not _text(value):
        raise ValueError("Invalid source path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or path in (Path("."), Path(config.name)):
        raise ValueError("Expected a separate solution-local path")
    return config.parent / path


def token_digest(token):
    """The journal stores only this digest; the token itself is shown once."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def reminder_key(scope, participant, count):
    """Stable per participant and reminder number so a retry after a failed
    delivery carries the same idempotency key."""
    return hashlib.sha256(f"reminder:{scope}:{participant}:{count}".encode("utf-8")).hexdigest()


# --- Journal -----------------------------------------------------------------

def _validate(operation, data, day, valid_days):
    if operation == "design":
        _fields(data, {"greeting", "feedback", "calendar", "reminder_days", "retention_days"})
        if (not _text(data["greeting"], GREETING_LIMIT) or not _bool(data["feedback"])
                or not _bool(data["calendar"]) or data["reminder_days"] not in REMINDER_DAYS
                or data["retention_days"] not in RETENTION_DAYS):
            raise ValueError("Invalid invitation design")
    elif operation == "invite":
        _fields(data, {"participant", "days", "expires", "token_digest", "origin"})
        if (not _id(data["participant"]) or not _int(data["days"])
                or not 1 <= data["days"] <= valid_days
                or (report_date(data["expires"]) - day).days != data["days"]
                or not isinstance(data["token_digest"], str)
                or not HEX64.fullmatch(data["token_digest"]) or data["origin"] not in ORIGINS):
            raise ValueError("Invalid invitation")
    elif operation == "export":
        _fields(data, {"content"})
        if not _bool(data["content"]):
            raise ValueError("Invalid export")
    elif operation == "remind":
        _fields(data, {"participant", "idempotency_key"})
        if (not _id(data["participant"]) or not isinstance(data["idempotency_key"], str)
                or not HEX64.fullmatch(data["idempotency_key"])):
            raise ValueError("Invalid reminder")
    elif operation == "respond":
        _fields(data, {"participant", "consent", "has_message", "has_feedback"})
        if (not _id(data["participant"]) or not _bool(data["consent"])
                or not _bool(data["has_message"]) or not _bool(data["has_feedback"])):
            raise ValueError("Invalid response")
    elif operation == "submit":
        _fields(data, {"participant", "digest", "size"})
        if (not _id(data["participant"]) or not isinstance(data["digest"], str)
                or not HEX64.fullmatch(data["digest"]) or not _int(data["size"])
                or not 1 <= data["size"] <= CONTENT_LIMIT):
            raise ValueError("Invalid submission")
    else:  # calendar, revoke, erase
        _fields(data, {"participant"})
        if not _id(data["participant"]):
            raise ValueError("Invalid participant reference")


class Register:
    def __init__(self):
        self.design = None          # latest design event
        self.invitations = {}       # participant -> open/last invitation record
        self.responses = {}         # participant -> latest response record
        self.reminders = {}         # participant -> reminder event days
        self.submissions = {}       # participant -> submission records
        self.revoked = set()
        self.erased = set()
        self.participants = []      # first-seen order


def _history(config, journal, scope, valid_days):
    if solution_path(journal, config) != journal:
        raise ValueError("Journal path changed")
    events = _read_json(journal)
    if not isinstance(events, list):
        raise ValueError("Invalid participation journal")
    state = Register()
    for event in events:
        _fields(event, {"scope", "time", "actor", "action", "outcome", "data"})
        day = _instant(event["time"]).date()
        action, data = event["action"], event["data"]
        if (event["scope"] != scope or event["outcome"] != "success" or not _text(event["actor"])
                or not isinstance(action, str) or action not in OPERATIONS):
            raise ValueError("Invalid participation event")
        operation = OPERATIONS[action]
        _validate(operation, data, day, valid_days)
        participant = data.get("participant")
        if participant is not None and participant not in state.participants:
            state.participants.append(participant)
        if operation == "design":
            state.design = event
        elif operation == "invite":
            state.invitations[participant] = {
                "issued": event["time"], "days": data["days"], "expires": data["expires"],
                "token_digest": data["token_digest"], "origin": data["origin"]}
            state.responses.pop(participant, None)
            state.revoked.discard(participant)
            state.erased.discard(participant)
        elif operation == "export":
            pass
        elif operation == "remind":
            state.reminders.setdefault(participant, []).append(day)
        elif operation == "respond":
            state.responses[participant] = {"time": event["time"], "consent": data["consent"],
                                            "has_message": data["has_message"],
                                            "has_feedback": data["has_feedback"]}
        elif operation == "submit":
            state.submissions.setdefault(participant, []).append(
                {"time": event["time"], "digest": data["digest"], "size": data["size"]})
        elif operation == "calendar":
            pass
        elif operation == "revoke":
            state.revoked.add(participant)
        else:  # erase
            state.erased.add(participant)
            state.invitations.pop(participant, None)
            state.responses.pop(participant, None)
            state.reminders.pop(participant, None)
            state.submissions.pop(participant, None)
            state.revoked.discard(participant)
    return events, state


def _append(config, journal, scope, valid_days, expected, records, after=None):
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events, _ = _history(config, journal, scope, valid_days)
        if len(events) != expected:
            return "conflict"
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        for record in records:
            events.append({**record, "scope": scope, "outcome": "success", "time": now})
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
        if after is not None:
            after()
    finally:
        os.close(directory)
    return None


# --- Participant content (private by default) --------------------------------

def _participant_dir(config, submissions, participant):
    return solution_path(submissions / participant, config)


def _content_path(config, submissions, participant, filename):
    return solution_path(submissions / participant / filename, config)


def _store_content(path, scope, participant, kind, text, time_text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    write_snapshot(path, {"version": 1, "scope": scope, "participant": participant,
                          "time": time_text, "kind": kind, "text": text}, mode=0o600)


def _load_content(config, path):
    data = _fields(_read_json(solution_path(path, config)), CONTENT_FIELDS)
    if (not _int(data["version"]) or data["version"] != 1 or not _id(data["participant"])
            or data["kind"] not in CONTENT_KINDS or not _text(data["text"], CONTENT_LIMIT)
            or not isinstance(data["time"], str)):
        raise ValueError("Invalid participant content")
    _instant(data["time"])
    return data


def _participant_content(config, submissions, participant, response, submission_records):
    """Gather the stored private content; a missing or invalid file is an
    honest unavailable state, never silently dropped."""
    content = {}
    if response is not None:
        if response["has_message"]:
            content["message"] = _load_content(config, _content_path(config, submissions,
                                                                     participant, "message.json"))["text"]
        if response["has_feedback"]:
            content["feedback"] = _load_content(config, _content_path(config, submissions,
                                                                      participant, "feedback.json"))["text"]
    content["submissions"] = [
        _load_content(config, _content_path(config, submissions, participant, f"{index}.json"))["text"]
        for index, _ in enumerate(submission_records, start=1)]
    return content


# --- Capability lookup ---------------------------------------------------------

def _holder(state, token, day):
    """The participant whose open capability matches the token.

    Returns (participant, record) or (None, None); a revoked or erased
    capability is unknown, exactly like a foreign token — possession is
    sensitive and refusal must not explain which link once existed.
    """
    digest = token_digest(token)
    for participant, record in state.invitations.items():
        if participant in state.revoked or participant in state.erased:
            continue
        if record["token_digest"] == digest:
            return participant, record
    return None, None


def _state_word(m, state, participant, day):
    if participant in state.erased:
        return m["state_erased"]
    if participant in state.revoked:
        return m["state_revoked"]
    response = state.responses.get(participant)
    if response is not None:
        return m["state_consented" if response["consent"] else "state_declined"]
    record = state.invitations.get(participant)
    if record is not None and report_date(record["expires"]) < day:
        return m["state_expired"]
    return m["state_invited"]


def _open_invitation(state, participant, day):
    """True while the participant has an unrevoked, unresponded, unexpired link."""
    record = state.invitations.get(participant)
    return (record is not None and participant not in state.revoked
            and participant not in state.erased and participant not in state.responses
            and day <= report_date(record["expires"]))


# --- Output ---------------------------------------------------------------------

def _error(m, key, code=1, **values):
    print(m[key].format(**values) if values else m[key], file=sys.stderr)
    return code


def _auth(m, operation, credential, **values):
    prompt, word = PROMPTS[operation]
    messages = dict(m, confirm_prompt=m[prompt].format(**values) if values else m[prompt],
                    confirm_word=m[word])
    return confirm_and_authenticate(messages, credential)


def _show(m, name, day, state):
    print(m["heading"].format(name=name, date=day))
    print(m["boundary"])
    if state.design is None:
        print(m["design_none"])
    else:
        design = state.design["data"]
        print(m["design_saved"].format(time=state.design["time"], actor=state.design["actor"],
                                       feedback=m["word_on" if design["feedback"] else "word_off"],
                                       calendar=m["word_on" if design["calendar"] else "word_off"],
                                       reminder_days=design["reminder_days"],
                                       retention_days=design["retention_days"]))
        print(design["greeting"])
    if not state.participants:
        print(m["invitations_none"])
    for participant in sorted(state.participants):
        word = _state_word(m, state, participant, day)
        record = state.invitations.get(participant)
        if participant in state.erased or record is None:
            print(m["row_closed"].format(participant=participant, state=word))
        else:
            print(m["row"].format(participant=participant, state=word, expires=record["expires"],
                                  reminders=len(state.reminders.get(participant, ())),
                                  submissions=len(state.submissions.get(participant, ()))))
    return 0


def _export_rows(config, state, day, submissions, *, content=False):
    rows = []
    for participant in sorted(state.participants):
        if participant in state.erased:
            rows.append({"participant": participant, "state": "erased"})
            continue
        record = state.invitations.get(participant)
        response = state.responses.get(participant)
        record_rows = state.submissions.get(participant, [])
        row = {"participant": participant,
               "state": ("revoked" if participant in state.revoked else
                         "consented" if response is not None and response["consent"] else
                         "declined" if response is not None else
                         "expired" if record is not None and report_date(record["expires"]) < day
                         else "invited" if record is not None else "closed"),
               "invitation": (None if record is None else
                              {"issued": record["issued"], "expires": record["expires"],
                               "origin": record["origin"]}),
               "response": response,
               "reminders": [reminder.isoformat() for reminder in state.reminders.get(participant, ())],
               "submissions": [{"time": item["time"], "digest": item["digest"], "size": item["size"]}
                               for item in record_rows]}
        if content:
            row["content"] = _participant_content(config, submissions, participant, response,
                                                  record_rows)
        rows.append(row)
    return rows


# --- Command flow -----------------------------------------------------------------

def _run(args, m):
    operation = args.operation
    try:
        now = datetime.now(timezone.utc)
        day = now.date() if args.as_of is None else report_date(args.as_of)
        if operation in MUTATIONS and args.as_of is not None:
            return _error(m, "invalid_arguments", 2)
        if operation in ("invite", "remind", "revoke", "erase") and not _id(args.participant):
            return _error(m, "invalid_participant", 2)
        if operation == "design" and (not _text(args.greeting, GREETING_LIMIT)
                                      or args.reminder_days not in REMINDER_DAYS
                                      or args.retention_days not in RETENTION_DAYS):
            return _error(m, "invalid_design", 2)
        if operation in ("respond", "submit", "calendar", "rights") and not (
                isinstance(args.token, str) and HEX64.fullmatch(args.token)):
            return _error(m, "invalid_arguments", 2)
        if operation == "import":
            source = Path(args.source)
            if not _text(args.source) or source.is_absolute() or ".." in source.parts:
                return _error(m, "invalid_arguments", 2)
        for value, limit in ((getattr(args, "message", None), TEXT_LIMIT),
                             (getattr(args, "feedback", None), TEXT_LIMIT),
                             (getattr(args, "text", None), CONTENT_LIMIT)):
            if value is not None and not _text(value, limit):
                return _error(m, "invalid_text", 2, limit=limit)
    except ValueError:
        return _error(m, "invalid_arguments", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        (name, journal, readers, mode, scope, organizers, credentials, endpoint, submissions,
         valid_days) = load_solution(config, "events", "mode", "scope", "organizers",
                                     "credentials", "endpoint", "submissions", "valid_days")
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(m, "denied")
        if (mode != MODE or not _id(scope) or not _text(name) or not _int(valid_days)
                or not 1 <= valid_days <= 365):
            raise ValueError("Invalid participation configuration")
        if (not isinstance(organizers, list)
                or not all(isinstance(user, str) and user in readers for user in organizers)):
            raise ValueError("Invalid organizer list")
        if not isinstance(credentials, dict) or not all(user in readers and valid_verifier(credential)
                                                        for user, credential in credentials.items()):
            raise ValueError("Invalid credentials")
        if not set(organizers) <= credentials.keys():
            raise ValueError("Missing credentials for an organizer")
        endpoint_path = _local_path(config, endpoint)
        submissions_dir = _local_path(config, submissions)
    except (*SOURCE_ERRORS, KeyError):
        return _error(m, "invalid_solution", 2)

    if operation in ORGANIZER_OPERATIONS and actor not in organizers:
        return _error(m, "denied")

    try:
        events, state = _history(config, journal, scope, valid_days)
    except SOURCE_ERRORS:
        return _error(m, "journal_unavailable")

    if operation == "show":
        return _show(m, name, day, state)

    if operation == "rights":
        participant, record = _holder(state, args.token, day)
        if participant is None:
            return _error(m, "unknown_token")
        if report_date(record["expires"]) < day:
            return _error(m, "link_expired", expires=record["expires"])
        response = state.responses.get(participant)
        try:
            content = _participant_content(config, submissions_dir, participant, response,
                                           state.submissions.get(participant, []))
        except SOURCE_ERRORS:
            return _error(m, "storage_unavailable")
        payload = {"participant": participant, "scope": scope,
                   "invitation": {"issued": record["issued"], "expires": record["expires"],
                                  "origin": record["origin"]},
                   "response": response,
                   "reminders": [reminder.isoformat()
                                 for reminder in state.reminders.get(participant, [])],
                   "content": content}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if operation == "respond" or operation == "submit" or operation == "calendar":
        participant, record = _holder(state, args.token, day)
        if participant is None:
            return _error(m, "unknown_token")
        if report_date(record["expires"]) < day:
            return _error(m, "link_expired", expires=record["expires"])
        response = state.responses.get(participant)
        if operation == "respond":
            if response is not None:
                return _error(m, "duplicate_response")
            if args.feedback is not None and (state.design is None or not state.design["data"]["feedback"]):
                return _error(m, "feedback_closed")
            consent = bool(args.consent)
            data = {"participant": participant, "consent": consent,
                    "has_message": args.message is not None,
                    "has_feedback": args.feedback is not None}
            time_text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

            def after():
                if args.message is not None:
                    _store_content(_content_path(config, submissions_dir, participant, "message.json"),
                                   scope, participant, "message", args.message, time_text)
                if args.feedback is not None:
                    _store_content(_content_path(config, submissions_dir, participant, "feedback.json"),
                                   scope, participant, "feedback", args.feedback, time_text)
        else:
            if response is None:
                return _error(m, "no_response")
            if not response["consent"]:
                return _error(m, "consent_required")
            if operation == "submit":
                digest = hashlib.sha256(args.text.encode("utf-8")).hexdigest()
                index = len(state.submissions.get(participant, [])) + 1
                data = {"participant": participant, "digest": digest, "size": len(args.text)}
                time_text = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                path = _content_path(config, submissions_dir, participant, f"{index}.json")

                def after():
                    _store_content(path, scope, participant, "submission", args.text, time_text)
            else:
                if state.design is None or not state.design["data"]["calendar"]:
                    return _error(m, "calendar_closed")
                data = {"participant": participant}
                after = None
    elif operation == "design":
        design = {"greeting": args.greeting, "feedback": args.feedback == "on",
                  "calendar": args.calendar == "on", "reminder_days": args.reminder_days,
                  "retention_days": args.retention_days}
        if state.design is not None and state.design["data"] == design:
            return _error(m, "unchanged")
        data = design
        after = None
    elif operation == "invite" or operation == "import":
        if state.design is None:
            return _error(m, "not_designed")
        if operation == "invite":
            entries = [{"participant": args.participant, "days": args.days}]
            origin = "invite"
        else:
            try:
                source = _read_json(solution_path(_local_path(config, args.source), config))
            except SOURCE_ERRORS:
                return _error(m, "invalid_import")
            if (not isinstance(source, list) or not 0 < len(source) <= IMPORT_LIMIT
                    or not all(_fields(entry, {"participant", "days"}) and _id(entry["participant"])
                               and _int(entry["days"]) for entry in source)):
                return _error(m, "invalid_import")
            entries = source
            origin = "import"
        seen = set()
        for entry in entries:
            if not 1 <= entry["days"] <= valid_days:
                if operation == "import":
                    return _error(m, "invalid_import")
                return _error(m, "invalid_days", 2, limit=valid_days)
            participant = entry["participant"]
            if participant in seen or _open_invitation(state, participant, day):
                if operation == "import":
                    return _error(m, "invalid_import")
                return _error(m, "duplicate_invitation", participant=participant)
            seen.add(participant)
        records = []
        issued = []
        for entry in entries:
            token = secrets.token_hex(32)
            expires = (now.date() + timedelta(days=entry["days"])).isoformat()
            records.append({"action": ACTIONS["invite"], "actor": actor,
                            "data": {"participant": entry["participant"], "days": entry["days"],
                                     "expires": expires, "token_digest": token_digest(token),
                                     "origin": origin}})
            issued.append((entry["participant"], expires, token))
        if operation == "invite":
            data = None  # the record list carries the single event
        after = None
    elif operation == "remind":
        if state.design is None:
            return _error(m, "not_designed")
        if not _open_invitation(state, args.participant, day):
            return _error(m, "not_active", participant=args.participant)
        interval = state.design["data"]["reminder_days"]
        sent = state.reminders.get(args.participant, [])
        if sent and (day - sent[-1]).days < interval:
            return _error(m, "rate_limited", participant=args.participant,
                          time=sent[-1].isoformat(), days=interval)
        message = {"version": 1, "kind": "participation-reminder", "scope": scope,
                   "participant": args.participant,
                   "idempotency_key": reminder_key(scope, args.participant, len(sent)),
                   "time": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
        try:
            deliver_local(config, endpoint_path, message)
        except (OSError, ValueError):
            return _error(m, "messaging_unavailable")
        data = {"participant": args.participant, "idempotency_key": message["idempotency_key"]}
        after = None
    elif operation == "export":
        if args.content:
            print(m["preview_export"].format(participants=len(state.participants)), flush=True)
            sys.stdout.flush()
            failure = _auth(m, "export", credentials[actor])
            if failure is not None:
                return _error(m, failure)
        try:
            rows = _export_rows(config, state, day, submissions_dir, content=args.content)
        except SOURCE_ERRORS:
            return _error(m, "storage_unavailable")
        data = {"content": bool(args.content)}
        after = None
    elif operation == "revoke":
        if (args.participant not in state.invitations or args.participant in state.revoked
                or args.participant in state.erased):
            return _error(m, "not_active", participant=args.participant)
        data = {"participant": args.participant}
        after = None
    else:  # erase
        if args.participant not in state.participants:
            return _error(m, "unknown_participant", participant=args.participant)
        if args.participant in state.erased:
            return _error(m, "already_erased", participant=args.participant)
        print(m["preview_erase"].format(participant=args.participant), flush=True)
        sys.stdout.flush()
        failure = _auth(m, "erase", credentials[actor], participant=args.participant)
        if failure is not None:
            return _error(m, failure)
        data = {"participant": args.participant}
        target = _participant_dir(config, submissions_dir, args.participant)

        def after():
            shutil.rmtree(target, ignore_errors=True)

    if operation in ("invite", "import"):
        records_to_append = records
    else:
        records_to_append = [{"action": ACTIONS[operation], "actor": actor, "data": data}]

    try:
        failure = _append(config, journal, scope, valid_days, len(events), records_to_append,
                          after=after)
    except SOURCE_ERRORS:
        return _error(m, "storage_failed" if after is not None else "journal_unavailable")
    if failure:
        return _error(m, failure)

    if operation in ("invite", "import"):
        for participant, expires, token in issued:
            print(m["token_issued"].format(participant=participant, expires=expires))
            print(m["token_line"].format(token=token))
        print(m["token_hint"])
        if operation == "import":
            print(m["imported"].format(count=len(issued)))
        else:
            print(m[ACTIONS["invite"]].format(participant=args.participant))
    elif operation == "export":
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        print(m[ACTIONS["export"]].format(content=m["word_on" if args.content else "word_off"]),
              file=sys.stderr)
    elif operation == "submit":
        print(m[ACTIONS["submit"]].format(participant=participant, size=data["size"]))
    else:
        message = m[ACTIONS[operation]]
        values = {"participant": data.get("participant", "")}
        if operation == "calendar":
            print(m["calendar_text"].format(name=name))
        print(message.format(**values) if "{participant}" in message else message)
    return 0


def main():
    language = "nl" if os.environ.get("PARTICIPATION_LANG") == "nl" else "en"
    messages = _read_json(Path(__file__).with_name("locales") / f"participation.{language}.json")
    os.umask(0o077)

    class ParticipationParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = ParticipationParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--as-of")
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("show", "design", "invite", "import", "export", "remind", "respond",
                      "submit", "calendar", "rights", "revoke", "erase"):
        command = commands.add_parser(operation, add_help=False, allow_abbrev=False)
        command.add_argument("-h", "--help", action="help")
        if operation == "design":
            command.add_argument("--greeting", required=True)
            command.add_argument("--reminder-days", type=int, required=True)
            command.add_argument("--feedback", choices=("on", "off"), default="off")
            command.add_argument("--calendar", choices=("on", "off"), default="off")
            command.add_argument("--retention-days", type=int, default=90)
        if operation in ("invite", "remind", "revoke", "erase"):
            command.add_argument("participant")
        if operation == "invite":
            command.add_argument("--days", type=int, required=True)
        if operation == "import":
            command.add_argument("--source", required=True)
        if operation == "export":
            command.add_argument("--content", action="store_true")
        if operation in ("respond", "submit", "calendar", "rights"):
            command.add_argument("--token", required=True)
        if operation == "respond":
            command.add_argument("--consent", action="store_true")
            command.add_argument("--message")
            command.add_argument("--feedback")
        if operation == "submit":
            command.add_argument("--text", required=True)
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
