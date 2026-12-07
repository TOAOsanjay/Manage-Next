"""Manage a solution's local synthetic finance journal."""

import argparse
import fcntl
import json
import os
import pwd
import sys
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from auditlog import load_solution
from finance import TEST_MODE, _grant, _json, _load_finance_solution, _policy
from ledger_history import History, PREFIX, Transition, SOURCE, matches, text
from reconciliation import _local, _package, _regular, _solution as reconciliation_solution
from reporting import report_date

ACTIONS = {"open": "posters", "manual": "posters", "sync": "synchronizers", "reverse": "reversers", "close": "closers"}


def _solution(path, actor, action):
    config = Path(path).resolve(strict=True)
    _regular(config)
    name, finance, readers, posters, synchronizers, reversers, closers, reconciliation = load_solution(
        config, "finance", "posters", "synchronizers", "reversers", "closers", optional=("reconciliation",))
    grants = {key: _grant(users, readers) for key, users in (
        ("posters", posters), ("synchronizers", synchronizers), ("reversers", reversers), ("closers", closers))}
    if actor not in readers or (action in ACTIONS and actor not in grants[ACTIONS[action]]):
        raise PermissionError
    _regular(finance)
    finance_name, journal, finance_readers, anchor, days, categories, policy, _, _, reviews, _ = (
        _load_finance_solution(finance))
    if actor not in finance_readers:
        raise PermissionError
    if (name != finance_name or not text(name) or not isinstance(categories, dict) or not categories
            or any(not matches(key, r"[a-z][a-z0-9-]*") or kind not in ("income", "expense")
                   for key, kind in categories.items())):
        raise ValueError("Invalid finance scope")
    policy = _policy(policy, categories)
    scope = {"solution": name, "jurisdiction": policy["jurisdiction"], "currency": policy["currency"],
             "mode": TEST_MODE}
    first = report_date(anchor)
    if type(days) is not int or not 0 < days <= (date.max - first).days:
        raise ValueError("Invalid period length")
    reconciliation = _local(config, reconciliation) if reconciliation is not None else None
    paths = [config, finance, journal, _local(finance, reviews)]
    if reconciliation is not None:
        paths.append(reconciliation)
    if len(set(paths)) != len(paths):
        raise ValueError("Journal and configurations must be separate")
    return finance, journal, scope, categories, anchor, days, reconciliation


def _read(journal, scope, categories, anchor, days, *, missing_ok=False):
    try:
        events = _json(journal)
    except FileNotFoundError:
        if not missing_ok:
            raise
        events = []
    try:
        history = History(events, scope, categories)
    except Transition as error:
        raise ValueError("Invalid stored transition") from error
    if not history.events and not missing_ok:
        raise ValueError("Journal has no opening balance")
    if history.events:
        opening = history.events[0]
        if (opening["anchor"], opening["period_days"]) != (anchor, days):
            raise ValueError("The configured calendar changed")
    return history


def _sync(path, finance, actor, source):
    if path is None or not matches(source, SOURCE):
        raise ValueError("Missing or invalid synchronization source")
    reconciliation = reconciliation_solution(path, actor, "import")
    if reconciliation.finance != finance:
        raise ValueError("Source does not use this ledger's finance configuration")
    rows = _package(reconciliation, source)
    if any(not reconciliation.visible(row, actor) for row in rows):
        raise PermissionError
    return [{"id": row["entry"], "effective": row["time"], "category": row["category"],
             "amount_minor": row["amount_minor"], "record": row["id"],
             "digest": sha256(json.dumps(row, sort_keys=True).encode("utf-8")).hexdigest()} for row in rows]


def _write(journal, directory, events):
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(events, file, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            file.close()
            temporary.replace(journal)
            os.fsync(directory)
        finally:
            temporary.unlink(missing_ok=True)


def _change(journal, scope, categories, anchor, days, event):
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        history = _read(journal, scope, categories, anchor, days, missing_ok=True)
        try:
            added = history.append(event)
        except Transition:
            raise
        except ValueError as error:
            raise Transition("invalid_arguments") from error
        if not added:
            os.fsync(directory)
            return "unchanged"
        _write(journal, directory, history.events)
        return "saved"
    finally:
        os.close(directory)


def _inspect(history, messages):
    print(messages["title"].format(**history.scope))
    print(messages["opening"].format(anchor=history.anchor, amount=history.balance))
    print(messages["coverage"].format(end=history.closed_until))
    for event in history.events:
        kind = event["action"].removeprefix(PREFIX)
        print(messages["decision"].format(kind=messages[kind], **event))
        if kind == "reverse":
            print(messages["link"].format(original=event["original"]))
        if kind == "close":
            print(messages["period"].format(start=event["period_start"]))
        for row in event["records"] if kind == "sync" else [event] if kind in ("manual", "reverse") else []:
            key = row["id"]
            effective, category, amount, _ = history.entries[key]
            print(messages["entry"].format(id=key, effective=effective, category=category, amount=amount))
            if kind == "sync":
                print(messages["source"].format(source=event["source"], record=row["record"]))


def _minor(text):
    if not matches(text, r"-?[0-9]+"):
        raise ValueError("Expected an integer minor-unit amount")
    return int(text)


def _run(args, messages):
    kind = next((key for key in ACTIONS if getattr(args, key) is not None), None)
    values = getattr(args, kind, None) if kind else None

    def error(key, code=1):
        print(messages[key], file=sys.stderr)
        return code

    if kind is None and (args.reason is not None or args.confirm is not None):
        return error("invalid_arguments", 2)
    if kind is not None and not text(args.reason):
        return error("invalid_arguments", 2)
    if kind in ("reverse", "close"):
        if args.confirm != values[0]:
            return error("confirmation", 2)
    elif args.confirm is not None:
        return error("invalid_arguments", 2)
    try:
        actor = pwd.getpwuid(os.getuid()).pw_name
        finance, journal, scope, categories, anchor, days, reconciliation = _solution(args.solution, actor, kind)
    except PermissionError:
        return error("denied")
    except (OSError, ValueError, RuntimeError, KeyError):
        return error("invalid_solution", 2)

    if kind is None:
        try:
            history = _read(journal, scope, categories, anchor, days)
        except FileNotFoundError:
            return error("not_open")
        except (OSError, ValueError, RuntimeError):
            return error("unavailable")
        if args.audit:
            print(json.dumps(history.events))
        else:
            _inspect(history, messages)
        return 0

    if kind == "sync":
        try:
            payload = {"source": values[0], "records": _sync(reconciliation, finance, actor, values[0])}
        except PermissionError:
            return error("denied")
        except (OSError, ValueError, RuntimeError, KeyError):
            return error("source_unavailable")
    else:
        try:
            if kind == "open":
                payload = {"anchor": anchor, "period_days": days, "categories": categories,
                           "balance_minor": _minor(values[0])}
            elif kind == "manual":
                payload = dict(zip(("id", "effective", "category", "amount_minor"), values))
                payload["amount_minor"] = _minor(payload["amount_minor"])
            elif kind == "reverse":
                payload = dict(zip(("original", "id", "effective"), values))
            else:
                payload = {"period_start": values[0]}
        except ValueError:
            return error("invalid_arguments", 2)
    event = {"scope": scope, "time": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
             "actor": actor, "action": PREFIX + kind, "outcome": "success", "reason": args.reason, **payload}
    try:
        result = _change(journal, scope, categories, anchor, days, event)
    except Transition as exc:
        return error(exc.args[0])
    except (OSError, ValueError, RuntimeError):
        return error("not_saved")
    print(messages[result])
    return 0


def main():
    lang = "nl" if os.environ.get("FINANCE_LANG") == "nl" else "en"
    messages = _json(Path(__file__).with_name("locales") / f"ledger.{lang}.json")

    class LedgerParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = LedgerParser(add_help=False, allow_abbrev=False)
    parser.add_argument("solution")
    parser.add_argument("-h", "--help", action="help")
    operations = parser.add_mutually_exclusive_group()
    operations.add_argument("--audit", action="store_true")
    for key, size in (("open", 1), ("manual", 4), ("sync", 1), ("reverse", 3), ("close", 1)):
        operations.add_argument(f"--{key}", nargs=size)
    parser.add_argument("--reason")
    parser.add_argument("--confirm")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
