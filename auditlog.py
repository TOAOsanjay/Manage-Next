"""Read-only WSGI audit viewer and loopback-only workstation launcher."""

import argparse
import base64
import hmac
import json
from datetime import datetime
from getpass import getpass
from html import escape
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, urlencode
from wsgiref.simple_server import make_server


OUTCOMES = {"failed": "Failed", "success": "Succeeded"}
NL = {
    "Audit log": "Auditlog", "Failed": "Mislukt", "Succeeded": "Geslaagd",
    "Failed attempts": "Mislukte pogingen", "All events": "Alle gebeurtenissen",
    "Show all events": "Toon alle gebeurtenissen", "Show failed attempts": "Toon mislukte pogingen",
    "Time (UTC)": "Tijd (UTC)", "Actor": "Wie", "Action": "Handeling", "Outcome": "Uitkomst",
    "No failed attempts found.": "Geen mislukte pogingen gevonden.",
    "There are no events yet.": "Er zijn nog geen gebeurtenissen.",
    "Page not found.": "Pagina niet gevonden.",
    "You do not have access to this audit log.": "Geen leesrecht voor dit auditlog.",
    "This audit log is read-only.": "Dit auditlog is alleen-lezen.",
    "Invalid selection.": "Ongeldige selectie.",
    "Cannot read the audit log. Check the event file.": "Het auditlog is niet leesbaar. Controleer het gebeurtenissenbestand.",
    "Sign in to read the audit log.": "Meld je aan om het auditlog te lezen.",
}
FIELDS = ("time", "actor", "action", "outcome")


def read_events(path, failed_only):
    with path.open(encoding="utf-8") as source:
        data = json.load(source)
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


def create_app(config_path):
    """The hosting gateway authenticates the user and supplies WSGI REMOTE_USER."""
    path = Path(config_path)
    with path.open(encoding="utf-8") as config:
        solution = json.load(config)
    name = escape(solution["name"])
    source = path.parent / solution["events"]
    readers = solution["readers"]
    if not isinstance(readers, list) or not all(isinstance(r, str) and r for r in readers):
        raise ValueError("Expected an array of reader identities")
    readers = frozenset(readers)
    template = Template(Path(__file__).with_suffix(".html").read_text(encoding="utf-8"))

    def application(env, start):
        route = env["PATH_INFO"]
        query = parse_qs(env["QUERY_STRING"], keep_blank_values=True)
        language = query.pop("lang", ["en"])
        dutch = language == ["nl"]

        def text(english):
            return NL[english] if dutch else english

        if route not in ("/", "/api/events"):
            return reply(start, "404 Not Found", text("Page not found."))
        if not env.get("REMOTE_USER") or env["REMOTE_USER"] not in readers:
            return reply(start, "403 Forbidden", text("You do not have access to this audit log."))
        if env["REQUEST_METHOD"] != "GET":
            return reply(start, "405 Method Not Allowed", text("This audit log is read-only."), headers=[("Allow", "GET")])
        failed_only = query == {"outcome": ["failed"]}
        if language not in (["en"], ["nl"]) or (query and not failed_only):
            return reply(start, "400 Bad Request", text("Invalid selection."))
        try:
            rows = read_events(source, failed_only)
        except (OSError, ValueError):
            return reply(start, "503 Service Unavailable", text("Cannot read the audit log. Check the event file."))
        if route == "/api/events":
            return reply(start, "200 OK", json.dumps(rows, ensure_ascii=False), "application/json")

        if rows:
            cells = []
            for row in rows:
                values = (row["time"].replace("T", " ")[:-1], row["actor"], row["action"], text(OUTCOMES[row["outcome"]]))
                cells.append("<tr>" + "".join(f"<td>{escape(v)}</td>" for v in values) + "</tr>")
            headers = "".join(f'<th scope="col">{text(label)}</th>' for label in ("Time (UTC)", "Actor", "Action", "Outcome"))
            result = ('<div class="scroll" tabindex="0" role="region" aria-labelledby="selection"><table>'
                      f'<thead><tr>{headers}</tr></thead><tbody>{"".join(cells)}</tbody></table></div>')
        else:
            result = "<p>" + text("No failed attempts found." if failed_only else "There are no events yet.") + "</p>"
        other = "en" if dutch else "nl"
        html = template.substitute(name=name, lang=language[0], title=text("Audit log"), other=other,
                                   other_label="English" if dutch else "Nederlands", other_href=page_link(other, failed_only),
                                   selection=text("Failed attempts" if failed_only else "All events"),
                                   href=page_link(language[0], not failed_only),
                                   label=text("Show all events" if failed_only else "Show failed attempts"), result=result)
        return reply(start, "200 OK", html, "text/html")

    return application


def local_login(app, user, password):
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
            prompt = "Sign in to read the audit log."
            if parse_qs(env["QUERY_STRING"]).get("lang") == ["nl"]:
                prompt = NL[prompt]
            return reply(start, "401 Unauthorized", prompt,
                         headers=[("WWW-Authenticate", 'Basic realm="Local audit log", charset="UTF-8"')])
        env["REMOTE_USER"] = user
        return app(env, start)

    return authenticated


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Open a local audit log on this workstation.")
    parser.add_argument("config", type=Path)
    parser.add_argument("--user", required=True, help="Local sign-in identity")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()
    app = local_login(create_app(args.config), args.user, getpass("Choose a temporary local password: "))
    with make_server("127.0.0.1", args.port, app) as httpd:
        print(f"Audit log: http://127.0.0.1:{httpd.server_port}/", flush=True)
        httpd.serve_forever()
