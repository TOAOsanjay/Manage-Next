"""Read complete solution-local operation exports for UTC calendar periods."""

import json
import stat
from datetime import date, datetime, time, timezone

from auditlog import OUTCOMES, unique_keys


def report_date(value):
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


def solution_path(path, config):
    resolved = path.resolve()
    if resolved in (config, config.parent) or not resolved.is_relative_to(config.parent):
        raise ValueError("Expected a separate path inside the solution directory")
    return resolved


def operation_counts(config, source, start, end, *, daily=False):
    """Return (total, failed) buckets only for a fully covered, validated [start, end)."""
    try:
        source = solution_path(source, config)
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

        start_utc = datetime.combine(start, time.min, timezone.utc)
        end_utc = datetime.combine(end, time.min, timezone.utc)
        complete = coverage_start <= start_utc and end_utc <= coverage_end
        counts = [[0, 0] for _ in range((end - start).days if daily else 1)] if complete else None
        for row in operations:
            if not isinstance(row, dict) or row.get("outcome") not in OUTCOMES:
                raise ValueError("Invalid operation outcome")
            observed = _instant(row.get("time"))
            if not coverage_start <= observed < coverage_end:
                raise ValueError("Operation outside declared coverage")
            if counts is not None and start_utc <= observed < end_utc:
                bucket = counts[(observed.date() - start).days if daily else 0]
                bucket[0] += 1
                bucket[1] += row["outcome"] == "failed"
        return ("available", counts) if complete else ("incomplete", None)
    except FileNotFoundError:
        return "missing", None
    except (OSError, ValueError, RuntimeError):
        return "failed", None
