"""Read-only WSGI analytics for one solution's completed reporting periods."""

import json
import sys
from datetime import datetime, timedelta, timezone
from functools import partial
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import parse_qs

from audience_analytics import LocalAggregateAdapter
from auditlog import MESSAGES as COMMON_MESSAGES, load_solution, page_link, reply, serve_local
from reporting import operation_counts, report_date


MESSAGES = {
    lang: {**common, **json.loads(
        (Path(__file__).with_name("locales") / f"analytics.{lang}.json").read_text(encoding="utf-8"))}
    for lang, common in COMMON_MESSAGES.items()
}


def _results(counts, start, minimum, m):
    rows = []
    period_total = period_failed = 0
    withheld = False
    for index, (total, failed) in enumerate(counts):
        day = start + timedelta(days=index)
        if any(0 < n < minimum for n in (failed, total - failed)):
            # Hide the complement and the total too: either could reveal the small cell.
            cells = f'<td colspan="2">{m["withheld"]}</td>'
            withheld = True
        else:
            cells = f'<td>{total}</td><td>{failed}</td>'
            period_total += total
            period_failed += failed
        rows.append(f'<tr><th scope="row">{day}</th>{cells}</tr>')
    summary = m["period_withheld"] if withheld else m["totals"].format(total=period_total, failed=period_failed)
    return (f'<p><strong>{summary}</strong></p><details><summary>{m["trend"]}</summary>'
            f'<table><caption>{m["caption"]}</caption><thead><tr><th scope="col">{m["day"]}</th>'
            f'<th scope="col">{m["operations"]}</th><th scope="col">{m["failures"]}</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></details>')


def create_app(config_path, *, clock=partial(datetime.now, timezone.utc)):
    config = Path(config_path).resolve(strict=True)
    name, source, readers, anchor, days, minimum, aggregate_policy = load_solution(
        config, "operations", "anchor", "period_days", "minimum_group_size",
        optional=("synthetic_aggregates",))
    anchor = report_date(anchor)
    if type(days) is not int or days < 1 or type(minimum) is not int or minimum < 1:
        raise ValueError("Expected a positive period length and an explicit positive group threshold")
    aggregates = LocalAggregateAdapter(config, name, aggregate_policy) if aggregate_policy is not None else None
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))
    source_label = escape(source.relative_to(config.parent).as_posix())

    def application(env, start_response):
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        lang = "nl" if language == ["nl"] else "en"
        m = MESSAGES[lang]
        if env["PATH_INFO"] != "/":
            return reply(start_response, "404 Not Found", m["not_found"])
        if env.get("REMOTE_USER") not in readers:
            return reply(start_response, "403 Forbidden", m["forbidden"])
        if env["REQUEST_METHOD"] != "GET":
            return reply(start_response, "405 Method Not Allowed", m["read_only"], headers=[("Allow", "GET")])
        today = clock().date()
        dates = query.pop("as_of", [today.isoformat()])
        if query or language not in (["en"], ["nl"]) or len(dates) != 1:
            return reply(start_response, "400 Bad Request", m["invalid_selection"])
        try:
            as_of = report_date(dates[0])
        except ValueError:
            return reply(start_response, "400 Bad Request", m["invalid_selection"])
        if as_of > today:
            return reply(start_response, "400 Bad Request", m["invalid_selection"])

        elapsed = (as_of - anchor).days
        status = "200 OK"
        heading = m["period"]
        aggregate_results = f'<p>{m["aggregate_unconfigured" if aggregates is None else "no_period"]}</p>'
        if elapsed < days:
            results = f'<p>{m["no_period"]}</p>'
        else:
            end = as_of - timedelta(days=elapsed % days)
            start = end - timedelta(days=days)
            heading = m["range"].format(start=start, end=end)
            state, counts = operation_counts(config, source, start, end, daily=True)
            if counts is None:
                results = f'<p>{m[state]}</p>'
                if state in ("missing", "failed"):
                    status = "503 Service Unavailable"
            else:
                results = _results(counts, start, minimum, m)
            if aggregates is not None:
                metrics = aggregates.read(start, end, today)
                aggregate_results = "<dl>" + "".join(
                    f'<dt>{m[metric]}</dt><dd>{count if state == "available" else m["aggregate_" + state]}</dd>'
                    for metric, (state, count) in metrics.items()
                ) + "</dl>"
        policy_note = ""
        if aggregates is not None:
            policy_note = "<p>" + m["aggregate_rule"].format(
                minimum=aggregates.minimum, days=aggregates.retention) + "</p>"
        other = "en" if lang == "nl" else "nl"
        page = template.substitute(m, lang=lang, name=escape(name), as_of=as_of, today=today,
                                   heading=heading, results=results, source_label=source_label,
                                   aggregate_results=aggregate_results, aggregate_policy_note=policy_note,
                                   rule=m["rule"].format(minimum=minimum), other=other,
                                   other_href=page_link(other, as_of=as_of), other_label=MESSAGES[other]["language_name"])
        return reply(start_response, status, page, "text/html")

    return application


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "ANALYTICS_LANG"))
