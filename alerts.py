"""Read-only WSGI alert register backed by a solution's monitoring snapshot."""

import json
import sys
from datetime import datetime, timezone
from functools import partial
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlsplit

from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, page_link, reply, serve_local, unique_keys


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name("locales") / f"alerts.{lang}.json").read_text(encoding="utf-8"))}
    for lang, common in COMMON_MESSAGES.items()
}


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected non-blank text")
    value.encode("utf-8")
    return value


def _incident_url(value):
    value = _text(value)
    if any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c == "\\" for c in value):
        raise ValueError("Invalid incident URL")
    url = urlsplit(value)
    if not (url.scheme == "https" and url.hostname and url.username is None):
        raise ValueError("Expected an HTTPS incident URL without credentials")
    return value


def _snapshot_alerts(snapshot):
    if not isinstance(snapshot.get("alerts"), list):
        raise ValueError("Expected an alert snapshot")
    for record in snapshot["alerts"]:
        if not isinstance(record, dict) or record.get("state") not in ("firing", "silenced"):
            raise ValueError("Invalid alert")
        incident_id = _text(record["incident_id"]) if "incident_id" in record else None
        yield _text(record.get("name")), record["state"], incident_id


def _monitoring_alerts(snapshot, source_id, approved_checks):
    if (snapshot.get("source_id") != source_id or snapshot.get("status") != "available"
            or not isinstance(snapshot.get("checks"), list)):
        raise ValueError("Monitoring source unavailable or out of scope")

    seen = set()
    for check in snapshot["checks"]:
        if not isinstance(check, dict):
            raise ValueError("Invalid monitoring check")
        check_id = _text(check.get("id"))
        name = approved_checks.get(check_id)
        if name is None:
            continue
        if check_id in seen:
            raise ValueError("Duplicate approved check")
        seen.add(check_id)
        state = check.get("status")
        if state == "ok":
            continue
        if state not in ("alerting", "muted"):
            raise ValueError("Approved check unavailable or invalid")
        incident_id = _text(check["incident_id"]) if "incident_id" in check else None
        yield name, "firing" if state == "alerting" else "silenced", incident_id
    if len(seen) != len(approved_checks):
        raise ValueError("Approved checks missing from the observation")


def _read_observation(source, config, incidents, now, max_age, read_alerts):
    path = source.resolve(strict=True)
    if path == config or not path.is_relative_to(config.parent) or not path.is_file():
        raise ValueError("Expected a separate file inside the solution directory")
    with path.open(encoding="utf-8") as file:
        snapshot = json.load(file, object_pairs_hook=unique_keys)
    if not isinstance(snapshot, dict):
        raise ValueError("Expected a monitoring observation")
    timestamp = _text(snapshot.get("observed_at"))
    observed = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if observed.isoformat(timespec="seconds") != timestamp[:-1] + "+00:00" or observed > now:
        raise ValueError("Invalid observation time")

    alerts = []
    state = "empty"
    for name, alert_state, incident_id in read_alerts(snapshot):
        row = {"name": name, "state": alert_state}
        incident_url = incidents.get(incident_id)
        if incident_url is not None:
            row.update(incident_id=incident_id, incident_url=incident_url)
        alerts.append(row)
        if alert_state == "firing" or state == "empty":
            state = alert_state
    result = {"state": state, "observed_at": timestamp, "alerts": alerts}
    if (now - observed).total_seconds() > max_age * 3600:
        result.update(state="stale", last_result=state)
    return result


def _render_alerts(alerts, messages):
    if not alerts:
        return ""
    parts = [f'<table><caption>{messages["reported_alerts"]}</caption><thead><tr>']
    parts.extend(f'<th scope="col">{messages[column]}</th>' for column in ("alert", "state", "incident"))
    parts.append("</tr></thead><tbody>")
    for row in alerts:
        incident = messages["no_incident"]
        if "incident_url" in row:
            label = messages["open_incident"].format(id=escape(row["incident_id"]))
            incident = f'<a href="{escape(row["incident_url"])}" rel="noreferrer">{label}</a>'
        parts.append(f'<tr><th scope="row">{escape(row["name"])}</th>'
                     f'<td>{messages[row["state"]]}</td><td>{incident}</td></tr>')
    parts.append("</tbody></table>")
    return "\n".join(parts)


def create_app(config_path, *, clock=partial(datetime.now, timezone.utc)):
    """Use the gateway's REMOTE_USER; open the adapter only for a granted reader."""
    try:
        config = Path(config_path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError("Cannot resolve solution configuration") from error
    name, source, readers, adapter, max_age, incidents, monitoring = load_solution(
        config, "alerts", "adapter", "max_age_hours", "incidents", optional=("monitoring",))
    if adapter == "json-snapshot" and monitoring is None:
        read_alerts = _snapshot_alerts
    elif adapter == "json-monitoring":
        if not isinstance(monitoring, dict) or monitoring.keys() != {"source_id", "checks"}:
            raise ValueError("Expected monitoring source identity and approved checks")
        checks = monitoring["checks"]
        if not isinstance(checks, dict) or not checks:
            raise ValueError("Expected a mapping of approved checks to display names")
        read_alerts = partial(_monitoring_alerts, source_id=_text(monitoring["source_id"]),
                              approved_checks={_text(key): _text(value) for key, value in checks.items()})
    else:
        raise ValueError("Invalid monitoring adapter configuration")
    if type(max_age) is not int or max_age <= 0 or not isinstance(incidents, dict):
        raise ValueError("Expected a positive whole-hour freshness limit and an incident mapping")
    incidents = {_text(key): _incident_url(value) for key, value in incidents.items()}
    name = escape(name)
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))

    def application(env, start):
        route = env["PATH_INFO"]
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        lang = "nl" if language == ["nl"] else "en"
        messages = MESSAGES[lang]
        if route not in ("/", "/api/alerts"):
            return reply(start, "404 Not Found", messages["not_found"])
        if env.get("REMOTE_USER") not in readers:
            return reply(start, "403 Forbidden", messages["forbidden"])
        if env["REQUEST_METHOD"] != "GET":
            return reply(start, "405 Method Not Allowed", messages["read_only"], headers=[("Allow", "GET")])
        if query or language not in (["en"], ["nl"]):
            return reply(start, "400 Bad Request", messages["invalid_selection"])

        try:
            status = _read_observation(source, config, incidents, clock(), max_age, read_alerts)
        except (OSError, ValueError, RuntimeError):
            status = {"state": "unavailable", "alerts": []}
        http_status = "503 Service Unavailable" if status["state"] == "unavailable" else "200 OK"
        if route == "/api/alerts":
            return reply(start, http_status, json.dumps(status), "application/json")

        state = status["state"]
        evidence = ""
        if state == "stale":
            evidence += "<p>" + messages["last_result"].format(result=messages[status["last_result"]]) + "</p>"
        if "observed_at" in status:
            timestamp = status["observed_at"]
            observed = f'<time datetime="{timestamp}">{timestamp.replace("T", " ")[:-1]} UTC</time>'
            evidence += "<p>" + messages["observed_at"].format(time=observed) + "</p>"
        other = "en" if lang == "nl" else "nl"
        html = template.substitute(lang=lang, name=name, title=messages["title"], disclaimer=messages["disclaimer"],
                                   source=messages["source"], state=messages[state], evidence=evidence,
                                   alerts=_render_alerts(status["alerts"], messages), other=other,
                                   other_href=page_link(other), other_label=MESSAGES[other]["language_name"])
        return reply(start, http_status, html, "text/html")

    return application


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "ALERTS_LANG"))
