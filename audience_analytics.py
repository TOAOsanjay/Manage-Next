"""Read and enforce release policy on synthetic, solution-local period aggregates."""

import json
import stat
from pathlib import Path

from auditlog import unique_keys
from reporting import solution_path


class LocalAggregateAdapter:
    def __init__(self, config, scope, policy):
        if (not isinstance(policy, dict)
                or policy.keys() != {"mode", "audience", "visits", "minimum_group_size", "retention_days"}
                or policy["mode"] != "synthetic-test-only"):
            raise ValueError("Expected an explicit synthetic aggregate policy")
        minimum = policy["minimum_group_size"]
        retention = policy["retention_days"]
        if type(minimum) is not int or minimum < 2 or type(retention) is not int or retention < 1:
            raise ValueError("Invalid aggregate threshold or retention")
        sources = {}
        for metric in ("audience", "visits"):
            value = policy[metric]
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Expected a solution-local aggregate source")
            relative = Path(value)
            if not relative.parts or relative.is_absolute() or ".." in relative.parts:
                raise ValueError("Expected a solution-local aggregate source")
            sources[metric] = config.parent / relative
        if sources["audience"] == sources["visits"]:
            raise ValueError("Expected separate aggregate sources")
        self.config = config
        self.scope = scope
        self.sources = sources
        self.minimum = minimum
        self.retention = retention

    def read(self, start, end, today):
        """Return only releasable counts or safe states for the whole UTC period."""
        if (today - start).days > self.retention:
            return {metric: ("expired", None) for metric in self.sources}
        return {metric: self._read_source(metric, path, start, end) for metric, path in self.sources.items()}

    def _read_source(self, metric, path, start, end):
        try:
            source = solution_path(path, self.config)
            if not stat.S_ISREG(source.stat().st_mode):
                raise ValueError("Expected a regular aggregate export file")
            with source.open(encoding="utf-8") as file:
                export = json.load(file, object_pairs_hook=unique_keys)
            if (not isinstance(export, dict) or export.keys() != {"mode", "scope", "metric", "periods"}
                    or export["mode"] != "synthetic-test-only" or export["scope"] != self.scope
                    or export["metric"] != metric or not isinstance(export["periods"], dict)):
                raise ValueError("Invalid synthetic aggregate source")
            key = start.isoformat()
            if key not in export["periods"]:
                return "incomplete", None
            period = export["periods"][key]
            fields = {"end", "count"} if metric == "audience" else {"end", "count", "contributors"}
            if not isinstance(period, dict) or period.keys() != fields or period["end"] != end.isoformat():
                raise ValueError("Invalid period aggregate")
            count = period["count"]
            people = count if metric == "audience" else period["contributors"]
            if (type(count) is not int or type(people) is not int or not 0 <= people <= count
                    or (count == 0) != (people == 0)):
                raise ValueError("Invalid aggregate counts")
        except (OSError, ValueError, RuntimeError):
            return "failed", None
        if 0 < people < self.minimum:
            return "withheld", None
        return "available", count
