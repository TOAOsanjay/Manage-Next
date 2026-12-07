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
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlencode
from wsgiref.simple_server import make_server


MESSAGES = {
    lang: json.loads((Path(__file__).with_name("locales") / f"{lang}.json").read_text(encoding="utf-8"))
    for lang in ("en", "nl")
}
FIELDS = ("time", "actor", "action", "outcome")
CONTRACT_VERSION = 1


def read_events(path, failed_only):
    with path.open(encoding="utf-8") as source:
        data = json.load(source)
    if not isinstance(data, list):
        raise ValueError("Expected an array of events")
    rows = []
    for event in data:
        if not isinstance(event, dict) or not all(isinstance(event.get(k), str) and event[k] for k in FIELDS):
            raise ValueError("Invalid event")
        if event["outcome"] not in ("failed", "success"):
            raise ValueError("Unknown outcome")
        timestamp = datetime.strptime(event["time"], "%Y-%m-%dT%H:%M:%SZ")
        if timestamp.isoformat(timespec="seconds") + "Z" != event["time"]:
            raise ValueError("Expected canonical UTC timestamp")
        if not failed_only or event["outcome"] == "failed":
            rows.append({k: event[k] for k in FIELDS})
    return sorted(rows, key=lambda row: row["time"], reverse=True)


def reply(start, status, body, mime="text/plain", headers=()):
    content = body.encode("utf-8")
    start(status, [("Content-Type", mime + "; charset=utf-8"), ("Content-Length", str(len(content))),
                   ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                   ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"), *headers])
    return [content]


def page_link(language, failed_only):
    params = {}
    if language == "nl":
        params["lang"] = language
    if failed_only:
        params["outcome"] = "failed"
    return "/?" + escape(urlencode(params)) if params else "/"


def unique_keys(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return fields


def load_solution(config_path, source_field, *options):
    path = Path(config_path)
    with path.open(encoding="utf-8") as config:
        solution = json.load(config, object_pairs_hook=unique_keys)
    if not isinstance(solution, dict) or solution.keys() != {"version", "name", source_field, "readers", *options}:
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
    return (name, source, frozenset(readers), *(solution[option] for option in options))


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
        failed_only = query == {"outcome": ["failed"]}
        if language not in (["en"], ["nl"]) or (query and not failed_only):
            return reply(start, "400 Bad Request", messages["invalid_selection"])
        try:
            rows = read_events(source, failed_only)
        except (OSError, ValueError):
            return reply(start, "503 Service Unavailable", messages["unavailable"])
        if route == "/api/events":
            return reply(start, "200 OK", json.dumps(rows, ensure_ascii=False), "application/json")

        if rows:
            cells = []
            for row in rows:
                values = (row["time"].replace("T", " ")[:-1], row["actor"], row["action"], messages[row["outcome"]])
                cells.append("<tr>" + "".join(f"<td>{escape(v)}</td>" for v in values) + "</tr>")
            headers = "".join(f'<th scope="col">{messages[key]}</th>' for key in FIELDS)
            result = ('<div class="scroll" tabindex="0" role="region" aria-labelledby="selection"><table>'
                      f'<thead><tr>{headers}</tr></thead><tbody>{"".join(cells)}</tbody></table></div>')
        else:
            result = "<p>" + messages["no_failures" if failed_only else "no_events"] + "</p>"
        other = "en" if lang == "nl" else "nl"
        html = template.substitute(name=name, lang=lang, title=messages["audit_log"], other=other,
                                   other_label=MESSAGES[other]["language_name"], other_href=page_link(other, failed_only),
                                   selection=messages["failed_attempts" if failed_only else "all_events"],
                                   href=page_link(lang, not failed_only),
                                   label=messages["show_all" if failed_only else "show_failed"], result=result)
        return reply(start, "200 OK", html, "text/html")

    return application


def local_login(app, user, password, *, catalog=MESSAGES):
    if not user or ':' in user or not password:
        raise ValueError("Choose a username without a colon and a non-empty password.")
    expected = f"{user}:{password}".encode()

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
        return app(env, start)

    return authenticated


def serve_local(app_factory, catalog, language_variable):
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
            authenticated = local_login(app, args.user, password, catalog=catalog)
        except ValueError:
            print(messages["cli_credentials"], file=sys.stderr)
            return 2
        try:
            server = make_server("127.0.0.1", args.port, authenticated)
        except OSError:
            print(messages["cli_bind"], file=sys.stderr)
            return 1
        with server:
            url = f"http://127.0.0.1:{server.server_port}" + page_link(lang, False)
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
