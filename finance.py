"""Local financial reports and reviewable tax-preparation records for synthetic data."""

import argparse
import fcntl
import json
import os
import pwd
import stat
import sys
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from re import fullmatch
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from ledger_history import History
from reporting import _instant, report_date, solution_path

TEST_MODE = "synthetic-test-only"
REVIEW_ACTION = "finance.tax-preparation.reviewed"
ASSERTION_ACTION = "finance.tax-preparation.assertion-recorded"
ASSERTION_STATUSES = {"filing": ("filed", "not-filed"), "payment": ("paid", "not-paid")}
EVIDENCE_PATTERN = r"test-[a-zA-Z0-9_-]{1,80}"
TOKEN_PATTERN = r"[a-f0-9]{64}"


class AssertionConflict(ValueError):
    pass


def _object(value, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError("Invalid object fields")
    return value


def _matches(value, pattern):
    return isinstance(value, str) and fullmatch(pattern, value) is not None


def _grant(value, readers):
    if not isinstance(value, list) or not all(isinstance(user, str) and user in readers for user in value):
        raise ValueError("Expected a subset of readers")
    return frozenset(value)


def _policy(value, categories):
    _object(value, "mode", "id", "jurisdiction", "currency", "basis_categories")
    if (value["mode"] != TEST_MODE or not _matches(value["id"], r"test-[a-z0-9-]+")
            or not _matches(value["jurisdiction"], r"TEST-[A-Z0-9-]+")
            or not _matches(value["currency"], r"[A-Z]{3}")):
        raise ValueError("Only explicit synthetic test policies are supported")
    basis = value["basis_categories"]
    if (not isinstance(basis, list) or not basis
            or not all(isinstance(key, str) and key in categories for key in basis)
            or len(set(basis)) != len(basis)):
        raise ValueError("Invalid preparation categories")
    return {**value, "basis_categories": sorted(basis)}


def _json(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _ledger(config, source, scope, categories, *, calendar=None):
    snapshot = _json(solution_path(source, config))
    if isinstance(snapshot, list):
        history = History(snapshot, {**scope, "mode": TEST_MODE}, categories)
        if calendar is not None and (history.anchor, history.days) != calendar:
            raise ValueError("The configured calendar changed")
        return history.closed_entries()
    _object(snapshot, *scope, "mode", "coverage_start", "coverage_end", "entries")
    if snapshot["mode"] != TEST_MODE or any(snapshot[key] != value for key, value in scope.items()):
        raise ValueError("Source does not match the solution scope")
    first, last = _instant(snapshot["coverage_start"]), _instant(snapshot["coverage_end"])
    if first >= last or not isinstance(snapshot["entries"], list):
        raise ValueError("Invalid coverage or entries")

    def entries():
        seen = set()
        for entry in snapshot["entries"]:
            _object(entry, "id", "time", "category", "amount_minor")
            key, category, amount = entry["id"], entry["category"], entry["amount_minor"]
            observed = _instant(entry["time"])
            if (not _matches(key, r"[a-zA-Z0-9_-]+") or key in seen or not first <= observed < last
                    or not isinstance(category, str) or category not in categories
                    or type(amount) is not int or amount < 0):
                raise ValueError("Invalid financial entry")
            seen.add(key)
            yield key, observed, (entry["time"], category, amount)

    return first, last, entries()


def _records(config, source, scope, categories, start, end, calendar):
    try:
        first, last, entries = _ledger(config, source, scope, categories, calendar=calendar)
        selected = {key: values for key, observed, values in entries if start <= observed < end}
        if first <= start and end <= last:
            return "available", selected
        return "incomplete", None
    except FileNotFoundError:
        return "missing", None
    except (OSError, ValueError, RuntimeError):
        return "failed", None


def _totals(entries, categories, basis):
    income = expense = basis_income = basis_expense = 0
    for _, category, amount in entries.values():
        if categories[category] == "income":
            income += amount
            if category in basis:
                basis_income += amount
        else:
            expense += amount
            if category in basis:
                basis_expense += amount
    return ({"income_minor": income, "expense_minor": expense, "net_minor": income - expense},
            {"income_minor": basis_income, "expense_minor": basis_expense,
             "basis_minor": basis_income - basis_expense})


def _journal_events(config, path, scope):
    if solution_path(path, config) != path:
        raise ValueError("Finance journal moved")
    try:
        events = _json(path)
    except FileNotFoundError:
        return [], set(), {}
    if not isinstance(events, list):
        raise ValueError("Invalid finance journal")
    reviews, assertions = set(), {}
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Invalid finance event")
        action = event.get("action")
        extra = ("kind", "status", "evidence", "sequence") if action == ASSERTION_ACTION else ()
        _object(event, *scope, "time", "actor", "action", "outcome", "policy_id", "period_start",
                "period_end", "record", *extra)
        _instant(event["time"])
        revision = event["record"]
        if (any(event[key] != value for key, value in scope.items())
                or not isinstance(event["actor"], str) or not event["actor"].isprintable()
                or event["outcome"] != "success"
                or not _matches(event["policy_id"], r"test-[a-z0-9-]+")
                or _instant(event["period_start"]) >= _instant(event["period_end"])
                or not _matches(revision, TOKEN_PATTERN)):
            raise ValueError("Invalid finance event")
        if action == REVIEW_ACTION and revision not in reviews:
            reviews.add(revision)
        elif action == ASSERTION_ACTION:
            kind = event["kind"]
            if (not isinstance(kind, str) or kind not in ASSERTION_STATUSES
                    or event["status"] not in ASSERTION_STATUSES[kind]
                    or not _matches(event["evidence"], EVIDENCE_PATTERN)
                    or type(event["sequence"]) is not int):
                raise ValueError("Invalid manual assertion")
            key = revision, kind
            previous = assertions.get(key)
            if event["sequence"] != (previous["sequence"] + 1 if previous else 1):
                raise ValueError("Invalid manual assertion sequence")
            assertions[key] = event
        else:
            raise ValueError("Invalid finance action")
    return events, reviews, assertions


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _assertion_status(revision, kind, event):
    return {"reported_status": event["status"] if event else None,
            "independently_verified": False,
            "update_token": _digest([revision, kind, event["sequence"] if event else 0])}


def _record_status(config, journal, scope, period, policy, revision, actor, args):
    # One lock covers checking the latest status and atomically replacing its audit journal.
    directory = (os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
                 if args.mark_reviewed or args.record_assertion else None)
    try:
        if directory is not None:
            fcntl.flock(directory, fcntl.LOCK_EX)
        events, reviews, assertions = _journal_events(config, journal, scope)
        status = "reviewed" if revision in reviews else "draft"
        extra = None
        if args.mark_reviewed:
            if revision in reviews:
                status = "already_reviewed"
            else:
                status, extra = "reviewed", {"action": REVIEW_ACTION}
        elif args.record_assertion:
            kind = next(kind for kind, statuses in ASSERTION_STATUSES.items() if args.record_assertion in statuses)
            previous = assertions.get((revision, kind))
            if args.expect_assertion != _assertion_status(revision, kind, previous)["update_token"]:
                raise AssertionConflict
            extra = {"action": ASSERTION_ACTION, "kind": kind, "status": args.record_assertion,
                     "evidence": args.evidence, "sequence": previous["sequence"] + 1 if previous else 1}
        if extra is not None:
            event = {**scope, **period, "policy_id": policy["id"], "record": revision, "actor": actor,
                     "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                     "outcome": "success", **extra}
            events.append(event)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as file:
                temporary = Path(file.name)
                try:
                    file.write(json.dumps(events, indent=2) + "\n")
                    file.flush()
                    os.fsync(file.fileno())
                    file.close()
                    temporary.replace(journal)
                finally:
                    temporary.unlink(missing_ok=True)
            if args.record_assertion:
                assertions[revision, kind] = event
        return status, {kind: _assertion_status(revision, kind, assertions.get((revision, kind)))
                        for kind in ASSERTION_STATUSES}
    finally:
        if directory is not None:
            os.close(directory)


def _error(messages, key, code):
    print(messages[key], file=sys.stderr)
    return code


def _load_finance_solution(config, *, preparation=False):
    settings = load_solution(config, "ledger", "anchor", "period_days", "categories", "policy",
                             "exporters", "reviewers", "review_events",
                             optional=("costs", "policy_approval", "assertion_reporters"))
    return settings if preparation else settings[:-2]


def _local_path(config, value):
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Expected a solution-local file path")
    relative = Path(value)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Expected a solution-local file path")
    return solution_path(config.parent / relative, config)


def _require_approval(config, approval, settings, categories, source, journal):
    path = _local_path(config, approval)
    if path in (source, journal):
        raise ValueError("Approval must be separate from the source and journal")
    approved = _object(_json(path), *settings)
    if type(approved["period_days"]) is not int:
        raise ValueError("Invalid approved period length")
    if {**approved, "policy": _policy(approved["policy"], categories)} != settings:
        raise ValueError("Preparation settings do not match the approved test settings")


def _run(args, messages):
    try:
        as_of = report_date(args.as_of) if args.as_of is not None else datetime.now(timezone.utc).date()
    except ValueError:
        return _error(messages, "invalid_date", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        name, source, readers, anchor, days, categories, policy, exporters, reviewers, journal, _, approval, reporters = (
            _load_finance_solution(config, preparation=True))
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(messages, "denied", 1)
        exporters = _grant(exporters, readers)
        reviewers = _grant(reviewers, readers)
        reporters = _grant(reporters, readers) if reporters is not None else ()
        if ((args.export and actor not in exporters) or (args.mark_reviewed and actor not in reviewers)
                or (args.record_assertion and actor not in reporters)):
            return _error(messages, "denied", 1)
        anchor = report_date(anchor)
        if (not name.isprintable() or not source.relative_to(config.parent).as_posix().isprintable()
                or type(days) is not int or days <= 0 or not isinstance(categories, dict) or not categories
                or any(not _matches(key, r"[a-z][a-z0-9-]*") or kind not in ("income", "expense")
                       for key, kind in categories.items())):
            raise ValueError("Invalid reporting configuration")
        policy = _policy(policy, categories)
        journal = _local_path(config, journal)
        if journal == source:
            raise ValueError("Journal must be separate from the source")
    except (OSError, ValueError, RuntimeError, KeyError):
        return _error(messages, "invalid_solution", 2)

    try:
        _require_approval(config, approval,
                          {"solution": name, "anchor": str(anchor), "period_days": days,
                           "categories": categories, "policy": policy},
                          categories, source, journal)
    except (OSError, ValueError, RuntimeError):
        return _error(messages, "approval_required", 2)

    if args.record_assertion:
        if not _matches(args.evidence, EVIDENCE_PATTERN):
            return _error(messages, "evidence_required", 2)
        if not _matches(args.expect_assertion, TOKEN_PATTERN):
            return _error(messages, "token_required", 2)
    elif args.evidence is not None or args.expect_assertion is not None:
        return _error(messages, "invalid_arguments", 2)

    elapsed = (as_of - anchor).days
    if elapsed < days:
        return _error(messages, "no_period", 2)
    end = as_of - timedelta(days=elapsed % days)
    start = end - timedelta(days=days)
    scope = {"solution": name, "jurisdiction": policy["jurisdiction"], "currency": policy["currency"]}
    period = {"period_start": f"{start}T00:00:00Z", "period_end": f"{end}T00:00:00Z"}
    state, entries = _records(config, source, scope, categories,
                              datetime.combine(start, time.min, timezone.utc),
                              datetime.combine(end, time.min, timezone.utc), (anchor, days))
    if not args.export:
        print(messages["title"].format(name=name))
        print(messages["boundary"].format(**policy))
        print(messages["period"].format(start=start, end=end))
        print(messages["source"].format(path=source.relative_to(config.parent).as_posix()))
        print(messages[state])
    if state != "available":
        return _error(messages, state, 1) if args.export else 1

    financial, preparation = _totals(entries, categories, frozenset(policy["basis_categories"]))
    revision = _digest([scope, period, policy, categories, entries])
    try:
        status, assertions = _record_status(config, journal, scope, period, policy, revision, actor, args)
    except AssertionConflict:
        return _error(messages, "assertion_conflict", 1)
    except (OSError, ValueError, RuntimeError):
        return _error(messages, "journal_failed", 1)
    if args.export:
        payload = {"version": 1, **scope, **period, "policy_id": policy["id"], "mode": TEST_MODE,
                   "production_approval_required": True, "is_filing": False, "is_legal_advice": False,
                   "financial_report": financial, "tax_preparation": {**preparation, "status": status},
                   "manual_assertions": assertions}
        print(json.dumps(payload))
    else:
        print(messages["financial"].format(**financial))
        print(messages["preparation"].format(**preparation))
        print(messages[status])
        for kind, assertion in assertions.items():
            label = messages[kind]
            reported = messages[assertion["reported_status"] or "no_assertion"]
            print(messages["assertion"].format(kind=label, status=reported, token=assertion["update_token"]))
    return 0


def main():
    lang = "nl" if os.environ.get("FINANCE_LANG") == "nl" else "en"
    catalog = Path(__file__).with_name("locales") / f"finance.{lang}.json"
    messages = json.loads(catalog.read_text(encoding="utf-8"))

    class FinanceParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = FinanceParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--as-of")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--export", action="store_true")
    action.add_argument("--mark-reviewed", action="store_true")
    action.add_argument("--record-assertion", choices=[status for statuses in ASSERTION_STATUSES.values()
                                                       for status in statuses])
    parser.add_argument("--expect-assertion")
    parser.add_argument("--evidence")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
