"""Read-only WSGI backup coverage and recovery-test status block."""

import json
import re
import sys
from datetime import datetime, timezone
from functools import partial
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, quote, urlsplit

from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, reply, serve_local, unique_keys


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name("locales") / f"recovery.{lang}.json").read_text(encoding="utf-8"))}
    for lang, common in COMMON_MESSAGES.items()
}
CHECKS = ("backup_coverage", "recovery_test")
IDENTIFIER = r"[a-z0-9][a-z0-9-]{0,63}"
EVIDENCE_ROUTE = re.compile(f"/evidence/({IDENTIFIER})/({IDENTIFIER})/({IDENTIFIER})")
OBJECTIVES = ("rto_minutes", "rpo_minutes")
MEASUREMENTS = ("restore_minutes", "data_loss_minutes")


def _evidence_link(value):
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        return None
    try:
        value.encode("utf-8")
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and url.username is None:
            return value
    except ValueError:
        return None
    return None


def _observed_at(record, now):
    timestamp = record.get("observed_at")
    if not isinstance(timestamp, str):
        raise ValueError("Expected an observation time")
    observed = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if observed.isoformat(timespec="seconds") != timestamp[:-1] + "+00:00" or observed > now:
        raise ValueError("Invalid observation time")
    return observed


def _observation(check, record, now, max_age):
    if not isinstance(record, dict):
        raise ValueError("Invalid observation")
    observed = _observed_at(record, now)

    details = {}
    if check == "backup_coverage":
        protected, expected = record.get("protected"), record.get("expected")
        if type(protected) is not int or type(expected) is not int or not 0 <= protected <= expected or expected == 0:
            raise ValueError("Expected coverage of a non-empty inventory")
        result = "covered" if protected == expected else "failed"
        details = {"protected": protected, "expected": expected}
    else:
        result = record.get("result")
        if result not in ("passed", "failed"):
            raise ValueError("Expected a pass or failure")
        evidence = _evidence_link(record.get("restore_evidence_url"))
        if evidence:
            details["restore_evidence_url"] = evidence
    fresh = (now - observed).total_seconds() <= max_age * 3600
    return {"state": result if fresh else "stale", "last_result": result,
            "observed_at": record["observed_at"], **details}


def _read_local_json(source, config):
    resolved = source.resolve(strict=True)
    if resolved == config or not resolved.is_relative_to(config.parent) or not resolved.is_file():
        raise ValueError("Expected a regular observation file inside the solution directory")
    with resolved.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _read_snapshot(source, config):
    snapshot = _read_local_json(source, config)
    if not isinstance(snapshot, dict) or snapshot.keys() - set(CHECKS):
        raise ValueError("Invalid status snapshot")
    return snapshot


def _status(snapshot, limits, now):
    status = {}
    for check, max_age in limits.items():
        if snapshot is None:
            row = {"state": "unavailable"}
        elif snapshot.get(check) is None:
            row = {"state": "absent"}
        else:
            try:
                row = _observation(check, snapshot[check], now, max_age)
            except ValueError:
                row = {"state": "unavailable"}
        status[check] = {"max_age_hours": max_age, **row}
    return status


def _text(value):
    if not isinstance(value, str) or not value.strip():
        return False
    value.encode("utf-8")
    return True


def _localized(value):
    return (isinstance(value, dict) and value.keys() == MESSAGES.keys()
            and all(_text(text) for text in value.values()))


def _minutes(record, fields):
    return all(type(record.get(key)) is int and record[key] >= 0 for key in fields)


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(IDENTIFIER, value) is not None


def _scenario_config(config, settings):
    if settings is None:
        return None, None, {}
    if (not isinstance(settings, dict) or settings.keys() != {"scope", "source", "definitions"}
            or not _identifier(settings["scope"]) or not _text(settings["source"])):
        raise ValueError("Expected a scoped scenario source and definitions")
    relative = Path(settings["source"])
    if relative.is_absolute() or ".." in relative.parts or relative == Path("."):
        raise ValueError("Scenario source must stay inside the solution directory")
    definitions = settings["definitions"]
    if not isinstance(definitions, dict) or not definitions:
        raise ValueError("Expected one or more scenario definitions")
    for key, definition in definitions.items():
        if (not _identifier(key) or not isinstance(definition, dict)
                or not {"label"} <= definition.keys() <= {"label", "objectives"}
                or not _localized(definition["label"])):
            raise ValueError("Expected a scenario identifier and bilingual label")
        target = definition.get("objectives")
        if target is not None and (not isinstance(target, dict) or target.keys() != {*OBJECTIVES, "approval_ref"}
                                   or not _minutes(target, OBJECTIVES) or not _text(target["approval_ref"])):
            raise ValueError("Expected RTO, RPO and a service-owner approval reference")
    return settings["scope"], config.parent / relative, definitions


def _read_drills(source, config, scope):
    try:
        data = _read_local_json(source, config)
        if (isinstance(data, dict) and data.keys() == {"scope", "drills"}
                and data["scope"] == scope and isinstance(data["drills"], dict)):
            return data["drills"]
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _scenario_status(definition, drills, key, now, max_age):
    objectives = definition.get("objectives")
    row = {"label": definition["label"], "objectives": objectives, "max_age_hours": max_age}
    if drills is None:
        return dict(row, state="unavailable", reason="source_unavailable"), None
    drill = drills.get(key)
    if drill is None:
        return dict(row, state="unknown", reason="untested"), None
    try:
        if (not isinstance(drill, dict) or drill.keys() != {"id", "observed_at", "report", *MEASUREMENTS}
                or not _identifier(drill["id"]) or not _minutes(drill, MEASUREMENTS)
                or not _localized(drill["report"])):
            raise ValueError("Invalid recovery drill")
        observed = _observed_at(drill, now)
    except ValueError:
        return dict(row, state="unavailable", reason="invalid_observation"), None
    row["observed_at"] = drill["observed_at"]
    row["measurements"] = {field: drill[field] for field in MEASUREMENTS}
    if (now - observed).total_seconds() > max_age * 3600:
        row.update(state="expired", reason="evidence_expired")
    elif objectives is None:
        row.update(state="unknown", reason="missing_objectives")
    else:
        missed = [target for target, measured in zip(OBJECTIVES, MEASUREMENTS)
                  if drill[measured] > objectives[target]]
        row.update(state="missed" if missed else "met", reason="objectives_missed" if missed else "objectives_met",
                   missed_objectives=missed)
    return row, drill


def _render_time(timestamp):
    return f'<time datetime="{timestamp}">{timestamp.replace("T", " ")[:-1]} UTC</time>'


def _render_check(check, row, messages):
    state = row["state"]
    parts = [f'<section><h2>{messages[check]}</h2><p><strong>{messages[state]}</strong>']
    if state == "stale":
        parts.append(" · " + messages["last_result"].format(result=messages[row["last_result"]]))
    parts.append("</p>")
    if "observed_at" in row:
        timestamp = row["observed_at"]
        parts.append("<p>" + messages["observed_at"].format(time=_render_time(timestamp)) + "</p>")
    parts.append("<p>" + messages["max_age_hours"].format(hours=row["max_age_hours"]) + "</p>")
    if "protected" in row:
        parts.append("<p>" + messages["coverage_counts"].format(**row) + "</p>")
    if check == "recovery_test":
        url = row.get("restore_evidence_url")
        evidence = (f'<a href="{escape(url)}" rel="noreferrer">{messages["restore_evidence"]}</a>'
                    if url else messages["no_restore_evidence"])
        parts.append(f"<p>{evidence}</p>")
    parts.append("</section>")
    return "\n".join(parts)


def _render_scenario(row, lang):
    messages = MESSAGES[lang]
    label = escape(row["label"][lang])
    objectives = row["objectives"]
    parts = [f'<h3>{label}</h3>', f'<p><strong>{messages[row["reason"]]}</strong></p>']
    if objectives:
        target = messages["approved_objectives"].format(**objectives)
        approval = escape(objectives["approval_ref"])
        parts.append(f'<p>{target} · {messages["approval_ref"].format(reference=approval)}</p>')
    elif row["reason"] != "missing_objectives":
        parts.append(f'<p>{messages["missing_objectives"]}</p>')
    if "measurements" in row:
        parts.append("<p>" + messages["measured_recovery"].format(**row["measurements"]) + "</p>")
        parts.append("<p>" + messages["observed_at"].format(time=_render_time(row["observed_at"])) + "</p>")
    parts.append("<p>" + messages["max_age_hours"].format(hours=row["max_age_hours"]) + "</p>")
    if "evidence_url" in row:
        link = escape(row["evidence_url"])
        text = messages["drill_evidence_link"].format(scenario=label)
        parts.append(f'<p><a href="{link}">{text}</a></p>')
    return "\n".join(parts)


def create_app(config_path, *, clock=partial(datetime.now, timezone.utc)):
    """Use the gateway's REMOTE_USER; open the status file only for a granted reader."""
    try:
        config = Path(config_path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError("Cannot resolve solution configuration") from error
    name, source, readers, ages, scenario_settings = load_solution(
        config, "status", "max_age_hours", optional=("scenarios",))
    if (not isinstance(ages, dict) or ages.keys() != set(CHECKS)
            or any(type(age) is not int or age <= 0 for age in ages.values())):
        raise ValueError("Expected a positive whole-hour freshness limit for each check")
    limits = {check: ages[check] for check in CHECKS}
    scope, drill_source, definitions = _scenario_config(config, scenario_settings)
    name = escape(name)
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))

    def application(env, start):
        route = env["PATH_INFO"]
        evidence = EVIDENCE_ROUTE.fullmatch(route)
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        lang = "nl" if language == ["nl"] else "en"
        messages = MESSAGES[lang]
        if route not in ("/", "/api/status") and not evidence:
            return reply(start, "404 Not Found", messages["not_found"])
        if not env.get("REMOTE_USER") or env["REMOTE_USER"] not in readers:
            return reply(start, "403 Forbidden", messages["forbidden"])
        if env["REQUEST_METHOD"] != "GET":
            return reply(start, "405 Method Not Allowed", messages["read_only"], headers=[("Allow", "GET")])
        if query or language not in (["en"], ["nl"]):
            return reply(start, "400 Bad Request", messages["invalid_selection"])

        prefix = quote(env.get("SCRIPT_NAME", ""))
        language_suffix = "?lang=nl" if lang == "nl" else ""
        other = "en" if lang == "nl" else "nl"

        def render(http_status, title, content, other_path):
            other_url = prefix + other_path + ("?lang=nl" if other == "nl" else "")
            html = template.substitute(lang=lang, name=name, title=title, disclaimer=messages["disclaimer"],
                                       checks=content, other=other, other_href=escape(other_url),
                                       other_label=MESSAGES[other]["language_name"])
            return reply(start, http_status, html, "text/html")

        if evidence and (evidence[1] != scope or evidence[2] not in definitions):
            return reply(start, "404 Not Found", messages["not_found"])
        now = clock()
        drills = _read_drills(drill_source, config, scope) if definitions else None
        if evidence:
            if drills is None:
                return reply(start, "503 Service Unavailable", messages["source_unavailable"])
            key, drill_id = evidence[2], evidence[3]
            row, drill = _scenario_status(definitions[key], drills, key, now, limits["recovery_test"])
            if not drill or drill["id"] != drill_id:
                return reply(start, "404 Not Found", messages["not_found"])
            label = escape(row["label"][lang])
            back = escape(prefix + "/" + language_suffix)
            report = escape(drill["report"][lang])
            time = messages["observed_at"].format(time=_render_time(row["observed_at"]))
            measured = messages["measured_recovery"].format(**row["measurements"])
            content = (f'<p><a href="{back}">{messages["back_to_status"]}</a></p>'
                       f'<section><h2>{label} · {drill_id}</h2><p>{time}</p><p>{measured}</p>'
                       f'<p><strong>{messages[row["reason"]]}</strong></p><p>{report}</p></section>')
            return render("200 OK", messages["drill_evidence"], content, route)

        try:
            snapshot = _read_snapshot(source, config)
        except (OSError, ValueError, RuntimeError):
            snapshot = None
        status = _status(snapshot, limits, now)
        scenarios = {}
        for key, definition in definitions.items():
            row, drill = _scenario_status(definition, drills, key, now, limits["recovery_test"])
            if drill:
                row["evidence_url"] = f'{prefix}/evidence/{scope}/{key}/{drill["id"]}{language_suffix}'
            scenarios[key] = row
        if definitions:
            status["scenarios"] = scenarios
        http_status = "503 Service Unavailable" if snapshot is None else "200 OK"
        if route == "/api/status":
            return reply(start, http_status, json.dumps(status), "application/json")

        content = [_render_check(check, status[check], messages) for check in CHECKS]
        if scenarios:
            content.append(f'<section><h2>{messages["recovery_scenarios"]}</h2>')
            content.extend(f"<article>{_render_scenario(row, lang)}</article>" for row in scenarios.values())
            content.append("</section>")
        return render(http_status, messages["title"], "\n".join(content), "/")

    return application


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "RECOVERY_LANG"))
