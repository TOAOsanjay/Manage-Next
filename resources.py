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
DIAGNOSTIC_LIMIT = 3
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


def _diagnostics(value):
    if value is None or value == []:
        return {"state": "absent"}
    if not isinstance(value, list) or any(code not in DIAGNOSTICS for code in value):
        return {"state": "unavailable"}
    codes = list(dict.fromkeys(value))
    return {"state": "truncated" if len(codes) > DIAGNOSTIC_LIMIT else "available",
            "codes": codes[:DIAGNOSTIC_LIMIT]}


def _inspect(adapter, scope, resource_id):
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
            "diagnostics": _diagnostics(record.get("diagnostics")),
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
    diagnostics = row["diagnostics"]
    codes = diagnostics.get("codes", ())
    diagnostic_body = (f'<p>{m[diagnostics["state"]]}</p>' if diagnostics["state"] != "available" else "")
    if codes:
        diagnostic_body += "<ul>" + "".join(f'<li>{m[code]}</li>' for code in codes) + "</ul>"
    return (back + f'<section><h2>{escape(row["id"])}</h2><dl>'
            f'<dt>{m["kind"]}</dt><dd>{m[row["kind"]]}</dd>'
            f'<dt>{m["lifecycle"]}</dt><dd>{value(row["lifecycle"])}</dd></dl></section>'
            f'<section><h2>{m["health"]}</h2><p>{value(row["health"])}</p></section>'
            f'<section><h2>{m["diagnostics"]}</h2>{diagnostic_body}</section>')


def create_app(config_path):
    """Require a solution reader grant from the trusted WSGI gateway."""
    try:
        config = Path(config_path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError("Cannot resolve solution configuration") from error
    name, source, readers, adapter_name, ids = load_solution(config, "inventory", "adapter", "resource_ids")
    if not isinstance(adapter_name, str) or adapter_name not in ADAPTERS:
        raise ValueError("Unsupported inventory adapter")
    if not isinstance(ids, list) or any(not isinstance(key, str) or not RESOURCE_ID.fullmatch(key) for key in ids):
        raise ValueError("Expected an array of public resource IDs")
    scope = frozenset(ids)
    if len(scope) != len(ids):
        raise ValueError("Duplicate resource ID in solution scope")
    adapter = ADAPTERS[adapter_name](source, config)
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
        status, result = _inspect(adapter, scope, resource_id)
        if route == "/api/resources":
            return reply(start, status, json.dumps(result), "application/json")

        other = "en" if lang == "nl" else "nl"
        html = template.substitute(lang=lang, name=name, title=messages["title"], disclaimer=messages["disclaimer"],
                                   content=_render(result, resource_id, lang), other=other,
                                   other_href=page_link(other, resource=resource_id),
                                   other_label=MESSAGES[other]["language_name"])
        return reply(start, status, html, "text/html")

    return application


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "RESOURCES_LANG"))
