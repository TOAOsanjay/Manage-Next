"""One-shot operational report for an operator or a solution's scheduled job."""

import argparse
import json
import os
import pwd
import socket
import stat
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

from auditlog import OUTCOMES, load_solution, unique_keys


def _date(value):
    if not isinstance(value, str):
        raise ValueError("Expected a date")
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Expected YYYY-MM-DD")
    return parsed


def _instant(value):
    if not isinstance(value, str) or not value.endswith("Z"):
        raise ValueError("Expected a UTC timestamp")
    parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    if parsed.isoformat(timespec="seconds") != value[:-1] + "+00:00":
        raise ValueError("Expected YYYY-MM-DDTHH:MM:SSZ")
    return parsed


def _utc(day):
    return datetime.combine(day, time.min, timezone.utc)


def _completed_period(as_of, anchor, days):
    elapsed = (as_of - anchor).days
    if elapsed < days:
        return None
    end = as_of - timedelta(days=elapsed % days)
    return end - timedelta(days=days), end


def _solution_path(path, config):
    resolved = path.resolve()
    if resolved in (config, config.parent) or not resolved.is_relative_to(config.parent):
        raise ValueError("Expected a separate path inside the solution directory")
    return resolved


def _counts(config, source, start, end):
    try:
        source = _solution_path(source, config)
        if not stat.S_ISREG(source.stat().st_mode):
            raise ValueError("Expected a regular export file")
        with source.open(encoding="utf-8") as file:
            export = json.load(file, object_pairs_hook=unique_keys)
        if not isinstance(export, dict) or export.keys() != {"coverage_start", "coverage_end", "operations"}:
            raise ValueError("Invalid operations export")
        coverage_start = _instant(export["coverage_start"])
        coverage_end = _instant(export["coverage_end"])
        operations = export["operations"]
        if coverage_start >= coverage_end or not isinstance(operations, list):
            raise ValueError("Invalid operations coverage or records")

        total = failed = 0
        for row in operations:
            if not isinstance(row, dict) or row.get("outcome") not in OUTCOMES:
                raise ValueError("Invalid operation outcome")
            observed = _instant(row.get("time"))
            if not coverage_start <= observed < coverage_end:
                raise ValueError("Operation outside declared coverage")
            if start <= observed < end:
                total += 1
                failed += row["outcome"] == "failed"
        if coverage_start <= start and end <= coverage_end:
            return "available", total, failed
        return "incomplete", None, None
    except FileNotFoundError:
        return "missing", None, None
    except (OSError, ValueError, RuntimeError):
        return "failed", None, None


def _deliver(config, endpoint, report):
    path = _solution_path(config.parent / endpoint, config)
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(os.fspath(path))
        client.sendall((json.dumps(report) + "\n").encode("utf-8"))
        client.shutdown(socket.SHUT_WR)
        with client.makefile("rb") as response:
            if response.readline(4) != b"OK\n":
                raise ValueError("Receiver did not acknowledge the report")


def _run(args, messages, parser):
    try:
        as_of = _date(args.as_of) if args.as_of is not None else datetime.now(timezone.utc).date()
    except ValueError:
        parser.exit(2, f"{messages['usage']}\n{messages['invalid_date']}\n")
    try:
        config = Path(args.solution).resolve(strict=True)
        name, source, readers, anchor, days, endpoint = load_solution(
            config, "operations", "anchor", "period_days", "delivery")
        if pwd.getpwuid(os.getuid()).pw_name not in readers:
            print(messages["denied"], file=sys.stderr)
            return 1
        anchor = _date(anchor)
        if type(days) is not int or days <= 0:
            raise ValueError("Expected a positive whole number of days")
        source_name = source.relative_to(config.parent).as_posix()
        if not name.isprintable() or not source_name.isprintable():
            raise ValueError("Expected printable names")
        if endpoint is not None:
            if not isinstance(endpoint, str) or not endpoint.strip() or not endpoint.isprintable():
                raise ValueError("Expected a socket path or null")
            endpoint = Path(endpoint)
            if endpoint.is_absolute() or endpoint == Path(".") or ".." in endpoint.parts:
                raise ValueError("Expected a relative socket path")
    except (OSError, ValueError, RuntimeError, KeyError):
        print(messages["invalid_solution"], file=sys.stderr)
        return 2

    elapsed = (as_of - anchor).days
    if args.scheduled and (elapsed < days or elapsed % days):
        print(messages["not_due"].format(name=name))
        return 0
    period = _completed_period(as_of, anchor, days)
    if period is None:
        print(messages["no_period"].format(name=name), file=sys.stderr)
        return 2
    start, end = period
    state, total, failed = _counts(config, source, _utc(start), _utc(end))
    print(messages["title"].format(name=name))
    print(messages["period"].format(start=start, end=end))
    print(messages["source"].format(path=source_name))
    if state == "available":
        print(messages["total"].format(count=total))
        print(messages["failed_operations"].format(count=failed))
    print(messages[state])

    delivery = "disabled" if endpoint is None else "preview"
    if args.deliver and endpoint is not None:
        report = {"version": 1, "solution": name, "period_start": f"{start}T00:00:00Z",
                  "period_end": f"{end}T00:00:00Z", "source": source_name, "state": state,
                  "total_operations": total, "failed_operations": failed}
        try:
            _deliver(config, endpoint, report)
            delivery = "accepted"
        except (OSError, RuntimeError, ValueError):
            delivery = "delivery_failed"
    print(messages[delivery])
    return int(state in ("missing", "incomplete", "failed") or (args.deliver and delivery != "accepted"))


def main():
    lang = "nl" if os.environ.get("REPORTS_LANG") == "nl" else "en"
    catalog = Path(__file__).with_name("locales") / f"reports.{lang}.json"
    messages = json.loads(catalog.read_text(encoding="utf-8"))

    class ReportParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = ReportParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--as-of")
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--deliver", action="store_true")
    return _run(parser.parse_args(), messages, parser)


if __name__ == "__main__":
    sys.exit(main())
