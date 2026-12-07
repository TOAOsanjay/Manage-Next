"""Read-only WSGI backup coverage and recovery-test status block."""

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
        (Path(__file__).with_name("locales") / f"recovery.{lang}.json").read_text(encoding="utf-8"))}
    for lang, common in COMMON_MESSAGES.items()
}
CHECKS = ("backup_coverage", "recovery_test")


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


def _observation(check, record, now, max_age):
    if not isinstance(record, dict):
        raise ValueError("Invalid observation")
    timestamp = record.get("observed_at")
    if not isinstance(timestamp, str):
        raise ValueError("Expected an observation time")
    observed = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if observed.isoformat(timespec="seconds") != timestamp[:-1] + "+00:00" or observed > now:
        raise ValueError("Invalid observation time")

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
    return {"state": result if fresh else "stale", "last_result": result, "observed_at": timestamp, **details}


def _read_snapshot(source, config):
    resolved = source.resolve(strict=True)
    if (resolved == config or not resolved.is_relative_to(config.parent) or not resolved.is_file()):
        raise ValueError("Expected a regular status file inside the solution directory")
    with resolved.open(encoding="utf-8") as file:
        snapshot = json.load(file, object_pairs_hook=unique_keys)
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


def _render_check(check, row, messages):
    state = row["state"]
    parts = [f'<section><h2>{messages[check]}</h2><p><strong>{messages[state]}</strong>']
    if state == "stale":
        parts.append(" · " + messages["last_result"].format(result=messages[row["last_result"]]))
    parts.append("</p>")
    if "observed_at" in row:
        timestamp = row["observed_at"]
        observed = f'<time datetime="{timestamp}">{timestamp.replace("T", " ")[:-1]} UTC</time>'
        parts.append("<p>" + messages["observed_at"].format(time=observed) + "</p>")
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


def create_app(config_path, *, clock=partial(datetime.now, timezone.utc)):
    """Use the gateway's REMOTE_USER; open the status file only for a granted reader."""
    try:
        config = Path(config_path).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError("Cannot resolve solution configuration") from error
    name, source, readers, ages = load_solution(config, "status", "max_age_hours")
    if (not isinstance(ages, dict) or ages.keys() != set(CHECKS)
            or any(type(age) is not int or age <= 0 for age in ages.values())):
        raise ValueError("Expected a positive whole-hour freshness limit for each check")
    limits = {check: ages[check] for check in CHECKS}
    name = escape(name)
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))

    def application(env, start):
        route = env["PATH_INFO"]
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        lang = "nl" if language == ["nl"] else "en"
        messages = MESSAGES[lang]
        if route not in ("/", "/api/status"):
            return reply(start, "404 Not Found", messages["not_found"])
        if not env.get("REMOTE_USER") or env["REMOTE_USER"] not in readers:
            return reply(start, "403 Forbidden", messages["forbidden"])
        if env["REQUEST_METHOD"] != "GET":
            return reply(start, "405 Method Not Allowed", messages["read_only"], headers=[("Allow", "GET")])
        if query or language not in (["en"], ["nl"]):
            return reply(start, "400 Bad Request", messages["invalid_selection"])

        try:
            snapshot = _read_snapshot(source, config)
        except (OSError, ValueError, RuntimeError):
            snapshot = None
        status = _status(snapshot, limits, clock())
        http_status = "503 Service Unavailable" if snapshot is None else "200 OK"
        if route == "/api/status":
            return reply(start, http_status, json.dumps(status), "application/json")

        other = "en" if lang == "nl" else "nl"
        html = template.substitute(lang=lang, name=name, title=messages["title"], disclaimer=messages["disclaimer"],
                                   checks="\n".join(_render_check(check, row, messages) for check, row in status.items()),
                                   other=other, other_href=page_link(other, False),
                                   other_label=MESSAGES[other]["language_name"])
        return reply(start, http_status, html, "text/html")

    return application


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "RECOVERY_LANG"))
