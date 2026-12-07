"""Local supplier register and operational review journal for synthetic solutions."""

import argparse
import fcntl
import getpass
import json
import os
import pwd
import stat
import sys
import warnings
from datetime import datetime, timezone
from hashlib import scrypt, sha256
from hmac import compare_digest
from pathlib import Path
from re import fullmatch
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from reporting import _instant, report_date, solution_path

MODE = "synthetic-test-only"
KINDS = ("contract", "processing")
STATUSES = ("pending", "reviewed", "follow-up")
ACTION = "suppliers.review.recorded"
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


def _relative(config, value):
    if not _text(value):
        raise ValueError("Expected a solution-local file path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or path in (Path("."), Path(config.name)):
        raise ValueError("Expected a separate solution-local file path")
    return config.parent / path


def _supplier(row):
    _object(row, "name", "contract", "expires", "processing", "risk", "cost")
    report_date(row["expires"])
    if not (_text(row["name"]) and all(_identifier(row[key]) for key in ("contract", "processing", "risk", "cost"))):
        raise ValueError("Invalid supplier")


def _risk(row):
    _object(row, "title", "owner")
    if not _text(row["title"]) or not _text(row["owner"]):
        raise ValueError("Invalid risk reference")


def _cost(row):
    _object(row, "currency", "amount_minor", "period_start", "period_end")
    if (not _matches(row["currency"], r"[A-Z]{3}") or type(row["amount_minor"]) is not int
            or row["amount_minor"] < 0 or report_date(row["period_start"]) >= report_date(row["period_end"])):
        raise ValueError("Invalid cost measurement")


def _source(config, path, scope, validate):
    snapshot = _object(_json(solution_path(path, config)), "mode", "scope", "records")
    if snapshot["mode"] != MODE or snapshot["scope"] != scope or not isinstance(snapshot["records"], dict):
        raise ValueError("Invalid source scope")
    for key, row in snapshot["records"].items():
        if not _identifier(key):
            raise ValueError("Invalid record key")
        validate(row)
    return snapshot["records"]


def _evidence(config, path, scope, validate):
    try:
        return _source(config, path, scope, validate)
    except SOURCE_ERRORS:
        return None


def _revision(row, kind):
    subject = [row["name"], row[kind]]
    if kind == "contract":
        subject.append(row["expires"])
    return sha256(json.dumps(subject).encode("utf-8")).hexdigest()


def _journal(config, path, scope):
    if solution_path(path, config) != path:
        raise ValueError("Journal must not be a symlink")
    try:
        events = _json(path)
    except FileNotFoundError:
        return [], {}
    if not isinstance(events, list):
        raise ValueError("Invalid review journal scope")
    latest = {}
    for event in events:
        _object(event, "scope", "time", "actor", "action", "outcome", "supplier", "kind", "revision", "status", "reason")
        _instant(event["time"])
        if (event["scope"] != scope or event["action"] != ACTION or event["outcome"] != "success"
                or not _text(event["actor"]) or not _identifier(event["supplier"]) or event["kind"] not in KINDS
                or event["status"] not in STATUSES or not _text(event["reason"])
                or not _matches(event["revision"], r"[a-f0-9]{64}")):
            raise ValueError("Invalid review event")
        latest[event["supplier"], event["kind"], event["revision"]] = event
    return events, latest


def _record(config, register, journal, scope, event, expected):
    # Journal and review status are one atomic change, as in the financial review workflow.
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events, _ = _journal(config, journal, scope)
        supplier, kind, revision = (event[key] for key in ("supplier", "kind", "revision"))
        row = _source(config, register, scope, _supplier).get(supplier)
        if len(events) != expected or row is None or _revision(row, kind) != revision:
            return False
        events.append({**event, "scope": scope, "action": ACTION, "outcome": "success",
                       "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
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


def _authorize_review(messages, credential):
    try:
        with open("/dev/tty", encoding="utf-8") as terminal:
            print(messages["confirm_prompt"], end=" ", file=sys.stderr, flush=True)
            if terminal.readline(256).rstrip("\r\n") != messages["confirm_word"]:
                return "not_confirmed"
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            secret = getpass.getpass(messages["password"])
    except (OSError, EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        return "terminal_required"
    if not secret or len(secret) > 1024:
        return "auth_failed"
    actual = scrypt(secret.encode("utf-8"), salt=bytes.fromhex(credential["salt"]), n=2**15, r=8, p=1,
                    maxmem=64 * 1024**2)
    return None if compare_digest(actual, bytes.fromhex(credential["verifier"])) else "auth_failed"


def _show(messages, suppliers, latest, risks, costs, today):
    for key, row in suppliers.items():
        print(messages["supplier"].format(name=row["name"], id=key))
        for kind in KINDS:
            event = latest.get((key, kind, _revision(row, kind)))
            status = event["status"] if event else "pending"
            print(messages[kind].format(reference=row[kind], status=messages[status]))
            if event:
                print(messages["decision"].format(**event))
        expiry = report_date(row["expires"])
        print(messages["expired" if today > expiry else "expiry"].format(date=expiry))
        risk = None if risks is None else risks.get(row["risk"])
        print(messages["risk"].format(id=row["risk"], **risk) if risk is not None
              else messages["risk_unavailable"].format(id=row["risk"]))
        cost = None if costs is None else costs.get(row["cost"])
        if cost is not None:
            print(messages["cost"].format(id=row["cost"], **cost))
        else:
            print(messages["cost_unavailable" if costs is None else "unmeasured"].format(id=row["cost"]))


def _error(messages, key, code=1):
    print(messages[key], file=sys.stderr)
    return code


def _run(args, messages):
    try:
        today = report_date(args.as_of) if args.as_of is not None else datetime.now(timezone.utc).date()
        if args.review and (args.as_of is not None or not _text(args.reason) or not _identifier(args.review[0])
                            or args.review[1] not in KINDS or args.review[2] not in STATUSES):
            return _error(messages, "invalid_review", 2)
        if not args.review and args.reason is not None:
            return _error(messages, "invalid_review", 2)
    except ValueError:
        return _error(messages, "invalid_date", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        name, register, readers, mode, scope, risk, cost, reviewers, journal = load_solution(
            config, "suppliers", "mode", "scope", "risks", "costs", "reviewers", "review_events")
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(messages, "denied")
        if mode != MODE or not _identifier(scope) or not _text(name) or not isinstance(reviewers, dict):
            raise ValueError("Invalid solution scope or reviewers")
        for user, credential in reviewers.items():
            _object(credential, "salt", "verifier")
            if (user not in readers or not _matches(credential["salt"], r"[a-f0-9]{32}")
                    or not _matches(credential["verifier"], r"[a-f0-9]{128}")):
                raise ValueError("Invalid reviewer credential")
        if args.review and actor not in reviewers:
            return _error(messages, "denied")
        risk, cost, journal = (_relative(config, value) for value in (risk, cost, journal))
        if len({register, risk, cost, journal}) != 4:
            raise ValueError("Sources and journal must be separate")
    except (*SOURCE_ERRORS, KeyError):
        return _error(messages, "invalid_solution", 2)

    try:
        suppliers = _source(config, register, scope, _supplier)
    except SOURCE_ERRORS:
        return _error(messages, "register_unavailable")
    try:
        events, latest = _journal(config, journal, scope)
    except SOURCE_ERRORS:
        return _error(messages, "journal_unavailable")

    if args.review:
        key, kind, status = args.review
        row = suppliers.get(key)
        if row is None:
            return _error(messages, "unknown_supplier")
        revision = _revision(row, kind)
        prior = latest.get((key, kind, revision))
        if prior and prior["status"] == status and prior["reason"] == args.reason:
            return _error(messages, "already_recorded")
        print(messages["title"].format(name=name))
        print(messages["boundary"])
        print(messages["supplier"].format(name=row["name"], id=key))
        print(messages[kind].format(reference=row[kind], status=messages[status]))
        if kind == "contract":
            print(messages["expired" if today > report_date(row["expires"]) else "expiry"].format(date=row["expires"]))
        print(messages["reason"].format(reason=args.reason), flush=True)
        failure = _authorize_review(messages, reviewers[actor])
        if failure is not None:
            return _error(messages, failure)
        try:
            if not _record(config, register, journal, scope,
                           {"supplier": key, "kind": kind, "revision": revision, "status": status,
                            "reason": args.reason, "actor": actor}, len(events)):
                return _error(messages, "review_conflict")
        except SOURCE_ERRORS:
            return _error(messages, "journal_unavailable")
        print(messages["recorded"])
        return 0

    risks = _evidence(config, risk, scope, _risk)
    costs = _evidence(config, cost, scope, _cost)
    print(messages["title"].format(name=name))
    print(messages["boundary"])
    if not suppliers:
        print(messages["empty"])
    _show(messages, suppliers, latest, risks, costs, today)
    return 0


def main():
    language = "nl" if os.environ.get("SUPPLIERS_LANG") == "nl" else "en"
    messages = _json(Path(__file__).with_name("locales") / f"suppliers.{language}.json")

    class SupplierParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = SupplierParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--as-of")
    parser.add_argument("--review", nargs=3)
    parser.add_argument("--reason")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
