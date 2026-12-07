"""Read-only WSGI audit viewer and loopback-only workstation launcher."""

import argparse
import base64
import hmac
import json
import os
import sys
import warnings
from datetime import datetime
from getpass import GetPassWarning, getpass
from hashlib import sha256
from html import escape
from pathlib import Path
from re import fullmatch
from string import Template
from urllib.parse import parse_qs, urlencode
from wsgiref.simple_server import make_server


MESSAGES = {
    lang: json.loads((Path(__file__).with_name("locales") / f"{lang}.json").read_text(encoding="utf-8"))
    for lang in ("en", "nl")
}
FIELDS = ("time", "actor", "action", "outcome")
CONTRACT_VERSION = 1
OUTCOMES = ("failed", "success")
PAGE_SIZE = 20


def _read_snapshot(path):
    raw = path.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    sample_every = None
    if isinstance(data, dict) and data.keys() == {"events", "sample_every"}:
        sample_every = data["sample_every"]
        if type(sample_every) is not int or not 2 <= sample_every <= 1_000_000:
            raise ValueError("Invalid sample interval")
        data = data["events"]
    if not isinstance(data, list):
        raise ValueError("Expected an array of events")
    rows = []
    for event in data:
        if not isinstance(event, dict) or not all(isinstance(event.get(k), str) and event[k] for k in FIELDS):
            raise ValueError("Invalid event")
        if event["outcome"] not in OUTCOMES:
            raise ValueError("Unknown outcome")
        timestamp = datetime.strptime(event["time"], "%Y-%m-%dT%H:%M:%SZ")
        if timestamp.isoformat(timespec="seconds") + "Z" != event["time"]:
            raise ValueError("Expected canonical UTC timestamp")
        event["actor"].encode("utf-8")
        event["action"].encode("utf-8")
        rows.append({k: event[k] for k in FIELDS})
    return rows, sample_every, raw


def reply(start, status, body, mime="text/plain", headers=()):
    content = body.encode("utf-8")
    start(status, [("Content-Type", mime + "; charset=utf-8"), ("Content-Length", str(len(content))),
                   ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"), *headers])
    return [content]


def page_link(language, **selection):
    params = {} if language == "en" else {"lang": language}
    params.update({key: value for key, value in selection.items() if value is not None})
    return "/?" + escape(urlencode(params)) if params else "/"


def _action_key(revision, action):
    return sha256(f"{revision}:{action}".encode("utf-8")).hexdigest()


def _render_inspection(template, name, lang, rows, sample_every, revision, outcome, group, action, page):
    messages = MESSAGES[lang]
    pages = max(1, (len(rows) + PAGE_SIZE - 1) // PAGE_SIZE)
    if page > pages:
        return None

    def link(label, **selection):
        return f'<a href="{page_link(lang, **selection)}">{label}</a>'

    start = (page - 1) * PAGE_SIZE
    visible = rows[start:start + PAGE_SIZE]
    selection = messages[{None: "all_events", "failed": "failed_attempts", "success": "successful_attempts"}[outcome]]
    if group:
        selection = messages["group_selection"].format(action=escape(action), selection=selection)

    filters = []
    for value, key in ((None, "show_all"), ("failed", "show_failed"), ("success", "show_success")):
        if value != outcome:
            filters.append(link(messages[key], outcome=value, group=group, snapshot=revision if group else None))
    if group:
        filters.insert(0, link(messages["back_to_events"], outcome=outcome, snapshot=revision))

    failures = sum(row["outcome"] == "failed" for row in rows)
    exact = messages["exact_summary"].format(total=len(rows), failed=failures, success=len(rows) - failures)
    summary = f"<p>{exact}</p>"
    if sample_every is not None:
        estimate = messages["estimated_summary"].format(total=len(rows) * sample_every, interval=sample_every)
        summary += f"<p>{estimate}</p>"

    if visible:
        cells = []
        for row in visible:
            action_text = escape(row["action"])
            if not group:
                action_text = link(action_text, outcome=outcome,
                                   group=_action_key(revision, row["action"]), snapshot=revision)
            cells.append(f'<tr><td>{row["time"].replace("T", " ")[:-1]}</td><td>{escape(row["actor"])}</td>'
                         f'<td>{action_text}</td><td>{messages[row["outcome"]]}</td></tr>')
        headers = "".join(f'<th scope="col">{messages[key]}</th>' for key in FIELDS)
        result = ('<div class="scroll" tabindex="0" role="region" aria-labelledby="selection"><table>'
                  f'<thead><tr>{headers}</tr></thead><tbody>{"".join(cells)}</tbody></table></div>')
    else:
        empty_key = "no_failures" if outcome == "failed" and not group else "no_matches" if outcome or group else "no_events"
        result = f"<p>{messages[empty_key]}</p>"

    pagination = ""
    if pages > 1:
        controls = []
        if page > 1:
            controls.append(link(messages["previous_page"], outcome=outcome, group=group, page=page - 1, snapshot=revision))
        controls.append(messages["page_position"].format(page=page, pages=pages))
        if page < pages:
            controls.append(link(messages["next_page"], outcome=outcome, group=group, page=page + 1, snapshot=revision))
        pagination = f'<nav aria-label="{messages["pagination"]}">{" ".join(controls)}</nav>'

    other = "en" if lang == "nl" else "nl"
    return template.substitute(name=name, lang=lang, title=messages["audit_log"], selection=selection,
                               filters_label=messages["filters"], filters=" ".join(filters),
                               summary_label=messages["summary"], summary=summary, result=result, pagination=pagination,
                               other=other, other_label=MESSAGES[other]["language_name"],
                               other_href=page_link(other, outcome=outcome, group=group, page=page if page > 1 else None,
                                                    snapshot=revision if group or pages > 1 else None))


def unique_keys(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


def load_solution(config_path, source_field, *options, optional=()):
    path = Path(config_path)
    with path.open(encoding="utf-8") as config:
        solution = json.load(config, object_pairs_hook=unique_keys)
    required = {"version", "name", source_field, "readers", *options}
    if not isinstance(solution, dict) or not required <= solution.keys() <= required.union(optional):
        raise ValueError("Invalid solution configuration fields")
    version = solution["version"]
    if type(version) is not int or version != CONTRACT_VERSION:
        raise ValueError(f"Unsupported solution contract version; expected {CONTRACT_VERSION}")
    name = solution["name"]
    snapshot = solution[source_field]
    readers = solution["readers"]
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Expected a non-blank solution name")
    name.encode("utf-8")  # JSON escapes can otherwise introduce lone surrogates.
    if not isinstance(readers, list) or not all(isinstance(r, str) and r.strip() for r in readers):
        raise ValueError("Expected an array of non-blank reader identities")
    if not isinstance(snapshot, str) or not snapshot.strip():
        raise ValueError("Expected a relative snapshot path")
    relative = Path(snapshot)
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("Snapshot path must stay in the solution directory")
    try:
        path = path.resolve(strict=True)
        root = path.parent
        snapshot = root / relative
        try:
            source = snapshot.resolve(strict=True)
        except FileNotFoundError:
            # A missing snapshot is reported on authorized reads, not at startup.
            source = snapshot.resolve()
    except (OSError, RuntimeError) as error:
        raise ValueError("Cannot resolve solution storage path") from error
    if source in (root, path) or not source.is_relative_to(root):
        raise ValueError("Snapshot must be separate from the configuration and inside its directory")
    return (name, source, frozenset(readers), *(solution[option] for option in options),
            *(solution.get(option) for option in optional))


def create_app(config_path):
    """Validate a solution before returning a WSGI app that trusts the gateway's REMOTE_USER."""
    name, source, readers = load_solution(config_path, "events")
    name = escape(name)
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))

    def application(env, start):
        route = env["PATH_INFO"]
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        lang = "nl" if language == ["nl"] else "en"
        messages = MESSAGES[lang]

        if route not in ("/", "/api/events"):
            return reply(start, "404 Not Found", messages["not_found"])
        if not env.get("REMOTE_USER") or env["REMOTE_USER"] not in readers:
            return reply(start, "403 Forbidden", messages["forbidden"])
        if env["REQUEST_METHOD"] != "GET":
            return reply(start, "405 Method Not Allowed", messages["read_only"], headers=[("Allow", "GET")])
        if language not in (["en"], ["nl"]) or any(len(values) != 1 for values in query.values()):
            return reply(start, "400 Bad Request", messages["invalid_selection"])
        selection = {key: values[0] for key, values in query.items()}
        outcome = selection.pop("outcome", None)
        allowed_outcomes = ("failed",) if route == "/api/events" else OUTCOMES
        if outcome is not None and outcome not in allowed_outcomes:
            return reply(start, "400 Bad Request", messages["invalid_selection"])
        group = snapshot = None
        page = "1"
        if route == "/":
            group = selection.pop("group", None)
            snapshot = selection.pop("snapshot", None)
            page = selection.pop("page", "1")
        if (selection or not fullmatch(r"[1-9][0-9]{0,8}", page)
                or any(not fullmatch(r"[0-9a-f]{64}", key) for key in (group, snapshot) if key is not None)):
            return reply(start, "400 Bad Request", messages["invalid_selection"])
        try:
            rows, sample_every, raw = _read_snapshot(source)
        except (OSError, ValueError):
            return reply(start, "503 Service Unavailable", messages["unavailable"])

        action = None
        if route == "/":
            revision = sha256(raw).hexdigest()
            if snapshot is not None and snapshot != revision:
                return reply(start, "409 Conflict", messages["snapshot_changed"])
            if group:
                actions = {row["action"] for row in rows}
                action = next((value for value in actions if _action_key(revision, value) == group), None)
                if action is None:
                    return reply(start, "404 Not Found", messages["group_not_found"])

        if outcome or action:
            rows = [row for row in rows if (not outcome or row["outcome"] == outcome)
                    and (not action or row["action"] == action)]
        # Stable sort preserves snapshot order for equal timestamps, including across page boundaries.
        rows.sort(key=lambda row: row["time"], reverse=True)
        if route == "/api/events":
            return reply(start, "200 OK", json.dumps(rows, ensure_ascii=False), "application/json")
        html = _render_inspection(template, name, lang, rows, sample_every, revision, outcome, group, action, int(page))
        if html is None:
            return reply(start, "404 Not Found", messages["page_not_found"])
        return reply(start, "200 OK", html, "text/html")

    return application


def local_login(app, user, password, *, catalog=MESSAGES):
    if not user or ':' in user or not password:
        raise ValueError("Choose a username without a colon and a non-empty password.")
    expected = f"{user}:{password}".encode()

    def reauthenticate(candidate):
        return hmac.compare_digest(expected, f"{user}:{candidate}".encode())

    def authenticated(env, start):
        scheme, _, value = env.get("HTTP_AUTHORIZATION", "").partition(" ")
        try:
            supplied = base64.b64decode(value, validate=True) if scheme.lower() == "basic" else b""
        except ValueError:
            supplied = b""
        if not hmac.compare_digest(expected, supplied):
            messages = catalog["nl" if parse_qs(env["QUERY_STRING"]).get("lang") == ["nl"] else "en"]
            return reply(start, "401 Unauthorized", messages["sign_in"],
                         headers=[("WWW-Authenticate", f'Basic realm="{messages["realm"]}", charset="UTF-8"')])
        env["REMOTE_USER"] = user
        env["manage_next.reauthenticate"] = reauthenticate
        return app(env, start)

    return authenticated


def serve_local(app_factory, catalog, language_variable, *, gateway=local_login):
    lang = os.environ.get(language_variable, "en")
    if lang not in catalog:
        print(catalog["en"]["cli_language"], catalog["nl"]["cli_language"], sep="\n", file=sys.stderr)
        return 2
    messages = catalog[lang]

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["cli_help"]

        def error(self, message):
            self.exit(2, messages["cli_arguments"] + "\n")

    parser = Parser(allow_abbrev=False)
    parser.add_argument("config", type=Path)
    parser.add_argument("--user", required=True)
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port")
    try:
        app = app_factory(args.config)
    except (OSError, ValueError):
        print(messages["cli_config"].format(version=CONTRACT_VERSION), file=sys.stderr)
        return 2
    try:
        # Never let getpass fall back to echoing a password on an unprotected input.
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            password = getpass(messages["cli_password"])
        try:
            authenticated = gateway(app, args.user, password, catalog=catalog)
        except ValueError:
            print(messages["cli_credentials"], file=sys.stderr)
            return 2
        try:
            server = make_server("127.0.0.1", args.port, authenticated)
        except OSError:
            print(messages["cli_bind"], file=sys.stderr)
            return 1
        with server:
            url = f"http://127.0.0.1:{server.server_port}" + page_link(lang)
            print(messages["cli_ready"].format(url=url), flush=True)
            server.serve_forever()
    except (GetPassWarning, EOFError):
        print(messages["cli_terminal"], file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(messages["cli_stopped"])
    return 0


if __name__ == "__main__":
    sys.exit(serve_local(create_app, MESSAGES, "AUDITLOG_LANG"))
