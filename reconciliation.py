"""Reconcile synthetic external records and documents against a solution's finance ledger."""

import argparse
import fcntl
import json
import os
import pwd
import stat
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from finance import TEST_MODE, _grant, _json, _ledger, _matches, _object, _policy
from reporting import _instant, solution_path

IMPORT = "finance.reconciliation.imported"
VOID = "finance.reconciliation.voided"
ERRORS = (OSError, ValueError, RuntimeError)
MAX_PACKAGE = 2 * 1024 * 1024
KEY = r"[a-z][a-z0-9-]{0,63}"
RECORD_ID = r"[a-zA-Z0-9_-]{1,128}"
VALUES = ("time", "category", "amount_minor")


def _text(value):
    return isinstance(value, str) and 0 < len(value) <= 200 and value.isprintable() and value == value.strip()


def _local(config, value):
    if not _text(value):
        raise ValueError("Invalid storage path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected a relative storage path")
    path = config.parent / path
    if solution_path(path, config) != path:
        raise ValueError("Storage must not use a symlink")
    return path


def _regular(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")


@dataclass(frozen=True)
class Solution:
    config: Path
    finance: Path
    ledger: Path
    journal: Path
    scope: dict
    categories: dict
    sources: dict
    suppliers: dict

    def visible(self, row, actor):
        supplier = row["supplier"]
        return supplier is None or actor in self.suppliers.get(supplier, ())


def _solution(path, actor, action):
    config = Path(path).resolve(strict=True)
    _regular(config)
    name, finance, readers, sources, suppliers, journal, importers, correctors, documents = load_solution(
        config, "finance", "sources", "suppliers", "journal", "importers", "correctors", "document_readers")
    if actor not in readers:
        raise PermissionError
    grants = {"import": _grant(importers, readers), "void": _grant(correctors, readers),
              "document": _grant(documents, readers)}
    if action in grants and actor not in grants[action]:
        raise PermissionError
    if (not _text(name) or not isinstance(sources, dict) or not sources or not isinstance(suppliers, dict)
            or not all(_matches(key, KEY) for key in (*sources, *suppliers))):
        raise ValueError("Invalid source or supplier configuration")
    suppliers = {key: _grant(value, readers) for key, value in suppliers.items()}
    sources = {key: _local(config, value) for key, value in sources.items()}
    journal = _local(config, journal)
    _regular(finance)
    finance_name, ledger, finance_readers, categories, policy, reviews, *_ = load_solution(
        finance, "ledger", "categories", "policy", "review_events", "anchor", "period_days", "exporters", "reviewers")
    if actor not in finance_readers:
        raise PermissionError
    if finance_name != name or not isinstance(categories, dict) or not categories or any(
            not _matches(key, r"[a-z][a-z0-9-]*") or kind not in ("income", "expense")
            for key, kind in categories.items()):
        raise ValueError("Invalid finance scope")
    policy = _policy(policy, categories)
    paths = (finance, ledger, _local(finance, reviews), journal, *sources.values())
    if len(set(paths)) != len(paths) or config in paths:
        raise ValueError("Finance, journal and source paths must be separate")
    scope = {"solution": name, "jurisdiction": policy["jurisdiction"], "currency": policy["currency"]}
    return Solution(config, finance, ledger, journal, scope, categories, sources, suppliers)


def _values(row):
    return tuple(row[key] for key in VALUES)


def _rows(records):
    if not isinstance(records, list) or not records:
        raise ValueError("Expected a nonempty record batch")
    ids, entries = set(), set()
    for row in records:
        _object(row, "id", "entry", *VALUES, "supplier", "document")
        _instant(row["time"])
        document = row["document"]
        if (not _matches(row["id"], RECORD_ID) or row["id"] in ids
                or not _matches(row["entry"], RECORD_ID) or row["entry"] in entries
                or not _matches(row["category"], r"[a-z][a-z0-9-]*") or type(row["amount_minor"]) is not int
                or row["amount_minor"] < 0 or (row["supplier"] is not None and not _matches(row["supplier"], KEY))
                or not isinstance(document, str) or not document.strip() or len(document) > 16384
                or not all(char.isprintable() or char in "\n\t" for char in document)):
            raise ValueError("Invalid or repeated record")
        ids.add(row["id"])
        entries.add(row["entry"])
    return records


def _package(solution, source):
    path = solution.sources.get(source)
    if path is None or solution_path(path, solution.config) != path:
        raise ValueError("Unknown or moved source")
    _regular(path)
    with path.open("rb") as file:
        data = file.read(MAX_PACKAGE + 1)
    if len(data) > MAX_PACKAGE:
        raise ValueError("Package exceeds limit")
    package = _object(json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys),
                      *solution.scope, "mode", "source", "records")
    if (package["mode"] != TEST_MODE or package["source"] != source
            or any(package[key] != value for key, value in solution.scope.items())):
        raise ValueError("Package outside its configured scope")
    records = _rows(package["records"])
    for row in records:
        supplier = row["supplier"]
        kind = solution.categories.get(row["category"])
        if kind is None or (supplier is not None and (supplier not in solution.suppliers or kind != "expense")):
            raise ValueError("Unknown category or supplier, or invoice is not an expense")
    return records


class Journal:
    def __init__(self, solution):
        self.events = []
        self.records = {}
        self.voids = {}
        self.active_entries = set()
        self.invoices = set()
        if solution_path(solution.journal, solution.config) != solution.journal:
            raise ValueError("Journal moved")
        try:
            events = _json(solution.journal)
        except FileNotFoundError:
            return
        if not isinstance(events, list):
            raise ValueError("Invalid journal")
        for event in events:
            common = ("scope", "time", "actor", "action", "outcome", "source", "reason")
            if isinstance(event, dict) and event.get("action") == IMPORT:
                _object(event, *common, "records")
                _rows(event["records"])
            else:
                _object(event, *common, "record")
                if event["action"] != VOID or not _matches(event["record"], RECORD_ID):
                    raise ValueError("Invalid correction event")
            _instant(event["time"])
            if (event["scope"] != solution.scope or event["outcome"] != "success"
                    or not _text(event["actor"]) or not _text(event["reason"]) or not _matches(event["source"], KEY)):
                raise ValueError("Invalid event scope or decision")
            self.add(event)
        self.events = events

    def status(self, source, row):
        key = source, row["id"]
        if key in self.records:
            previous, _ = self.records[key]
            return "already_imported" if row == previous and key not in self.voids else "conflict"
        if row["entry"] in self.active_entries or (row["supplier"], row["id"]) in self.invoices:
            return "conflict"
        return "new"

    def add(self, event):
        source = event["source"]
        if event["action"] == IMPORT:
            for row in event["records"]:
                if self.status(source, row) != "new":
                    raise ValueError("Duplicate journal import")
                key = source, row["id"]
                self.records[key] = row, event
                self.active_entries.add(row["entry"])
                if row["supplier"] is not None:
                    self.invoices.add((row["supplier"], row["id"]))
        else:
            key = source, event["record"]
            if key not in self.records or key in self.voids:
                raise ValueError("Invalid journal correction")
            self.voids[key] = event
            self.active_entries.remove(self.records[key][0]["entry"])


def _save(journal, event, path, directory):
    journal.add(event)
    journal.events.append(event)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(journal.events, file, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            file.close()
            temporary.replace(path)
            os.fsync(directory)
        finally:
            temporary.unlink(missing_ok=True)


def _ledger_matches(solution, records):
    _, _, entries = _ledger(solution.finance, solution.ledger, solution.scope, solution.categories)
    wanted = {row["entry"] for row in records}
    return {key: values for key, _, values in entries if key in wanted}


def _change(solution, action, actor, source, record, reason):
    directory = os.open(solution.journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        journal = Journal(solution)
        event = {"scope": solution.scope, "actor": actor, "outcome": "success", "source": source, "reason": reason,
                 "time": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
        if action == "import":
            try:
                records = _package(solution, source)
            except ERRORS:
                return "source_unavailable"
            if any(not solution.visible(row, actor) for row in records):
                return "denied"
            statuses = {journal.status(source, row) for row in records}
            if statuses == {"already_imported"}:
                return "already_imported"
            if "conflict" in statuses:
                return "conflict"
            additions = [row for row in records if journal.status(source, row) == "new"]
            try:
                matches = _ledger_matches(solution, additions)
            except ERRORS:
                return "ledger_unavailable"
            if any(matches.get(row["entry"]) != _values(row) for row in additions):
                return "unmatched"
            _save(journal, {**event, "action": IMPORT, "records": additions}, solution.journal, directory)
            return "imported"
        key = source, record
        previous = journal.records.get(key)
        if previous is None or not solution.visible(previous[0], actor):
            return "not_found"
        if key in journal.voids:
            return "already_voided" if journal.voids[key]["reason"] == reason else "conflict"
        _save(journal, {**event, "action": VOID, "record": record}, solution.journal, directory)
        return "voided"
    finally:
        os.close(directory)


def _show_row(messages, currency, source, row):
    supplier = row["supplier"]
    kind = messages["financial_record"] if supplier is None else messages["invoice"].format(supplier=supplier)
    print(messages["row"].format(source=source, kind=kind, id=row["id"], entry=row["entry"],
                                 time=row["time"], category=row["category"], amount_minor=row["amount_minor"],
                                 currency=currency))


def _report(solution, action, actor, source, record, messages):
    journal = Journal(solution)
    currency = solution.scope["currency"]
    if action == "preview":
        try:
            records = [row for row in _package(solution, source) if solution.visible(row, actor)]
        except ERRORS:
            return "source_unavailable"
        if not records:
            return "empty"
        try:
            matches = _ledger_matches(solution, records)
        except ERRORS:
            return "ledger_unavailable"
        for row in records:
            status = journal.status(source, row)
            if status == "new":
                status = "matched" if matches.get(row["entry"]) == _values(row) else "unmatched"
            _show_row(messages, currency, source, row)
            print(messages[status])
    elif action == "list":
        found = False
        for key, (row, _) in journal.records.items():
            if solution.visible(row, actor):
                found = True
                _show_row(messages, currency, key[0], row)
                print(messages["voided" if key in journal.voids else "imported"])
        if not found:
            return "empty"
    else:
        key = source, record
        previous = journal.records.get(key)
        if previous is None or not solution.visible(previous[0], actor):
            return "not_found"
        row, event = previous
        if action == "document":
            sys.stdout.write(row["document"])
        else:
            _show_row(messages, currency, source, row)
            print(messages["import_decision"].format(**event))
            if key in journal.voids:
                print(messages["void_decision"].format(**journal.voids[key]))
    return None


def _run(args, messages):
    action, selected = next(((key, getattr(args, key)) for key in ("preview", "import", "inspect", "document", "void")
                             if getattr(args, key) is not None), ("list", []))
    source, record = (selected + [None, None])[:2]
    if ((source is not None and not _matches(source, KEY)) or (record is not None and not _matches(record, RECORD_ID))
            or (not _text(args.reason) if action in ("import", "void") else args.reason is not None)):
        print(messages["invalid_arguments"], file=sys.stderr)
        return 2
    try:
        actor = pwd.getpwuid(os.getuid()).pw_name
        solution = _solution(args.solution, actor, action)
    except PermissionError:
        print(messages["denied"], file=sys.stderr)
        return 1
    except (*ERRORS, KeyError):
        print(messages["invalid_solution"], file=sys.stderr)
        return 2
    try:
        if action in ("import", "void"):
            status = _change(solution, action, actor, source, record, args.reason)
        else:
            status = _report(solution, action, actor, source, record, messages)
    except ERRORS:
        status = "journal_unavailable"
    if status is None:
        return 0
    success = status in ("imported", "voided", "already_imported", "already_voided", "empty")
    print(messages[status], file=sys.stdout if success else sys.stderr)
    return 0 if success else 1


def main():
    lang = "nl" if os.environ.get("FINANCE_LANG") == "nl" else "en"
    messages = _json(Path(__file__).with_name("locales") / f"reconciliation.{lang}.json")

    class ReconciliationParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = ReconciliationParser(add_help=False, allow_abbrev=False)
    parser.add_argument("solution")
    parser.add_argument("-h", "--help", action="help")
    action = parser.add_mutually_exclusive_group()
    for key, size in (("preview", 1), ("import", 1), ("inspect", 2), ("document", 2), ("void", 2)):
        action.add_argument(f"--{key}", nargs=size)
    parser.add_argument("--reason")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
