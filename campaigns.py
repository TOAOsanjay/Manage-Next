"""Review campaigns and exercise consent-aware delivery with synthetic identities."""

import argparse
import getpass
import json
import os
import pwd
import sys
import warnings
from collections import Counter
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
from secrets import token_hex

from auditlog import FIELDS, load_solution
from feedback_store import digest, erasure_allowed, key, load
from local_auth import confirm_and_authenticate, valid_verifier
from publication_copy import LANGUAGES, bilingual_copy
from publication_provider import ProviderFailure, Publication, deliver
from reporting import _instant, solution_path
from snapshot import locked_directory, write_snapshot


MODE = "synthetic-test-only"
REVIEW = {"submit": "author", "approve": "review", "dispatch": "deliver"}
READ = {"preview": "preview", "results": "results", "audit": "audit", "rights": "rights"}
SELF = ("subscription", "subscribe", "confirm", "opt-out", "referral-code")
GRANTS = set(REVIEW.values()) | set(READ.values())
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)


class Refused(Exception):
    """Localized refusal, without exposing private state from another scope."""


def require(condition, reason):
    if not condition:
        raise Refused(reason)


def fields(value, *names):
    return isinstance(value, dict) and value.keys() == set(names)


def identity(value):
    return isinstance(value, str) and value.isprintable() and value == value.strip()


def local_file(config, value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected a solution-local path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected a solution-local path")
    return solution_path(config.parent / path, config)


def load_config(config):
    options = ("mode", "scope", "operators", "recipients", "campaigns", "confirmation_seconds",
               "erasure_policy", "measurements")
    name, journal, readers, *values = load_solution(config, "journal", *options)
    settings = dict(zip(options, values))
    operators, recipients, campaigns = (settings[k] for k in ("operators", "recipients", "campaigns"))
    if (settings["mode"] != MODE or not key(settings["scope"]) or not identity(name)
            or not all(map(identity, readers)) or not isinstance(operators, dict)
            or not isinstance(recipients, dict) or not recipients or not isinstance(campaigns, dict) or not campaigns
            or type(settings["confirmation_seconds"]) is not int or not 1 <= settings["confirmation_seconds"] <= 86400):
        raise ValueError("Invalid campaign configuration")
    for actor, operator in operators.items():
        if (actor not in readers or not fields(operator, "grants", "credential")
                or not isinstance(operator["grants"], list)
                or any(not isinstance(grant, str) or grant not in GRANTS for grant in operator["grants"])
                or not valid_verifier(operator["credential"])):
            raise ValueError("Invalid operator grants")
    owners = set()
    for subject, recipient in recipients.items():
        if (not key(subject) or not subject.startswith("test-") or not fields(recipient, "actor", "language", "credential")
                or not identity(recipient["actor"]) or recipient["actor"] in owners
                or recipient["actor"] in readers or recipient["language"] not in LANGUAGES
                or not valid_verifier(recipient["credential"])):
            raise ValueError("Invalid synthetic recipient")
        owners.add(recipient["actor"])
    for campaign_id, campaign in campaigns.items():
        if (not key(campaign_id) or not fields(campaign, "kind", "author", "channel", "copy", "audience", "provider")
                or campaign["kind"] not in ("campaign", "referral") or not identity(campaign["author"])
                or campaign["author"] not in operators or "author" not in operators[campaign["author"]]["grants"]
                or not key(campaign["channel"]) or not isinstance(campaign["audience"], list)
                or not campaign["audience"] or not all(key(s) and s in recipients for s in campaign["audience"])
                or len(set(campaign["audience"])) != len(campaign["audience"])):
            raise ValueError("Invalid campaign")
        provider = campaign["provider"]
        if (not fields(provider, "type", "behavior") or provider["type"] != "local-test"
                or provider["behavior"] not in ("accept", "refuse", "fail")):
            raise ValueError("Only the local test provider is permitted")
        bilingual_copy(campaign["copy"])
    for option in ("erasure_policy", "measurements"):
        settings[option] = local_file(config, settings[option])
    if len({journal, settings["erasure_policy"], settings["measurements"]}) != 3:
        raise ValueError("Expected separate private files")
    return dict(name=name, journal=journal, **settings)


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def stamp(now):
    return now.isoformat(timespec="seconds").replace("+00:00", "Z")


def token_hash(token):
    return sha256(token.encode("utf-8")).hexdigest()


def revision(settings, campaign):
    recipients = settings["recipients"]
    # Credentials may rotate without changing the audience or the reviewed material.
    audience = {s: [recipients[s]["actor"], recipients[s]["language"]] for s in campaign["audience"]}
    return digest([settings["scope"], campaign, audience])


class Journal:
    def __init__(self, path, scope):
        self.snapshot = load(path)
        if (not fields(self.snapshot, "scope", "events") or self.snapshot["scope"] != scope
                or not isinstance(self.snapshot["events"], list)):
            raise ValueError("Invalid or foreign campaign journal")
        self.events = self.snapshot["events"]
        self.reviews = {}
        self.subscriptions = {}
        self.referrals = set()
        self.delivery = {}
        self.erasure = {}
        for event in self.events:
            if not fields(event, *FIELDS, "campaign", "subject", "command", "data"):
                raise ValueError("Invalid campaign event")
            self.apply(event)

    def apply(self, event):
        command, campaign, subject, actor, data = (
            event[k] for k in ("command", "campaign", "subject", "actor", "data"))
        if command in ("submit", "approve"):
            self.reviews[campaign] = event
        elif command in ("subscribe", "confirm", "opt-out"):
            self.subscriptions[campaign, subject, actor] = event
            if command == "confirm" and data["referred"]:
                self.referrals.add((campaign, subject))
        elif command == "dispatch":
            results = self.delivery.setdefault(campaign, {})
            for recipient, status in data["results"].items():
                if recipient in results or status not in ("accepted", "refused", "failed"):
                    raise ValueError("Invalid or duplicate delivery result")
                results[recipient] = status
        elif command == "erase":
            self.erasure[subject] = event
        else:
            raise ValueError("Invalid campaign event command")

    def record(self, settings, now, command, actor, campaign, subject, data, outcome="success"):
        action = f"campaigns.{command}" + (f":{campaign}" if campaign else "")
        event = dict(time=stamp(now), actor=actor, action=action, outcome=outcome,
                     campaign=campaign, subject=subject, command=command, data=data)
        self.events.append(event)
        write_snapshot(settings["journal"], self.snapshot)

    def consent(self, settings, campaign, subject, current, now):
        if subject in self.erasure:
            return "erasure_pending", {}
        actor = settings["recipients"][subject]["actor"]
        event = self.subscriptions.get((campaign, subject, actor))
        if event is None:
            return "not_subscribed", {}
        command, data = event["command"], event["data"]
        if command == "opt-out":
            return "opted_out", data
        if data["revision"] != current:
            return "not_subscribed", {}
        if command == "subscribe":
            return ("expired" if now >= _instant(data["expires"]) else "pending"), data
        return "confirmed", data

    def review(self, campaign, current):
        event = self.reviews.get(campaign)
        if event is None:
            return "draft"
        if event["data"]["revision"] != current:
            return "changed"
        return "approved" if event["command"] == "approve" else "in_review"

    def eligible(self, settings, campaign, current, now):
        return [s for s in settings["campaigns"][campaign]["audience"]
                if self.consent(settings, campaign, s, current, now)[0] == "confirmed"]


def conversions(settings, campaign, current, now):
    try:
        export = load(settings["measurements"])
        if (not fields(export, "scope", "mode", "campaigns") or export["scope"] != settings["scope"]
                or export["mode"] != MODE or not isinstance(export["campaigns"], dict)):
            raise ValueError("Invalid or foreign measurement export")
        if campaign not in export["campaigns"]:
            return "missing", None
        entry = export["campaigns"][campaign]
        if (not fields(entry, "revision", "observed_at", "conversions") or _instant(entry["observed_at"]) > now
                or type(entry["conversions"]) is not int or entry["conversions"] < 0):
            raise ValueError("Invalid conversion aggregate")
        if entry["revision"] != current:
            return "stale", None
        return "available", (entry["conversions"], entry["observed_at"])
    except FileNotFoundError:
        return "missing", None
    except SOURCE_ERRORS:
        return "measurement_failed", None


def preview(messages, settings, journal, campaign_id, current, now):
    campaign = settings["campaigns"][campaign_id]
    print(messages["heading"].format(name=settings["name"], scope=settings["scope"]))
    print(messages["boundary"])
    print(messages["metadata"].format(id=campaign_id, kind=messages[campaign["kind"]], author=campaign["author"],
                                     channel=campaign["channel"], revision=current,
                                     state=messages[journal.review(campaign_id, current)]))
    print(messages["audience"].format(eligible=len(journal.eligible(settings, campaign_id, current, now)),
                                     configured=len(campaign["audience"])))
    for language in LANGUAGES:
        copy = campaign["copy"][language]
        print(f"\n[{language}] {copy['title']}\n{copy['body']}")


def results(messages, settings, journal, campaign, current, now):
    print(messages["heading"].format(name=settings["name"], scope=settings["scope"]))
    print(messages["results_heading"].format(id=campaign, revision=current))
    counts = Counter(journal.delivery.get(campaign, {}).values())
    print(messages["delivery_totals"].format(accepted=counts["accepted"], refused=counts["refused"],
                                            failed=counts["failed"]))
    if settings["campaigns"][campaign]["kind"] == "referral":
        print(messages["referral_total"].format(count=sum(c == campaign for c, _ in journal.referrals)))
    status, measurement = conversions(settings, campaign, current, now)
    value = messages[status] if measurement is None else messages["observed"].format(
        count=measurement[0], time=measurement[1])
    print(messages["conversion_total"].format(value=value))


def check_write(args, settings, journal, actor, subject, campaign, current, now):
    command, campaign_id = args.command, args.campaign
    if command in REVIEW:
        require(current == args.revision, "changed")
        review = journal.review(campaign_id, current)
        if command == "submit":
            require(actor == campaign["author"], "denied")
            require(review in ("draft", "changed"), "already_reviewed")
        elif command == "approve":
            require(actor != campaign["author"], "independent")
            require(review == "in_review", "needs_review")
        else:
            require(review == "approved", "needs_approval")
    elif command == "erase":
        require(subject not in journal.erasure, "erasure_pending")
        try:
            allowed = erasure_allowed(settings["erasure_policy"], subject)
        except SOURCE_ERRORS:
            raise Refused("rights_unavailable") from None
        require(allowed, "rights_unavailable")
    else:
        state, _ = journal.consent(settings, campaign_id, subject, current, now)
        require(state != "erasure_pending", "erasure_pending")
        if command == "subscribe":
            require(state not in ("pending", "confirmed"), state)
        elif command == "confirm":
            require(state != "expired", "expired")
            require(state == "pending", "no_request")
        else:
            require(state != "opted_out", "opted_out")


def candidates(settings, journal, campaign, current, now, planned=None):
    prior = journal.delivery.get(campaign, {})
    eligible = journal.eligible(settings, campaign, current, now)
    remaining = [s for s in eligible if s not in prior]
    require(remaining, "duplicate" if eligible else "no_audience")
    if planned is not None:
        remaining = [s for s in remaining if s in planned]
        require(remaining, "changed")
    return remaining


def mutate(args, settings, journal, actor, subject, campaign, current, now, token, planned, messages):
    command, campaign_id = args.command, args.campaign
    data, outcome, output = {}, "success", "recorded"
    if command in ("submit", "approve"):
        data = {"revision": current}
    elif command == "dispatch":
        recipients = candidates(settings, journal, campaign_id, current, now, planned)
        delivery = {}
        for s in recipients:
            language = settings["recipients"][s]["language"]
            request = Publication(settings["scope"], campaign["channel"], f"{campaign_id}/{s}",
                                  {language: campaign["copy"][language]})
            try:
                receipt = deliver(request, campaign["provider"]["behavior"])
                delivery[s] = "accepted" if receipt is not None else "refused"
            except ProviderFailure:
                delivery[s] = "failed"
        data = {"revision": current, "results": delivery}
        if any(state != "accepted" for state in delivery.values()):
            outcome, output = "failed", "delivery_error"
    elif command == "subscribe":
        referrer = None
        if args.referral is not None:
            require(campaign["kind"] == "referral", "invalid_referral")
            for candidate in campaign["audience"]:
                if candidate == subject:
                    continue
                state, entry = journal.consent(settings, campaign_id, candidate, current, now)
                if state == "confirmed" and entry["code"] == args.referral:
                    referrer = candidate
                    break
            require(referrer is not None, "invalid_referral")
        secret = token_hex(16)
        expires = stamp(now + timedelta(seconds=settings["confirmation_seconds"]))
        data = {"revision": current, "hash": token_hash(secret), "expires": expires,
                "referrer": referrer, "referral": args.referral}
        output = messages["challenge"].format(code=secret, time=expires)
    elif command == "confirm":
        _, pending = journal.consent(settings, campaign_id, subject, current, now)
        require(compare_digest(token_hash(token), pending["hash"]), "invalid_code")
        referrer = pending["referrer"]
        referred = False
        if referrer in campaign["audience"]:
            state, entry = journal.consent(settings, campaign_id, referrer, current, now)
            referred = state == "confirmed" and entry["code"] == pending["referral"]
        data = {"revision": current, "code": token_hex(16) if campaign["kind"] == "referral" else None,
                "referred": referred}
        output = "confirmed"
    elif command == "erase":
        output = "erasure_pending"
    elif command == "opt-out":
        output = "opted_out"
    journal.record(settings, now, command, actor, campaign_id, subject, data, outcome)
    print(messages.get(output, output), file=sys.stderr if outcome == "failed" else sys.stdout)
    return int(outcome == "failed")


def run(args, messages):
    try:
        config = Path(args.solution).resolve(strict=True)
        settings = load_config(config)
        actor = pwd.getpwuid(os.getuid()).pw_name
    except (*SOURCE_ERRORS, KeyError):
        raise Refused("invalid_solution") from None
    command, campaign_id = args.command, args.campaign
    operator = settings["operators"].get(actor)
    subject, recipient = next(((s, r) for s, r in settings["recipients"].items() if r["actor"] == actor), (None, None))
    if command == "reward":
        raise Refused("reward_denied")
    grant = REVIEW.get(command) or READ.get(command)
    if grant:
        require(operator and grant in operator["grants"], "denied")
    else:
        require(recipient is not None, "denied")
    campaign = settings["campaigns"].get(campaign_id)
    if campaign_id is not None:
        require(campaign and (grant or subject in campaign["audience"]), "unknown")
    current = revision(settings, campaign) if campaign else None
    journal = Journal(settings["journal"], settings["scope"])
    now = now_utc()
    if command == "preview":
        preview(messages, settings, journal, campaign_id, current, now)
        return 0
    if command == "results":
        results(messages, settings, journal, campaign_id, current, now)
        return 0
    if command == "audit":
        print(json.dumps([{k: e[k] for k in FIELDS} for e in journal.events], ensure_ascii=False))
        return 0
    if command == "rights":
        print(messages["rights_heading"].format(scope=settings["scope"]))
        for s, event in sorted(journal.erasure.items()):
            print(messages["rights_item"].format(id=s, time=event["time"]))
        return 0
    if command in ("subscription", "referral-code"):
        state, data = journal.consent(settings, campaign_id, subject, current, now)
        if command == "subscription":
            print(messages[state])
        else:
            require(state == "confirmed" and campaign["kind"] == "referral" and data["code"], "no_referral")
            print(messages["share"].format(code=data["code"]))
        return 0

    check_write(args, settings, journal, actor, subject, campaign, current, now)
    planned = (set(candidates(settings, journal, campaign_id, current, now))
               if command == "dispatch" else None)
    if command in REVIEW:
        preview(messages, settings, journal, campaign_id, current, now)
        sys.stdout.flush()
    elif command == "subscribe":
        print(messages["heading"].format(name=settings["name"], scope=settings["scope"]))
        print(messages["boundary"])
        print(messages["subscription_preview"].format(id=campaign_id, channel=campaign["channel"]))
        copy = campaign["copy"][recipient["language"]]
        print(f"\n{copy['title']}\n{copy['body']}")
        sys.stdout.flush()
    print(messages[command], flush=True)
    credential = (operator if grant else recipient)["credential"]
    failure = confirm_and_authenticate(messages, credential)
    require(failure is None, failure)
    token = None
    if command == "confirm":
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                token = getpass.getpass(messages["enter_code"])
        except (OSError, EOFError, KeyboardInterrupt, UnicodeError, getpass.GetPassWarning):
            raise Refused("terminal_required") from None
    with locked_directory(config.parent):
        require(load_config(config) == settings, "changed")
        journal = Journal(settings["journal"], settings["scope"])
        now = now_utc()
        check_write(args, settings, journal, actor, subject, campaign, current, now)
        return mutate(args, settings, journal, actor, subject, campaign, current, now, token, planned, messages)


def main():
    language = "nl" if os.environ.get("CAMPAIGNS_LANG") == "nl" else "en"
    messages = load(Path(__file__).resolve().with_name("locales") / f"campaigns.{language}.json")

    class Parser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.set_defaults(campaign=None)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in (*READ, *REVIEW, *SELF, "erase", "reward"):
        sub = commands.add_parser(command, add_help=False, allow_abbrev=False)
        sub.add_argument("-h", "--help", action="help")
        if command not in ("audit", "rights", "erase"):
            sub.add_argument("campaign")
        if command in REVIEW:
            sub.add_argument("--revision", required=True)
        if command == "subscribe":
            sub.add_argument("--referral")
    try:
        return run(parser.parse_args(), messages)
    except Refused as failure:
        reason = failure.args[0]
        print(messages[reason], file=sys.stderr)
        return 2 if reason == "invalid_solution" else 1
    except (*SOURCE_ERRORS, KeyError, TypeError):
        print(messages["unavailable"], file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
