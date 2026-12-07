"""Observe synthetic solution costs and record scoped budget changes."""

import argparse
import json
import os
import pwd
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from finance import TEST_MODE, _error, _grant, _json, _load_finance_solution, _object, _policy
from reporting import _instant, report_date, solution_path
from snapshot import locked_directory, write_snapshot

BUDGET_UPDATED = "finance.cost-budget.updated"
STREAMS = ("measured", "forecast")


def _local_path(config, value):
    if not isinstance(value, str) or not value.isprintable():
        raise ValueError("Expected a solution-local path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected a solution-local path")
    return solution_path(config.parent / path, config)


def _period(start, anchor, days):
    offset = (start - anchor).days
    if offset < 0 or offset % days:
        raise ValueError("Expected an aligned period start")
    return {"period_start": f"{start}T00:00:00Z", "period_end": f"{start + timedelta(days=days)}T00:00:00Z"}


def _row_period(row, anchor, days):
    start = _instant(row["period_start"]).date()
    if any(row[key] != value for key, value in _period(start, anchor, days).items()):
        raise ValueError("Invalid cost period")
    return start


def _reading(state, amount=None, observed_at=None):
    return {"state": state, "amount_minor": amount, "observed_at": observed_at}


def _observations(config, path, scope, anchor, days, selected, as_of, max_age):
    try:
        source = _object(_json(solution_path(path, config)), *scope, "mode", "periods")
        if source["mode"] != TEST_MODE or any(source[key] != value for key, value in scope.items()):
            raise ValueError("Invalid observation source scope")
        if not isinstance(source["periods"], list):
            raise ValueError("Expected a list of periods")
        seen = set()
        readings = {kind: _reading("missing") for kind in STREAMS}
        for row in source["periods"]:
            _object(row, "period_start", "period_end", *STREAMS)
            start = _row_period(row, anchor, days)
            if start in seen:
                raise ValueError("Duplicate period")
            seen.add(start)
            for kind in STREAMS:
                if row[kind] is None:
                    continue
                entry = _object(row[kind], "observed_at", "amount_minor")
                observed = _instant(entry["observed_at"]).date()
                amount = entry["amount_minor"]
                if type(amount) is not int or amount < 0 or (kind == "measured" and observed < start):
                    raise ValueError("Invalid cost observation")
                if start != selected:
                    continue
                age = (as_of - observed).days
                state = "future" if age < 0 else "stale" if age > max_age else "available"
                readings[kind] = _reading(state, amount if state == "available" else None, entry["observed_at"])
        return readings
    except FileNotFoundError:
        return {kind: _reading("missing") for kind in STREAMS}
    except (OSError, ValueError, RuntimeError, OverflowError):
        return {kind: _reading("invalid") for kind in STREAMS}


def _budget(limit, threshold):
    if type(limit) is not int or limit <= 0 or type(threshold) is not int or not 1 <= threshold <= 100:
        raise ValueError("Expected a positive limit and a whole percent from 1 to 100")
    return {"limit_minor": limit, "warning_percent": threshold}


def _budget_history(config, journal, scope, anchor, days, selected):
    if solution_path(journal, config) != journal:
        raise ValueError("Budget journal moved")
    try:
        events = _json(journal)
    except FileNotFoundError:
        return [], None
    if not isinstance(events, list):
        raise ValueError("Invalid budget journal")
    current = None
    for event in events:
        _object(event, *scope, "period_start", "period_end", "time", "actor", "action", "outcome",
                "limit_minor", "warning_percent")
        start = _row_period(event, anchor, days)
        _instant(event["time"])
        if (any(event[key] != value for key, value in scope.items())
                or not isinstance(event["actor"], str) or not event["actor"].isprintable()
                or event["action"] != BUDGET_UPDATED or event["outcome"] != "success"):
            raise ValueError("Invalid budget event")
        budget = _budget(event["limit_minor"], event["warning_percent"])
        if start == selected:
            current = budget
    return events, current


def _set_budget(config, journal, scope, anchor, days, selected, period, change, actor):
    # The latest event is the budget; there is no separate unaudited state to update.
    with locked_directory(journal.parent):
        events, current = _budget_history(config, journal, scope, anchor, days, selected)
        if current == change:
            return "unchanged"
        events.append({**scope, **period, **change, "actor": actor, "action": BUDGET_UPDATED,
                       "outcome": "success", "time": datetime.now(timezone.utc).isoformat(timespec="seconds")[:-6] + "Z"})
        write_snapshot(journal, events)
    return "updated"


def _warning(reading, budget):
    amount = reading["amount_minor"]
    if budget is None or amount is None:
        return "not_evaluated"
    limit = budget["limit_minor"]
    if amount >= limit:
        return "limit_reached"
    return "warning" if amount * 100 >= limit * budget["warning_percent"] else "below_warning"


def _run(args, messages):
    try:
        start = report_date(args.period_start)
        as_of = report_date(args.as_of) if args.as_of is not None else datetime.now(timezone.utc).date()
    except ValueError:
        return _error(messages, "invalid_date", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        name, ledger, readers, anchor, days, categories, policy, exporters, _, review, settings = (
            _load_finance_solution(config))
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(messages, "denied", 1)
        _object(settings, "source", "budget_events", "budget_editors", "max_age_days")
        editors = _grant(settings["budget_editors"], readers)
        if (args.export and actor not in _grant(exporters, readers)) or (args.set_budget and actor not in editors):
            return _error(messages, "denied", 1)
        anchor = report_date(anchor)
        age = settings["max_age_days"]
        if (not name.isprintable() or type(days) is not int or days <= 0 or type(age) is not int or age < 0
                or not isinstance(categories, dict)):
            raise ValueError("Invalid cost reporting configuration")
        policy = _policy(policy, categories)
        source = _local_path(config, settings["source"])
        journal = _local_path(config, settings["budget_events"])
        if len({source, journal, ledger, _local_path(config, review)}) != 4:
            raise ValueError("Finance and cost storage must use separate paths")
    except (OSError, ValueError, RuntimeError, KeyError):
        return _error(messages, "invalid_solution", 2)
    try:
        period = _period(start, anchor, days)
    except (ValueError, OverflowError):
        return _error(messages, "invalid_period", 2)
    scope = {"solution": name, "policy_id": policy["id"], "jurisdiction": policy["jurisdiction"],
             "currency": policy["currency"]}
    if args.set_budget:
        try:
            change = _budget(*args.set_budget)
        except ValueError:
            return _error(messages, "invalid_budget", 2)
        try:
            status = _set_budget(config, journal, scope, anchor, days, start, period, change, actor)
        except (OSError, ValueError, RuntimeError, OverflowError):
            return _error(messages, "journal_failed", 1)
        print(messages["context"].format(**scope, **period))
        print(messages[status].format(**change))
        return 0
    try:
        _, budget = _budget_history(config, journal, scope, anchor, days, start)
    except (OSError, ValueError, RuntimeError, OverflowError):
        return _error(messages, "journal_failed", 1)
    readings = _observations(config, source, scope, anchor, days, start, as_of, age)
    for reading in readings.values():
        reading["warning"] = _warning(reading, budget)
    if args.export:
        print(json.dumps({"version": 1, **scope, **period, "as_of": as_of.isoformat(), "mode": TEST_MODE,
                          "production_approval_required": True, "budget": budget, **readings}))
    else:
        print(messages["context"].format(**scope, **period))
        print(messages["as_of"].format(as_of=as_of))
        print(messages["no_budget"] if budget is None else messages["budget"].format(**budget))
        for kind, reading in readings.items():
            state = reading["state"]
            value = messages[state].format(**reading)
            print(messages[kind].format(value=value, warning=messages[reading["warning"]]))
    return 0


def main():
    lang = "nl" if os.environ.get("COSTS_LANG") == "nl" else "en"
    catalog = Path(__file__).with_name("locales") / f"costs.{lang}.json"
    messages = json.loads(catalog.read_text(encoding="utf-8"))

    class CostParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = CostParser(add_help=False, allow_abbrev=False)
    parser.add_argument("solution")
    parser.add_argument("--period-start", required=True)
    parser.add_argument("--as-of")
    parser.add_argument("-h", "--help", action="help")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--export", action="store_true")
    action.add_argument("--set-budget", nargs=2, type=int)
    args = parser.parse_args()
    if args.set_budget and args.as_of is not None:
        parser.error("--as-of applies only to reporting")
    return _run(args, messages)


if __name__ == "__main__":
    sys.exit(main())
