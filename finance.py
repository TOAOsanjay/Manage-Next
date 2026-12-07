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


def _review_events(config, path, scope):
    if solution_path(path, config) != path:
        raise ValueError("Review journal moved")
    try:
        events = _json(path)
    except FileNotFoundError:
        return []
    if not isinstance(events, list):
        raise ValueError("Invalid review journal")
    seen = set()
    for event in events:
        _object(event, *scope, "time", "actor", "action", "outcome", "policy_id", "period_start",
                "period_end", "record")
        _instant(event["time"])
        if (any(event[key] != value for key, value in scope.items())
                or not isinstance(event["actor"], str) or not event["actor"].isprintable()
                or event["action"] != REVIEW_ACTION or event["outcome"] != "success"
                or not _matches(event["policy_id"], r"test-[a-z0-9-]+")
                or _instant(event["period_start"]) >= _instant(event["period_end"])
                or not _matches(event["record"], r"[a-f0-9]{64}") or event["record"] in seen):
            raise ValueError("Invalid review event")
        seen.add(event["record"])
    return events


def _review(config, journal, scope, period, policy, revision, actor=None):
    if actor is None:
        events = _review_events(config, journal, scope)
        return "reviewed" if any(event["record"] == revision for event in events) else "draft"
    # The journal is the status store. A transition and its audit event are one atomic change.
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events = _review_events(config, journal, scope)
        if any(event["record"] == revision for event in events):
            return "already_reviewed"
        events.append({**scope, **period, "policy_id": policy["id"], "record": revision, "actor": actor,
                       "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                       "action": REVIEW_ACTION, "outcome": "success"})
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
    finally:
        os.close(directory)
    return "reviewed"


def _error(messages, key, code):
    print(messages[key], file=sys.stderr)
    return code


def _load_finance_solution(config):
    return load_solution(config, "ledger", "anchor", "period_days", "categories", "policy",
                         "exporters", "reviewers", "review_events", optional=("costs",))


def _run(args, messages):
    try:
        as_of = report_date(args.as_of) if args.as_of is not None else datetime.now(timezone.utc).date()
    except ValueError:
        return _error(messages, "invalid_date", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        name, source, readers, anchor, days, categories, policy, exporters, reviewers, journal, _ = (
            _load_finance_solution(config))
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(messages, "denied", 1)
        exporters = _grant(exporters, readers)
        reviewers = _grant(reviewers, readers)
        if (args.export and actor not in exporters) or (args.mark_reviewed and actor not in reviewers):
            return _error(messages, "denied", 1)
        anchor = report_date(anchor)
        if (not name.isprintable() or not source.relative_to(config.parent).as_posix().isprintable()
                or type(days) is not int or days <= 0 or not isinstance(categories, dict) or not categories
                or any(not _matches(key, r"[a-z][a-z0-9-]*") or kind not in ("income", "expense")
                       for key, kind in categories.items())):
            raise ValueError("Invalid reporting configuration")
        policy = _policy(policy, categories)
        if not isinstance(journal, str) or not journal.isprintable():
            raise ValueError("Invalid review journal path")
        journal = Path(journal)
        if journal.is_absolute() or ".." in journal.parts:
            raise ValueError("Expected a solution-local journal")
        journal = solution_path(config.parent / journal, config)
        if journal == source:
            raise ValueError("Journal must be separate from the source")
    except (OSError, ValueError, RuntimeError, KeyError):
        return _error(messages, "invalid_solution", 2)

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
    revision = sha256(json.dumps([scope, period, policy, categories, entries], sort_keys=True).encode("utf-8")).hexdigest()
    try:
        status = _review(config, journal, scope, period, policy, revision, actor if args.mark_reviewed else None)
    except (OSError, ValueError, RuntimeError):
        return _error(messages, "journal_failed", 1)
    if args.export:
        payload = {"version": 1, **scope, **period, "policy_id": policy["id"], "mode": TEST_MODE,
                   "production_approval_required": True, "is_filing": False, "is_legal_advice": False,
                   "financial_report": financial, "tax_preparation": {**preparation, "status": status}}
        print(json.dumps(payload))
    else:
        print(messages["financial"].format(**financial))
        print(messages["preparation"].format(**preparation))
        print(messages[status])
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
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
