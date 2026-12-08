"""Govern a solution-local synthetic vulnerability-disclosure custody record.

The block keeps three evidence classes separate: publication (a signed public
artifact), recipient verification (challenge/response over a local test key)
and protected report handling (sealed reports under a custody key). Saving a
desired policy never publishes it and never verifies custody; custody and
retention are activated only by the control owner with a typed confirmation
and a fresh passphrase. Synthetic exercise only: local test keys, no live
disclosure channel.
"""

import argparse
import fcntl
import hashlib
import hmac
import json
import os
import pwd
import re
import secrets
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, report_date, solution_path
from snapshot import write_snapshot

MODE = "synthetic-test-only"
KEY_PURPOSES = ("custody", "verification", "artifact")
KEY_FIELDS = {"mode", "scope", "key_id", "purpose", "expires", "secret"}
SEAL_FIELDS = {"version", "scope", "key_id", "nonce", "ciphertext", "tag"}
RESPONSE_FIELDS = {"version", "scope", "recipient", "challenge", "response", "time"}
ARTIFACT_FIELDS = {"version", "scope", "key_id", "policy", "published", "until", "signature"}
ACTIONS = {
    "policy": "disclosure.policy.updated",
    "verify": "disclosure.verification.initiated",
    "activate": "disclosure.custody.activated",
    "renew": "disclosure.artifact.renewed",
    "decrypt": "disclosure.report.decrypted",
}
OPERATIONS = {action: operation for operation, action in ACTIONS.items()}
SOURCE_ERRORS = (OSError, ValueError, RuntimeError, UnicodeDecodeError)
ID = r"[a-z][a-z0-9-]{0,63}"
HEX32 = re.compile(r"[0-9a-f]{32}")
HEX64 = re.compile(r"[0-9a-f]{64}")
EVEN_HEX = re.compile(r"(?:[0-9a-f]{2})+")
POLICY_LIMIT = 4000
RETENTION_DAYS = range(1, 3651)
PROMPTS = {"activate": ("activate_prompt", "activate_word"),
           "decrypt": ("decrypt_prompt", "decrypt_word"),
           "renew": ("renew_prompt", "renew_word")}


def _text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip()


def _id(value):
    return isinstance(value, str) and re.fullmatch(ID, value) is not None


def _int(value):
    return type(value) is int


def _fields(value, fields):
    if not isinstance(value, dict) or value.keys() != fields:
        raise ValueError("Invalid object fields")
    return value


def _read_json(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _local_path(config, value):
    if not _text(value):
        raise ValueError("Invalid source path")
    path = Path(value)
    if path.is_absolute() or ".." in path.parts or path in (Path("."), Path(config.name)):
        raise ValueError("Expected a separate solution-local path")
    return config.parent / path


# --- Synthetic crypto contract (local test keys only; see the block docs) ---

def _derive(secret, nonce):
    return hashlib.sha256(secret + nonce).digest()


def _keystream(dk, length):
    stream = b""
    counter = 0
    while len(stream) < length:
        stream += hmac.new(dk, b"ctr" + counter.to_bytes(8, "big"), hashlib.sha256).digest()
        counter += 1
    return stream[:length]


def _seal_tag(dk, ciphertext):
    return hmac.new(dk, b"tag" + ciphertext, hashlib.sha256).hexdigest()


def seal_report(secret, nonce, plaintext):
    """Test-side sealing helper: the documented synthetic report format."""
    dk = _derive(secret, nonce)
    data = plaintext.encode("utf-8")
    ciphertext = bytes(a ^ b for a, b in zip(data, _keystream(dk, len(data))))
    return {"version": 1, "nonce": nonce.hex(), "ciphertext": ciphertext.hex(),
            "tag": _seal_tag(dk, ciphertext)}


def _open_sealed(secret, seal):
    dk = _derive(secret, bytes.fromhex(seal["nonce"]))
    ciphertext = bytes.fromhex(seal["ciphertext"])
    if not hmac.compare_digest(_seal_tag(dk, ciphertext), seal["tag"]):
        return None
    plaintext = bytes(a ^ b for a, b in zip(ciphertext, _keystream(dk, len(ciphertext))))
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        return None


def verification_response(secret, scope, recipient, challenge):
    """Test-side response helper: HMAC over the scoped challenge message."""
    message = f"{scope}:{recipient}:{challenge}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def artifact_payload(scope, key_id, policy, published, until):
    """The canonical signed payload: sorted keys, compact separators, raw UTF-8."""
    return json.dumps({"key_id": key_id, "policy": policy, "published": published,
                       "scope": scope, "until": until},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def artifact_signature(secret, payload):
    return hmac.new(secret, payload, hashlib.sha256).hexdigest()


# --- Solution-local evidence files -----------------------------------------

def _load_key(config, path, scope, purpose):
    data = _fields(_read_json(solution_path(path, config)), KEY_FIELDS)
    if (data["mode"] != MODE or data["scope"] != scope or data["purpose"] != purpose
            or not _id(data["key_id"]) or not isinstance(data["secret"], str)
            or not HEX64.fullmatch(data["secret"])):
        raise ValueError("Invalid key file")
    return {"key_id": data["key_id"], "expires": report_date(data["expires"]),
            "secret": bytes.fromhex(data["secret"])}


def _key_state(config, path, scope, purpose, day):
    try:
        key = _load_key(config, path, scope, purpose)
    except SOURCE_ERRORS:
        return "unavailable", None
    return ("expired" if key["expires"] < day else "ok"), key


def _sealed_report(config, path, scope):
    seal = _fields(_read_json(solution_path(path, config)), SEAL_FIELDS)
    if (_int(seal["version"]) and seal["version"] == 1 and seal["scope"] == scope
            and _id(seal["key_id"]) and isinstance(seal["nonce"], str) and HEX32.fullmatch(seal["nonce"])
            and isinstance(seal["ciphertext"], str) and EVEN_HEX.fullmatch(seal["ciphertext"])
            and isinstance(seal["tag"], str) and HEX64.fullmatch(seal["tag"])):
        return seal
    raise ValueError("Invalid sealed report")


def _check_response(config, path, scope, recipient, challenge, secret):
    data = _fields(_read_json(solution_path(path, config)), RESPONSE_FIELDS)
    if (not _int(data["version"]) or data["version"] != 1 or data["scope"] != scope
            or data["recipient"] != recipient or data["challenge"] != challenge
            or not isinstance(data["response"], str) or not HEX64.fullmatch(data["response"])):
        raise ValueError("Invalid verification response")
    expected = verification_response(secret, scope, recipient, challenge)
    if not hmac.compare_digest(expected, data["response"]):
        raise ValueError("Verification response does not match")
    return _instant(data["time"])


def _publication(config, artifact, scope, day, key_status, key):
    """Classify the signed artifact: missing, invalid, key_*, expired, verified."""
    try:
        data = _fields(_read_json(solution_path(artifact, config)), ARTIFACT_FIELDS)
    except FileNotFoundError:
        return "missing", None
    except SOURCE_ERRORS:
        return "invalid", None
    try:
        if (not _int(data["version"]) or data["version"] != 1 or data["scope"] != scope
                or not _id(data["key_id"]) or not _text(data["policy"], POLICY_LIMIT)
                or not isinstance(data["signature"], str) or not HEX64.fullmatch(data["signature"])):
            raise ValueError("Invalid artifact")
        _instant(data["published"])
        until = report_date(data["until"])
    except ValueError:
        return "invalid", None
    if key_status == "unavailable":
        return "key_unavailable", data
    if key_status == "expired":
        return "key_expired", data
    if data["key_id"] != key["key_id"]:
        return "invalid", None
    payload = artifact_payload(scope, data["key_id"], data["policy"], data["published"], data["until"])
    if not hmac.compare_digest(artifact_signature(key["secret"], payload), data["signature"]):
        return "invalid", None
    return ("expired" if until < day else "verified"), data


# --- Journal -----------------------------------------------------------------

def _validate(operation, data, day, valid_days):
    if operation == "policy":
        _fields(data, {"text"})
        if not _text(data["text"], POLICY_LIMIT):
            raise ValueError("Invalid policy text")
    elif operation == "verify":
        _fields(data, {"recipient", "challenge"})
        if not _id(data["recipient"]) or not HEX32.fullmatch(data["challenge"]):
            raise ValueError("Invalid verification challenge")
    elif operation == "activate":
        _fields(data, {"retention_days", "decision", "reason"})
        if (data["retention_days"] not in RETENTION_DAYS or not _text(data["decision"])
                or not _text(data["reason"])):
            raise ValueError("Invalid activation")
    elif operation == "renew":
        _fields(data, {"until"})
        until = report_date(data["until"])
        if not 0 <= (until - day).days < valid_days:
            raise ValueError("Outside the publication window")
    else:
        _fields(data, {"report"})
        if not _id(data["report"]):
            raise ValueError("Invalid report reference")


class Custody:
    def __init__(self):
        self.policy = None          # latest desired-policy event
        self.activation = None      # latest activation event
        self.challenges = {}        # recipient -> latest initiation event
        self.handled = []           # decryption events, in journal order


def _history(config, journal, scope, valid_days):
    if solution_path(journal, config) != journal:
        raise ValueError("Journal path changed")
    events = _read_json(journal)
    if not isinstance(events, list):
        raise ValueError("Invalid disclosure journal")
    state = Custody()
    for event in events:
        _fields(event, {"scope", "time", "actor", "action", "outcome", "data"})
        day = _instant(event["time"]).date()
        action, data = event["action"], event["data"]
        if (event["scope"] != scope or event["outcome"] != "success" or not _text(event["actor"])
                or not isinstance(action, str) or action not in OPERATIONS):
            raise ValueError("Invalid disclosure event")
        _validate(OPERATIONS[action], data, day, valid_days)
        if action == ACTIONS["policy"]:
            state.policy = event
        elif action == ACTIONS["verify"]:
            state.challenges[data["recipient"]] = event
        elif action == ACTIONS["activate"]:
            state.activation = event
        elif action == ACTIONS["renew"]:
            pass
        else:
            state.handled.append(event)
    return events, state


def _append(config, journal, scope, valid_days, expected, event, operation, after=None):
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events, _ = _history(config, journal, scope, valid_days)
        if len(events) != expected:
            return "conflict"
        now = datetime.now(timezone.utc)
        if operation == "renew" and not 0 <= (report_date(event["data"]["until"]) - now.date()).days < valid_days:
            return "date_window"
        events.append({**event, "scope": scope, "outcome": "success",
                       "time": now.strftime("%Y-%m-%dT%H:%M:%SZ")})
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump(events, file, ensure_ascii=False, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temp.replace(journal)
            finally:
                temp.unlink(missing_ok=True)
        if after is not None:
            after()
    finally:
        os.close(directory)
    return None


# --- Output -------------------------------------------------------------------

def _error(m, key, code=1, **values):
    print(m[key].format(**values) if values else m[key], file=sys.stderr)
    return code


def _auth(m, operation, credential):
    prompt, word = PROMPTS[operation]
    return confirm_and_authenticate(dict(m, confirm_prompt=m[prompt], confirm_word=m[word]), credential)


def _recipient_lines(m, config, state, scope, day, valid_days, responses, key_status, key):
    if not state.challenges:
        print(m["recipients_none"])
        return
    if key_status == "unavailable":
        print(m["key_unavailable"].format(purpose=m["purpose_verification"]))
        return
    for recipient in sorted(state.challenges):
        challenge = state.challenges[recipient]["data"]["challenge"]
        if key_status == "expired":
            print(m["recipient_key_expired"].format(recipient=recipient, expires=key["expires"]))
            continue
        path = responses / f"{recipient}.json"
        try:
            responded = _check_response(config, path, scope, recipient, challenge, key["secret"])
        except FileNotFoundError:
            print(m["recipient_missing"].format(recipient=recipient))
            continue
        except SOURCE_ERRORS:
            print(m["recipient_failed"].format(recipient=recipient))
            continue
        age = (day - responded.date()).days
        if age >= valid_days:
            print(m["recipient_stale"].format(recipient=recipient, time=data_time(responded), days=valid_days))
        else:
            print(m["recipient_verified"].format(recipient=recipient, time=data_time(responded)))


def data_time(instant):
    return instant.strftime("%Y-%m-%dT%H:%M:%SZ")


def _publication_text(m, status, data, key):
    if status == "verified":
        return m["publication"].format(published=data["published"], until=data["until"])
    if status == "expired":
        return m["artifact_expired"].format(until=data["until"])
    if status == "invalid":
        return m["artifact_invalid"]
    if status == "missing":
        return m["artifact_missing"]
    if status == "key_unavailable":
        return m["key_unavailable"].format(purpose=m["purpose_artifact"])
    return m["key_expired"].format(purpose=m["purpose_artifact"], expires=key["expires"])


def _show(m, name, day, state, config, scope, valid_days, paths, key_paths):
    print(m["heading"].format(name=name, date=day))
    print(m["boundary"])
    if state.activation is None:
        print(m["activation_none"])
    else:
        print(m["activation"].format(**state.activation, **state.activation["data"],
                                     days=state.activation["data"]["retention_days"]))
    if state.policy is None:
        print(m["policy_none"])
    else:
        print(m["policy_saved"].format(time=state.policy["time"], actor=state.policy["actor"]))
        print(state.policy["data"]["text"])
    key_states = {purpose: _key_state(config, key_paths[purpose], scope, purpose, day)
                  for purpose in KEY_PURPOSES}
    status, data = _publication(config, paths["artifact"], scope, day, *key_states["artifact"])
    print(_publication_text(m, status, data, key_states["artifact"][1]))
    if status == "verified" and state.policy is not None:
        print(m["policy_match" if data["policy"] == state.policy["data"]["text"] else "policy_differ"])
    _recipient_lines(m, config, state, scope, day, valid_days, paths["responses"], *key_states["verification"])
    for purpose in KEY_PURPOSES:
        key_status, key = key_states[purpose]
        word = m[f"purpose_{purpose}"]
        if key_status == "unavailable":
            print(m["key_unavailable"].format(purpose=word))
        elif key_status == "expired":
            print(m["key_state_expired"].format(purpose=word, key_id=key["key_id"], expires=key["expires"]))
        else:
            print(m["key_state"].format(purpose=word, key_id=key["key_id"], expires=key["expires"]))
    if not state.handled:
        print(m["reports_none"])
    for event in state.handled:
        print(m["report_handled"].format(report=event["data"]["report"], time=event["time"],
                                         actor=event["actor"]))
    return 0


# --- Command flow ---------------------------------------------------------------

def _run(args, m):
    operation = args.operation
    writing = operation in ACTIONS
    try:
        now = datetime.now(timezone.utc)
        day = now.date() if args.as_of is None else report_date(args.as_of)
        if writing and args.as_of is not None:
            return _error(m, "invalid_arguments", 2)
        if operation == "verify" and not _id(args.recipient):
            return _error(m, "invalid_arguments", 2)
        if operation == "decrypt" and not _id(args.report):
            return _error(m, "invalid_arguments", 2)
        until = report_date(args.until) if operation == "renew" else None
        if operation == "activate" and (args.retention_days not in RETENTION_DAYS
                                        or not _text(args.decision) or not _text(args.reason)):
            return _error(m, "invalid_arguments", 2)
        if operation == "policy" and not _text(args.text, POLICY_LIMIT):
            return _error(m, "invalid_policy", 2)
    except ValueError:
        return _error(m, "invalid_arguments", 2)
    try:
        config = Path(args.solution).resolve(strict=True)
        (name, journal, readers, mode, scope, editors, decryptors, publishers, control_owner,
         credentials, keys, responses, reports, artifact, valid_days) = load_solution(
            config, "events", "mode", "scope", "editors", "decryptors", "publishers",
            "control_owner", "credentials", "keys", "responses", "reports", "artifact", "valid_days")
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers:
            return _error(m, "denied")
        if (mode != MODE or not _id(scope) or not _text(name) or type(valid_days) is not int
                or valid_days < 1 or not isinstance(control_owner, str) or control_owner not in readers):
            raise ValueError("Invalid disclosure configuration")
        for group in (editors, decryptors, publishers):
            if not isinstance(group, list) or not all(isinstance(user, str) and user in readers
                                                      for user in group):
                raise ValueError("Invalid grant list")
        if not isinstance(credentials, dict) or not all(user in readers and valid_verifier(credential)
                                                        for user, credential in credentials.items()):
            raise ValueError("Invalid credentials")
        if not {control_owner, *decryptors, *publishers} <= credentials.keys():
            raise ValueError("Missing credentials for a fresh-authentication grant")
        if not isinstance(keys, dict) or keys.keys() != set(KEY_PURPOSES) or not all(
                isinstance(path, str) for path in keys.values()):
            raise ValueError("Invalid key map")
        key_paths = {purpose: _local_path(config, keys[purpose]) for purpose in KEY_PURPOSES}
        paths = {"responses": _local_path(config, responses), "reports": _local_path(config, reports),
                 "artifact": _local_path(config, artifact)}
    except (*SOURCE_ERRORS, KeyError):
        return _error(m, "invalid_solution", 2)

    grant = {"policy": editors, "verify": editors, "decrypt": decryptors, "renew": publishers}.get(operation)
    if grant is not None and actor not in grant:
        return _error(m, "denied")
    if operation == "activate" and actor != control_owner:
        return _error(m, "denied")

    if operation == "read":
        key_status, key = _key_state(config, key_paths["artifact"], scope, "artifact", day)
        status, data = _publication(config, paths["artifact"], scope, day, key_status, key)
        text = _publication_text(m, status, data, key)
        if status != "verified":
            print(text, file=sys.stderr)
            return 1
        print(m["heading"].format(name=name, date=day))
        print(m["boundary"])
        print(text)
        print(data["policy"])
        return 0

    try:
        events, state = _history(config, journal, scope, valid_days)
    except SOURCE_ERRORS:
        return _error(m, "journal_unavailable")

    if operation == "show":
        return _show(m, name, day, state, config, scope, valid_days, paths, key_paths)

    if operation == "policy":
        if state.policy is not None and state.policy["data"]["text"] == args.text:
            return _error(m, "unchanged")
        data = {"text": args.text}
    elif operation == "verify":
        data = {"recipient": args.recipient, "challenge": secrets.token_hex(16)}
    elif operation == "activate":
        data = {"retention_days": args.retention_days, "decision": args.decision, "reason": args.reason}
        print(m["preview_activate"].format(days=args.retention_days, decision=args.decision,
                                           reason=args.reason), flush=True)
    elif operation == "renew":
        if state.activation is None:
            return _error(m, "not_activated")
        if state.policy is None:
            return _error(m, "no_policy")
        if not 0 <= (until - now.date()).days < valid_days:
            return _error(m, "date_window", 2)
        key_status, key = _key_state(config, key_paths["artifact"], scope, "artifact", now.date())
        if key_status == "unavailable":
            return _error(m, "key_unavailable", purpose=m["purpose_artifact"])
        if key_status == "expired":
            return _error(m, "key_expired", purpose=m["purpose_artifact"], expires=key["expires"])
        print(m["preview_renew"].format(until=args.until, time=state.policy["time"],
                                        actor=state.policy["actor"]))
        print(state.policy["data"]["text"])
        data = {"until": args.until}
    else:  # decrypt
        if state.activation is None:
            return _error(m, "not_activated")
        report_path = paths["reports"] / f"{args.report}.json"
        if not report_path.is_file():
            return _error(m, "unknown_report")
        try:
            seal = _sealed_report(config, report_path, scope)
        except SOURCE_ERRORS:
            return _error(m, "invalid_seal")
        key_status, key = _key_state(config, key_paths["custody"], scope, "custody", now.date())
        if key_status == "unavailable":
            return _error(m, "key_unavailable", purpose=m["purpose_custody"])
        if key_status == "expired":
            return _error(m, "key_expired", purpose=m["purpose_custody"], expires=key["expires"])
        if seal["key_id"] != key["key_id"]:
            return _error(m, "invalid_seal")
        plaintext = _open_sealed(key["secret"], seal)
        if plaintext is None:
            return _error(m, "invalid_seal")
        print(m["preview_decrypt"].format(report=args.report, key_id=key["key_id"],
                                          expires=key["expires"]), flush=True)
        data = {"report": args.report}

    if operation in PROMPTS:
        sys.stdout.flush()
        failure = _auth(m, operation, credentials[actor])
        if failure is not None:
            return _error(m, failure)

    after = None
    if operation == "renew":
        def after():
            published = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            payload = artifact_payload(scope, key["key_id"], state.policy["data"]["text"],
                                       published, args.until)
            write_snapshot(paths["artifact"], {
                "version": 1, "scope": scope, "key_id": key["key_id"],
                "policy": state.policy["data"]["text"], "published": published,
                "until": args.until, "signature": artifact_signature(key["secret"], payload)})

    try:
        failure = _append(config, journal, scope, valid_days, len(events),
                          {"action": ACTIONS[operation], "actor": actor, "data": data}, operation,
                          after=after)
    except SOURCE_ERRORS:
        return _error(m, "artifact_failed" if operation == "renew" else "journal_unavailable")
    if failure:
        return _error(m, failure)

    if operation == "decrypt":
        print(plaintext)
        print(m[ACTIONS[operation]].format(report=args.report))
    elif operation == "verify":
        print(m["challenge"].format(recipient=args.recipient, challenge=data["challenge"]))
        print(m["response_path"].format(path=paths["responses"] / f"{args.recipient}.json"))
        print(m[ACTIONS[operation]].format(recipient=args.recipient))
    elif operation == "activate":
        print(m[ACTIONS[operation]].format(days=args.retention_days))
    elif operation == "renew":
        print(m[ACTIONS[operation]].format(until=args.until))
    else:
        print(m[ACTIONS[operation]])
    return 0


def main():
    language = "nl" if os.environ.get("DISCLOSURE_LANG") == "nl" else "en"
    messages = _read_json(Path(__file__).with_name("locales") / f"disclosure.{language}.json")

    class DisclosureParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['invalid_arguments']}\n{self.format_help()}")

    parser = DisclosureParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--as-of")
    commands = parser.add_subparsers(dest="operation", required=True)
    for operation in ("show", "policy", "verify", "decrypt", "renew", "read", "activate"):
        command = commands.add_parser(operation, add_help=False, allow_abbrev=False)
        command.add_argument("-h", "--help", action="help")
        if operation == "policy":
            command.add_argument("--text", required=True)
        if operation == "verify":
            command.add_argument("recipient")
        if operation == "decrypt":
            command.add_argument("report")
        if operation == "renew":
            command.add_argument("--until", required=True)
        if operation == "activate":
            command.add_argument("--retention-days", type=int, required=True)
            command.add_argument("--decision", required=True)
            command.add_argument("--reason", required=True)
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
