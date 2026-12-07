"""Read-only platform resource inspection from solution-scoped observations."""

import json
import re
import sys
from html import escape
from itertools import islice
from pathlib import Path
from string import Template
from urllib.parse import parse_qs

from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, page_link, reply, serve_local, unique_keys


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name("locales") / f"resources.{lang}.json").read_text(encoding="utf-8"))}
    for lang, common in COMMON_MESSAGES.items()
}
RESOURCE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,62}")
KINDS = ("service", "storage")
LIFECYCLES = ("active", "inactive")
HEALTH = ("healthy", "degraded", "unhealthy")
DIAGNOSTICS = ("probe_failed", "capacity_low", "dependency_unavailable", "restart_observed", "ready")
RESOURCE_LIMIT = 20
OBSERVATION_LIMIT = 3
MAX_OBSERVATION_AGE = 300
SNAPSHOT_LIMIT = 256 * 1024


class SyntheticJsonAdapter:
    """Read a local fixture; never connect to the platform it represents."""

    def __init__(self, source, config):
        self.source = source
        self.config = config

    def read(self):
        path = self.source.resolve(strict=True)
        if path == self.config or not path.is_relative_to(self.config.parent) or not path.is_file():
            raise ValueError("Invalid inventory source")
        with path.open("rb") as stream:
            data = stream.read(SNAPSHOT_LIMIT + 1)
        if len(data) > SNAPSHOT_LIMIT:
            raise ValueError("Inventory snapshot exceeds its size limit")
        rows = json.loads(data.decode("utf-8"), object_pairs_hook=unique_keys)
        if not isinstance(rows, dict):
            raise ValueError("Expected an inventory keyed by resource ID")
        return rows


ADAPTERS = {"synthetic-json": SyntheticJsonAdapter}


def _summary(resource_id, record):
    if not isinstance(record, dict) or record.get("kind") not in KINDS:
        raise ValueError("Invalid resource summary")
    return {"id": resource_id, "kind": record["kind"]}


def _observation(value, allowed):
    if value is None:
        return {"state": "absent"}
    if value not in allowed:
        return {"state": "unavailable"}
    return {"state": "available", "value": value}


def _bounded_values(value, allowed):
    if not isinstance(value, list):
        raise ValueError("Invalid observation list")
    items = {}
    truncated = False
    for item in value:
        if not isinstance(item, str):
            raise ValueError("Invalid observation list entry")
        if not truncated and item in allowed and item not in items:
            if len(items) == OBSERVATION_LIMIT:
                truncated = True
            else:
                items[item] = None
    return list(items) or None, truncated


def _relationship(value, scope):
    return _bounded_values(value, scope)


def _diagnostic_codes(value, _scope):
    return _bounded_values(value, DIAGNOSTICS)


def _percentage(value, _scope):
    if type(value) is not int or not 0 <= value <= 100:
        raise ValueError("Invalid percentage")
    return value, False


def _policy_summary(value, _scope):
    if value not in ("restricted", "not_restricted"):
        raise ValueError("Invalid policy summary")
    return value, False


OBSERVATION_ADAPTERS = {
    "relationships": ("synthetic-relationships", {"depends_on": _relationship}),
    "diagnostics": ("synthetic-diagnostics", {"codes": _diagnostic_codes}),
    "metrics": ("synthetic-metrics", {"cpu_percent": _percentage, "memory_percent": _percentage}),
    "network_policy": ("synthetic-network-policy", {"ingress": _policy_summary, "egress": _policy_summary}),
}


class SyntheticObservationAdapter(SyntheticJsonAdapter):
    """Project one resource through the adapter's explicitly approved fields."""

    def __init__(self, source, config, fields):
        super().__init__(source, config)
        self.fields = fields

    def observe(self, resource_id, scope):
        try:
            rows = self.read()
            if resource_id not in rows:
                return {"state": "absent"}
            row = rows[resource_id]
            if not isinstance(row, dict):
                raise ValueError("Invalid resource observation")
            projected = {}
            truncated = False
            for field, project in self.fields.items():
                if field in row:
                    value, partial = project(row[field], scope)
                    if value is not None:
                        projected[field] = value
                        truncated |= partial
            if not projected:
                return {"state": "absent"}
            age = row.get("age_seconds")
            if type(age) is not int or age < 0:
                raise ValueError("Invalid synthetic observation age")
            if age > MAX_OBSERVATION_AGE:
                return {"state": "stale"}
            return {"state": "truncated" if truncated else "available", **projected}
        except (OSError, ValueError, RuntimeError):
            return {"state": "unavailable"}


def _approved_observers(config, approvals):
    if approvals is None:
        return {}
    if not isinstance(approvals, dict) or not approvals.keys() <= OBSERVATION_ADAPTERS.keys():
        raise ValueError("Expected registered observation categories")
    observers = {}
    for category, grant in approvals.items():
        if not isinstance(grant, dict) or grant.keys() != {"adapter", "source", "fields"}:
            raise ValueError("Expected adapter, source and field approval")
        name, schema = OBSERVATION_ADAPTERS[category]
        fields = grant["fields"]
        if (grant["adapter"] != name or not isinstance(fields, list) or not fields
                or any(not isinstance(field, str) or field not in schema for field in fields)
                or len(fields) != len(set(fields))):
            raise ValueError("Unsupported observation adapter or field approval")
        source = grant["source"]
        if not isinstance(source, str) or not source.strip() or "\0" in source:
            raise ValueError("Expected a relative observation source")
        relative = Path(source)
        if relative.is_absolute() or ".." in relative.parts or relative == Path("."):
            raise ValueError("Observation source must stay inside the solution directory")
        observers[category] = SyntheticObservationAdapter(
            config.parent / relative, config, {field: schema[field] for field in fields})
    return observers


def _inspect(adapter, observers, scope, resource_id):
    # Reject out-of-scope detail requests before touching the adapter.
    if resource_id is not None and resource_id not in scope:
        return "404 Not Found", {"state": "absent"}
    try:
        rows = adapter.read()
        if resource_id is None:
            matching = (key for key in rows if key in scope)
            ids = list(islice(matching, RESOURCE_LIMIT + 1))
            if not ids:
                return "200 OK", {"state": "absent", "resources": []}
            return "200 OK", {
                "state": "truncated" if len(ids) > RESOURCE_LIMIT else "available",
                "resources": [_summary(key, rows[key]) for key in ids[:RESOURCE_LIMIT]],
            }
        if resource_id not in rows:
            return "404 Not Found", {"state": "absent"}
        record = rows[resource_id]
        return "200 OK", {"state": "available", "resource": {
            **_summary(resource_id, record),
            "lifecycle": _observation(record.get("lifecycle"), LIFECYCLES),
            "health": _observation(record.get("health"), HEALTH),
            **{category: observer.observe(resource_id, scope) for category, observer in observers.items()},
        }}
    except (OSError, ValueError, RuntimeError):
        # Never disclose paths, adapter errors, raw configuration or diagnostic text.
        return "503 Service Unavailable", {"state": "unavailable"}


def _render(result, resource_id, lang):
    m = MESSAGES[lang]
    state = result["state"]
    if resource_id is None:
        body = f'<h2>{m["inventory_title"]}</h2>'
        if state != "available":
            body += f'<p>{m["inventory_" + state]}</p>'
        if result.get("resources"):
            body += "<ul>" + "".join(
                f'<li><a href="{page_link(lang, resource=row["id"])}">{escape(row["id"])}</a>'
                f' · {m[row["kind"]]}</li>' for row in result["resources"]
            ) + "</ul>"
        return f'<section>{body}</section>'

    back = f'<p><a href="{page_link(lang)}">{m["back"]}</a></p>'
    if state != "available":
        return back + f'<section><h2>{m["detail"]}</h2><p>{m["detail_" + state]}</p></section>'

    def value(observation):
        return m[observation.get("value", observation["state"])]

    row = result["resource"]
    observation_sections = []
    for category in OBSERVATION_ADAPTERS:
        if category not in row:
            continue
        observation = row[category]
        state = observation["state"]
        body = ""
        if state != "available":
            key = f"{category}_truncated" if state == "truncated" else state
            body += f"<p>{m[key]}</p>"
        if "codes" in observation:
            body += "<ul>" + "".join(f"<li>{m[code]}</li>" for code in observation["codes"]) + "</ul>"
        if "depends_on" in observation:
            body += f'<p>{m["depends_on"]}</p><ul>' + "".join(
                f"<li>{escape(target)}</li>" for target in observation["depends_on"]
            ) + "</ul>"
        pairs = []
        for field in ("cpu_percent", "memory_percent", "ingress", "egress"):
            if field in observation:
                reading = observation[field]
                text = f"{reading}%" if field.endswith("_percent") else m[reading]
                pairs.append(f"<dt>{m[field]}</dt><dd>{text}</dd>")
        if pairs:
            body += "<dl>" + "".join(pairs) + "</dl>"
        observation_sections.append(f"<section><h2>{m[category]}</h2>{body}</section>")
    return (back + f'<section><h2>{escape(row["id"])}</h2><dl>'
            f'<dt>{m["kind"]}</dt><dd>{m[row["kind"]]}</dd>'
            f'<dt>{m["lifecycle"]}</dt><dd>{value(row["lifecycle"])}</dd></dl></section>'
            f'<section><h2>{m["health"]}</h2><p>{value(row["health"])}</p></section>'
            + "".join(observation_sections))


def create_app(config_path):
    """Require a solution reader grant from the trusted WSGI gateway."""
    try:
        config = Path(config_path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError("Cannot resolve solution configuration") from error
    name, source, readers, adapter_name, ids, approvals = load_solution(
        config, "inventory", "adapter", "resource_ids", optional=("observations",))
    if not isinstance(adapter_name, str) or adapter_name not in ADAPTERS:
        raise ValueError("Unsupported inventory adapter")
    if not isinstance(ids, list) or any(not isinstance(key, str) or not RESOURCE_ID.fullmatch(key) for key in ids):
        raise ValueError("Expected an array of public resource IDs")
    scope = frozenset(ids)
    if len(scope) != len(ids):
        raise ValueError("Duplicate resource ID in solution scope")
    adapter = ADAPTERS[adapter_name](source, config)
    observers = _approved_observers(config, approvals)
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))
    name = escape(name)

    def application(env, start):
        route = env["PATH_INFO"]
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        lang = "nl" if language == ["nl"] else "en"
        messages = MESSAGES[lang]
        if route not in ("/", "/api/resources"):
            return reply(start, "404 Not Found", messages["not_found"])
        if env.get("REMOTE_USER") not in readers:
            return reply(start, "403 Forbidden", messages["forbidden"])
        if env["REQUEST_METHOD"] != "GET":
            return reply(start, "405 Method Not Allowed", messages["read_only"], headers=[("Allow", "GET")])
        selection = query.pop("resource", None)
        if (query or language not in (["en"], ["nl"])
                or (selection is not None and (len(selection) != 1 or not RESOURCE_ID.fullmatch(selection[0])))):
            return reply(start, "400 Bad Request", messages["invalid_selection"])
        resource_id = selection[0] if selection is not None else None
        status, result = _inspect(adapter, observers, scope, resource_id)
        if route == "/api/resources":
            return reply(start, status, json.dumps(result), "application/json")

        other = "en" if lang == "nl" else "nl"
        html = template.substitute(lang=lang, name=name, title=messages["title"], disclaimer=messages["disclaimer"],
                                   content=_render(result, resource_id, lang), other=other,
                                   other_href=page_link(other, resource=resource_id if result["state"] != "absent" else None),
                                   other_label=MESSAGES[other]["language_name"])
        return reply(start, status, html, "text/html")

    return application


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "RESOURCES_LANG"))
