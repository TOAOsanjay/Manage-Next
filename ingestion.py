"""Governance register of scoped content ingestion: pairing, resumable
bounded uploads with intake validation and quarantine, watched folders,
approved external imports and the integration activation gate."""

import argparse
import fcntl
import hashlib
import json
import os
import pwd
import secrets
import stat
import sys
from datetime import datetime, timezone
from hmac import compare_digest
from pathlib import Path
from re import fullmatch
from tempfile import NamedTemporaryFile

from auditlog import load_solution, unique_keys
from local_auth import confirm_and_authenticate, valid_verifier
from reporting import _instant, solution_path

MODE = "synthetic-test-only"
PAIRED = "ingestion.pairing.paired"
REVOKED = "ingestion.pairing.revoked"
DISCONNECTED = "ingestion.client.disconnected"
BEGUN = "ingestion.upload.begun"
RECEIVED = "ingestion.chunk.received"
QUARANTINED = "ingestion.upload.quarantined"
RELEASED = "ingestion.upload.released"
DISPOSED = "ingestion.upload.disposed"
COMPLETED = "ingestion.upload.completed"
ABORTED = "ingestion.upload.aborted"
WATCH_ADDED = "ingestion.watch.added"
WATCH_ASSIGNED = "ingestion.watch.assigned"
WATCH_STARTED = "ingestion.watch.started"
WATCH_PAUSED = "ingestion.watch.paused"
WATCH_REMOVED = "ingestion.watch.removed"
WATCH_AUTOSTART = "ingestion.watch.autostart"
IMPORTED = "ingestion.import.recorded"
ENABLED = "ingestion.integration.enabled"
COMMON = ("scope", "time", "actor", "action", "outcome", "reason")
FIELDS = {PAIRED: ("client", "expires", "digest"), REVOKED: ("client", "expires"),
          DISCONNECTED: ("client",), BEGUN: ("upload", "client", "destination", "chunks"),
          RECEIVED: ("upload", "chunk", "digest", "size"), QUARANTINED: ("upload", "detail"),
          RELEASED: ("upload",), DISPOSED: ("upload",),
          COMPLETED: ("upload", "destination", "digest"), ABORTED: ("upload",),
          WATCH_ADDED: ("watch", "destination"), WATCH_ASSIGNED: ("watch", "destination"),
          WATCH_STARTED: ("watch",), WATCH_PAUSED: ("watch",), WATCH_REMOVED: ("watch",),
          WATCH_AUTOSTART: ("watch", "consent"),
          IMPORTED: ("item", "target", "destination"), ENABLED: ("integration", "policy")}
ROLES = ("ingester", "custodian")
CUSTODIAN_OPERATIONS = frozenset(("pair", "revoke_pairing", "release", "dispose", "import_item",
                                  "enable_integration"))
UPLOAD_OPERATIONS = frozenset(("begin", "send", "complete", "abort"))
SOURCE_ERRORS = (OSError, ValueError, RuntimeError)
HEX64 = r"[0-9a-f]{64}"
HEX32 = r"[0-9a-f]{32}"
COMPONENT = r"[a-z0-9][a-z0-9-]{0,23}"
RESERVED_COMPONENTS = frozenset(("clients",))
MAX_CHUNKS_LIMIT = 10_000
MAX_CHUNK_BYTES_LIMIT = 64 * 1024 * 1024


def _object(value, *fields):
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise ValueError("Invalid object fields")
    return value


def _text(value, limit=200):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip()


def _matches(value, pattern):
    return isinstance(value, str) and fullmatch(pattern, value) is not None


def _identifier(value):
    return _matches(value, r"[a-z][a-z0-9-]{0,63}")


def _destination(value):
    """A bounded virtual destination: 1-4 components, no traversal, no absolutes."""
    if not isinstance(value, str) or not 0 < len(value) <= 120:
        return False
    parts = value.split("/")
    return (1 <= len(parts) <= 4 and all(_matches(part, COMPONENT) for part in parts)
            and not any(part in RESERVED_COMPONENTS for part in parts))


def _target(value):
    return _text(value) and value.startswith("https://") and " " not in value


def _count(value, low, high):
    if not _matches(value, r"(0|[1-9][0-9]*)"):
        return False
    return low <= int(value) <= high


def _json(path):
    if not stat.S_ISREG(path.stat().st_mode):
        raise ValueError("Expected a regular file")
    with path.open(encoding="utf-8") as file:
        return json.load(file, object_pairs_hook=unique_keys)


def _validate(event, scope):
    action = event.get("action") if isinstance(event, dict) else None
    if action not in FIELDS:
        raise ValueError("Invalid ingestion event action")
    _object(event, *(set(COMMON) | set(FIELDS[action])))
    _instant(event["time"])
    if (event["scope"] != scope or event["outcome"] != "success" or not _text(event["actor"])
            or not _text(event["reason"])):
        raise ValueError("Invalid ingestion event")
    for field in FIELDS[action]:
        value = event[field]
        if field in ("client", "upload", "watch", "item", "integration"):
            valid = _identifier(value)
        elif field == "destination":
            valid = _destination(value)
        elif field == "digest":
            valid = _matches(value, HEX64)
        elif field == "expires":
            valid = True
            _instant(value)
        elif field == "chunks":
            valid = _count(value, 1, MAX_CHUNKS_LIMIT)
        elif field in ("chunk", "size"):
            valid = _count(value, 0, 2**63)
        elif field == "target":
            valid = _target(value)
        elif field == "detail":
            valid = _matches(value, r"[a-z][a-z0-9-]{0,63}")
        else:  # consent, policy
            valid = _text(value)
        if not valid:
            raise ValueError(f"Invalid ingestion event field {field}")
    return event


def _events(config, path, scope):
    if solution_path(path, config) != path:
        raise ValueError("Journal must not be a symlink")
    try:
        events = _json(path)
    except FileNotFoundError:
        return []
    if not isinstance(events, list):
        raise ValueError("Invalid ingestion journal")
    return [_validate(event, scope) for event in events]


def _combined(received, chunks):
    """The finalization digest: sha256 over the ordered chunk digests."""
    joined = "\n".join(received[str(index)][0] for index in range(chunks))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _fold(events):
    """Replay the journal into pairings, uploads, watches, imports and
    integrations; reject an impossible history. Fold rules use only journal
    data, so replays stay deterministic; expiry against the current clock is
    enforced at read and plan time only."""
    pairings, uploads, watches, imports, integrations = {}, {}, {}, {}, {}
    for event in events:
        action = event["action"]
        if action in (PAIRED, REVOKED, DISCONNECTED):
            key = event["client"]
            pairing = pairings.get(key)
            alive = (pairing is not None and pairing["status"] == "active"
                     and pairing["expires"] > event["time"])
            if action == PAIRED:
                if alive:
                    raise ValueError("Overlapping pairing")
                pairings[key] = {"status": "active", "expires": event["expires"],
                                 "digest": event["digest"], "paired": event["time"],
                                 "actor": event["actor"], "reason": event["reason"],
                                 "revoked": None, "disconnected": False}
            elif not alive:
                raise ValueError("Revocation or disconnection without an active pairing")
            elif action == REVOKED:
                pairing.update(status="revoked", revoked=event["time"],
                               actor=event["actor"], reason=event["reason"])
            else:
                pairing["disconnected"] = True
        elif action in (BEGUN, RECEIVED, QUARANTINED, RELEASED, DISPOSED, COMPLETED, ABORTED):
            key = event["upload"]
            upload = uploads.get(key)
            if action == BEGUN:
                if upload is not None and upload["status"] not in ("aborted", "disposed"):
                    raise ValueError("Upload begun while active or final")
                uploads[key] = {"status": "in_flight", "client": event["client"],
                                "destination": event["destination"],
                                "chunks": int(event["chunks"]), "received": {},
                                "begun": event["time"], "time": None, "actor": None,
                                "reason": None, "detail": None, "digest": None}
                continue
            if upload is None:
                raise ValueError("Upload event without a begun upload")
            if action == RECEIVED:
                chunk = int(event["chunk"])
                if upload["status"] != "in_flight" or not 0 <= chunk < upload["chunks"]:
                    raise ValueError("Chunk outside an in-flight upload")
                if event["chunk"] in upload["received"]:
                    raise ValueError("Chunk recorded twice")
                upload["received"][event["chunk"]] = (event["digest"], int(event["size"]))
            elif action == QUARANTINED:
                if upload["status"] != "in_flight":
                    raise ValueError("Quarantine without an in-flight upload")
                upload.update(status="quarantined", time=event["time"], actor=event["actor"],
                              detail=event["detail"])
            elif action == RELEASED:
                if upload["status"] != "quarantined":
                    raise ValueError("Release without a quarantined upload")
                upload.update(status="in_flight", time=None, actor=None, detail=None)
            elif action == DISPOSED:
                if upload["status"] != "quarantined":
                    raise ValueError("Disposal without a quarantined upload")
                upload.update(status="disposed", time=event["time"], actor=event["actor"],
                              reason=event["reason"])
            elif action == COMPLETED:
                if (upload["status"] != "in_flight"
                        or len(upload["received"]) != upload["chunks"]
                        or event["destination"] != upload["destination"]
                        or event["digest"] != _combined(upload["received"], upload["chunks"])):
                    raise ValueError("Completion without a fully received in-flight upload")
                upload.update(status="completed", time=event["time"], actor=event["actor"],
                              digest=event["digest"])
            else:  # ABORTED
                if upload["status"] != "in_flight":
                    raise ValueError("Abort without an in-flight upload")
                upload.update(status="aborted", time=event["time"], actor=event["actor"],
                              reason=event["reason"])
        elif action in (WATCH_ADDED, WATCH_ASSIGNED, WATCH_STARTED, WATCH_PAUSED,
                        WATCH_REMOVED, WATCH_AUTOSTART):
            key = event["watch"]
            watch = watches.get(key)
            if action == WATCH_ADDED:
                if watch is not None and watch["status"] != "removed":
                    raise ValueError("Watch added twice without removal")
                watches[key] = {"status": "idle", "destination": event["destination"],
                                "autostart": None}
            elif watch is None or watch["status"] == "removed":
                raise ValueError("Watch event without an active watch")
            elif action == WATCH_ASSIGNED:
                watch["destination"] = event["destination"]
            elif action == WATCH_STARTED:
                if watch["status"] not in ("idle", "paused"):
                    raise ValueError("Watch started twice")
                watch["status"] = "running"
            elif action == WATCH_PAUSED:
                if watch["status"] != "running":
                    raise ValueError("Watch paused without running")
                watch["status"] = "paused"
            elif action == WATCH_REMOVED:
                watch["status"] = "removed"
            else:  # WATCH_AUTOSTART
                if watch["autostart"] is not None:
                    raise ValueError("Autostart consent recorded twice")
                watch["autostart"] = event["time"]
        elif action == IMPORTED:
            if event["item"] in imports:
                raise ValueError("Import recorded twice")
            imports[event["item"]] = {"target": event["target"],
                                      "destination": event["destination"],
                                      "time": event["time"], "actor": event["actor"],
                                      "reason": event["reason"]}
        else:  # ENABLED
            if event["integration"] in integrations:
                raise ValueError("Integration enabled twice")
            integrations[event["integration"]] = {"policy": event["policy"],
                                                  "time": event["time"],
                                                  "actor": event["actor"],
                                                  "reason": event["reason"]}
    return pairings, uploads, watches, imports, integrations


def _write_json_atomic(directory, name, payload, mode):
    directory.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as file:
        temp = Path(file.name)
        try:
            json.dump(payload, file, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
            file.close()
            os.chmod(temp, mode)
            temp.replace(directory / name)
        finally:
            temp.unlink(missing_ok=True)


def _record(config, journal, scope, additions, expected):
    # Journal growth and the recorded change are one atomic step, as in the verification register.
    directory = os.open(journal.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        events = _events(config, journal, scope)
        if len(events) != expected:
            return False
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        events.extend({**event, "scope": scope, "outcome": "success", "time": now} for event in additions)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=journal.parent, delete=False) as file:
            temp = Path(file.name)
            try:
                json.dump(events, file, indent=2)
                file.write("\n")
                file.flush()
                os.fsync(file.fileno())
                file.close()
                temp.replace(journal)
            finally:
                temp.unlink(missing_ok=True)
    finally:
        os.close(directory)
    return True


def _pairing_state(pairing, now):
    """The clock-enforced pairing status: active, expired, revoked or absent."""
    if pairing is None:
        return None
    if pairing["status"] != "active":
        return "revoked"
    return "active" if pairing["expires"] > now else "expired"


def _pairing_refusal(pairing, now):
    status = _pairing_state(pairing, now)
    if status == "active":
        return None
    return {"expired": "expired_pairing", "revoked": "revoked_pairing"}.get(status, "not_paired")


def _show(messages, solution, pairings, uploads, watches, imports, integrations, now):
    print(messages["destinations_heading"])
    for destination in solution["destinations"]:
        print(f"  {destination}")
    print(messages["pairings_heading"])
    if not pairings:
        print(messages["no_pairings"])
    for key, row in pairings.items():
        status = _pairing_state(row, now)
        if status == "revoked":
            print(messages["pairing_revoked"].format(client=key, **row))
        elif status == "expired":
            print(messages["pairing_expired"].format(client=key, **row))
        elif row["disconnected"]:
            print(messages["pairing_active_disconnected"].format(client=key, **row))
        else:
            print(messages["pairing_active"].format(client=key, **row))
    print(messages["uploads_heading"])
    if not uploads:
        print(messages["no_uploads"])
    for key, row in uploads.items():
        if row["status"] == "in_flight":
            print(messages["upload_flight"].format(id=key, destination=row["destination"],
                                                   client=row["client"],
                                                   received=len(row["received"]),
                                                   chunks=row["chunks"], begun=row["begun"]))
        elif row["status"] == "quarantined":
            print(messages["upload_quarantined"].format(id=key, time=row["time"],
                                                        actor=row["actor"], detail=row["detail"]))
        elif row["status"] == "completed":
            print(messages["upload_completed"].format(id=key, time=row["time"],
                                                      actor=row["actor"],
                                                      destination=row["destination"],
                                                      digest=row["digest"]))
        else:
            print(messages[f"upload_{row['status']}"].format(id=key, time=row["time"],
                                                             actor=row["actor"],
                                                             reason=row["reason"]))
    print(messages["watches_heading"])
    shown = [row for row in watches.values() if row["status"] != "removed"]
    if not shown:
        print(messages["no_watches"])
    for key, row in watches.items():
        if row["status"] == "removed":
            continue
        autostart = (messages["autostart_suffix"].format(time=row["autostart"])
                     if row["autostart"] else "")
        print(messages["watch_row"].format(watch=key, destination=row["destination"],
                                           state=messages[f"state_{row['status']}"],
                                           autostart=autostart))
    print(messages["imports_heading"])
    if not imports:
        print(messages["no_imports"])
    for key, row in imports.items():
        print(messages["import_row"].format(item=key, **row))
    print(messages["integrations_heading"])
    if not integrations:
        print(messages["no_integrations"])
    for key, row in integrations.items():
        print(messages["integration_row"].format(integration=key, **row))


def _error(messages, key, code=1):
    print(messages[key], file=sys.stderr)
    return code


OPERATIONS = ("pair", "revoke_pairing", "disconnect", "begin", "send", "complete", "abort",
              "release", "dispose", "watch_add", "watch_assign", "watch_start", "watch_pause",
              "watch_remove", "watch_autostart", "import_item", "enable_integration")
PRIMARY = {"pair": "pair", "revoke_pairing": "revoke_pairing", "disconnect": "disconnect",
           "begin": "begin", "send": "send", "complete": "complete", "abort": "abort",
           "release": "release", "dispose": "dispose", "watch_add": "watch_add",
           "watch_assign": "watch_assign", "watch_start": "watch_start",
           "watch_pause": "watch_pause", "watch_remove": "watch_remove",
           "watch_autostart": "watch_autostart", "import_item": "import_item",
           "enable_integration": "enable_integration"}
RESTRICTED = {"expires": ("pair",), "client": ("begin", "send", "complete", "abort"),
              "destination": ("begin", "watch_add", "watch_assign", "import_item"),
              "chunks": ("begin",), "chunk": ("send",), "file": ("send",),
              "digest": ("send",), "consent": ("watch_autostart",), "target": ("import_item",)}


def _operation(args):
    selected = [name for name in OPERATIONS if getattr(args, name) is not None]
    if len(selected) != 1:
        return "multiple" if selected else None
    return selected[0]


def _role(operation):
    return "custodian" if operation in CUSTODIAN_OPERATIONS else "ingester"


def _restricted(args, operation):
    """Option exclusivity: every modifier belongs to exactly one operation
    shape (--digest is the one optional modifier)."""
    for name, allowed in RESTRICTED.items():
        present = getattr(args, name) is not None
        if present and operation not in allowed:
            return False
        if name != "digest" and (operation in allowed) != present:
            return False
    return True


def _valid(operation, args):
    """Syntactic argument validation; state- and policy-dependent checks live
    in _plan and _run."""
    if not _text(args.reason):
        return False
    if not _identifier(getattr(args, PRIMARY[operation])):
        return False
    if operation == "pair":
        try:
            _instant(args.expires)
        except (TypeError, ValueError):
            return False
    if operation in UPLOAD_OPERATIONS and not _identifier(args.client):
        return False
    if operation == "begin":
        if not _count(args.chunks, 1, MAX_CHUNKS_LIMIT):
            return False
        if not _destination(args.destination):
            return False
    if operation in ("watch_add", "watch_assign", "import_item") and not _destination(args.destination):
        return False
    if operation == "send":
        if not _count(args.chunk, 0, 2**63) or not _text(args.file, 4096):
            return False
        if args.digest is not None and not _matches(args.digest, HEX64):
            return False
    if operation == "watch_autostart" and not _text(args.consent):
        return False
    if operation == "import_item" and not _target(args.target):
        return False
    return True


def _plan_send(messages, solution, args, key, upload, addition, record):
    if int(args.chunk) >= upload["chunks"]:
        return ("error", "chunk_out_of_range")
    try:
        resolved = Path(args.file).resolve()
        if solution_path(resolved, solution["config"]) != resolved or not resolved.is_file():
            return ("error", "chunk_unreadable")
        content = resolved.read_bytes()
    except SOURCE_ERRORS:
        return ("error", "chunk_unreadable")
    if not content:
        return ("error", "chunk_unreadable")
    if len(content) > solution["limits"]["max_chunk_bytes"]:
        return ("error", "chunk_too_large")
    digest = hashlib.sha256(content).hexdigest()
    if args.digest is not None and args.digest != digest:
        # Intake validation failed: the upload is quarantined, never finalized.
        return record([addition(QUARANTINED, upload=key, detail="digest-mismatch")],
                      [messages["quarantined_done"].format(id=key)], None, None, 1)
    previous = upload["received"].get(args.chunk)
    if previous is not None:
        if previous[0] != digest:
            return ("error", "duplicate_chunk")
        return ("noop", messages["unchanged_chunk"].format(id=key, chunk=args.chunk))
    return record([addition(RECEIVED, upload=key, chunk=args.chunk, digest=digest,
                            size=str(len(content)))],
                  [messages["received_done"].format(id=key, chunk=args.chunk,
                                                    size=len(content))])


def _client_token(solution, client):
    """The paired client's local credential token; ValueError when absent or foreign."""
    path = solution["storage"] / "clients" / f"{client}.json"
    try:
        credential = _json(path)
    except (FileNotFoundError, NotADirectoryError):
        raise ValueError("No local client credential")
    _object(credential, "client", "scope", "expires", "token")
    if credential["client"] != client or credential["scope"] != solution["scope"]:
        raise ValueError("Foreign client credential")
    if not _matches(credential["token"], HEX32):
        raise ValueError("Invalid client credential token")
    return credential["token"]


def _plan(messages, solution, operation, args, state, now):
    """Plan one change against the current state.

    Returns ("error", key), ("noop", line) or
    ("record", additions, preview, lines, side, code) where preview is the
    ceremony preview (or None), lines are the post-record stdout lines, side
    is None, ("pre", callable, cleanup-path) or ("post", callable), and code
    is the exit code after a successful record."""
    pairings, uploads, watches, imports, integrations = state
    reason = args.reason
    actor = solution["actor"]

    def addition(action, **fields):
        return {"actor": actor, "reason": reason, "action": action, **fields}

    def record(additions, lines, preview=None, side=None, code=0):
        return ("record", additions, preview, lines, side, code)

    if operation in UPLOAD_OPERATIONS:
        pairing = pairings.get(args.client)
        refusal = _pairing_refusal(pairing, now)
        if refusal is not None:
            return ("error", refusal)
        try:
            token = _client_token(solution, args.client)
        except (*SOURCE_ERRORS, KeyError):
            return ("error", "no_credential")
        if not compare_digest(hashlib.sha256(token.encode()).hexdigest(), pairing["digest"]):
            return ("error", "denied")

    if operation == "pair":
        if args.expires <= now:
            return ("error", "expiry_past")
        if _pairing_state(pairings.get(args.pair), now) == "active":
            return ("error", "already_paired")
        token = secrets.token_hex(16)
        digest = hashlib.sha256(token.encode()).hexdigest()
        path = solution["storage"] / "clients" / f"{args.pair}.json"
        credential = {"client": args.pair, "scope": solution["scope"],
                      "expires": args.expires, "token": token}

        def write_credential():
            _write_json_atomic(path.parent, path.name, credential, 0o600)
        preview = messages["pair_preview"].format(client=args.pair, expires=args.expires)
        return record([addition(PAIRED, client=args.pair, expires=args.expires, digest=digest)],
                      [messages["paired_done"]], preview, ("pre", write_credential, path))
    if operation in ("revoke_pairing", "disconnect"):
        client = getattr(args, operation)
        pairing = pairings.get(client)
        refusal = _pairing_refusal(pairing, now)
        if refusal is not None:
            return ("error", refusal)
        if operation == "revoke_pairing":
            preview = messages["revoke_preview"].format(client=client,
                                                        expires=pairing["expires"])
            return record([addition(REVOKED, client=client, expires=pairing["expires"])],
                          [messages["recorded"]], preview)
        path = solution["storage"] / "clients" / f"{client}.json"

        def clear_credential():
            path.unlink(missing_ok=True)
        return record([addition(DISCONNECTED, client=client)],
                      [messages["disconnected_done"]], None, ("post", clear_credential, None))
    if operation in UPLOAD_OPERATIONS:
        key = getattr(args, operation)
        upload = uploads.get(key)
        if operation == "begin":
            if upload is not None and upload["status"] not in ("aborted", "disposed"):
                return ("error", {"completed": "upload_final", "in_flight": "already_in_flight",
                                  "quarantined": "upload_in_use"}[upload["status"]])
            if args.destination not in solution["destinations"]:
                return ("error", "destination_unapproved")
            return record([addition(BEGUN, upload=key, client=args.client,
                                    destination=args.destination, chunks=args.chunks)],
                          [messages["begun_done"].format(id=key, destination=args.destination,
                                                         chunks=args.chunks)])
        if upload is None:
            return ("error", "unknown_upload")
        if upload["status"] == "completed":
            return ("error", "upload_final")
        if upload["status"] != "in_flight":
            return ("error", "upload_not_flight")
        if operation == "send":
            return _plan_send(messages, solution, args, key, upload, addition, record)
        if operation == "complete":
            if len(upload["received"]) != upload["chunks"]:
                return ("error", "upload_incomplete")
            digest = _combined(upload["received"], upload["chunks"])
            directory = solution["storage"].joinpath(*upload["destination"].split("/"))
            path = directory / f"{key}.json"
            receipt = {"upload": key, "destination": upload["destination"],
                       "chunks": str(upload["chunks"]), "digest": digest,
                       "scope": solution["scope"], "time": now}

            def write_receipt():
                _write_json_atomic(directory, path.name, receipt, 0o644)
            return record([addition(COMPLETED, upload=key, destination=upload["destination"],
                                    digest=digest)],
                          [messages["completed_done"].format(id=key, chunks=upload["chunks"],
                                                             digest=digest),
                           messages["retention_disclosure"]],
                          None, ("pre", write_receipt, path))
        return record([addition(ABORTED, upload=key)],
                      [messages["aborted_done"].format(id=key)])
    if operation in ("release", "dispose"):
        key = getattr(args, operation)
        upload = uploads.get(key)
        if upload is None:
            return ("error", "unknown_upload")
        if upload["status"] != "quarantined":
            return ("error", "not_quarantined")
        template = messages["release_preview" if operation == "release" else "dispose_preview"]
        action = RELEASED if operation == "release" else DISPOSED
        return record([addition(action, upload=key)], [messages["recorded"]],
                      template.format(id=key))
    if operation in ("watch_add", "watch_assign"):
        key = getattr(args, operation)
        watch = watches.get(key)
        if args.destination not in solution["destinations"]:
            return ("error", "destination_unapproved")
        if operation == "watch_add":
            if watch is not None and watch["status"] != "removed":
                return ("error", "watch_exists")
            return record([addition(WATCH_ADDED, watch=key, destination=args.destination)],
                          [messages["recorded"]])
        if watch is None or watch["status"] == "removed":
            return ("error", "unknown_watch")
        return record([addition(WATCH_ASSIGNED, watch=key, destination=args.destination)],
                      [messages["recorded"]])
    if operation in ("watch_start", "watch_pause", "watch_remove", "watch_autostart"):
        key = getattr(args, operation)
        watch = watches.get(key)
        if watch is None or watch["status"] == "removed":
            return ("error", "unknown_watch")
        if operation == "watch_start":
            if watch["status"] == "running":
                return ("noop", messages["watch_noop"])
            return record([addition(WATCH_STARTED, watch=key)], [messages["recorded"]])
        if operation == "watch_pause":
            if watch["status"] != "running":
                return ("error", "watch_not_running")
            return record([addition(WATCH_PAUSED, watch=key)], [messages["recorded"]])
        if operation == "watch_remove":
            return record([addition(WATCH_REMOVED, watch=key)], [messages["recorded"]])
        if watch["autostart"] is not None:
            return ("error", "autostart_exists")
        return record([addition(WATCH_AUTOSTART, watch=key, consent=args.consent)],
                      [messages["recorded"]])
    if operation == "import_item":
        if args.import_item in imports:
            return ("error", "duplicate_import")
        if args.target not in solution["targets"]:
            return ("error", "target_unapproved")
        if args.destination not in solution["destinations"]:
            return ("error", "destination_unapproved")
        preview = messages["import_preview"].format(item=args.import_item, target=args.target,
                                                    destination=args.destination)
        return record([addition(IMPORTED, item=args.import_item, target=args.target,
                                destination=args.destination)],
                      [messages["recorded"], messages["import_disclosure"]], preview)
    # enable_integration: the activation gate — no policy reference, no enablement.
    if solution["integration_policy"] is None:
        return ("error", "integration_disabled")
    if args.enable_integration in integrations:
        return ("error", "integration_exists")
    preview = messages["integration_preview"].format(name=args.enable_integration,
                                                     policy=solution["integration_policy"])
    return record([addition(ENABLED, integration=args.enable_integration,
                            policy=solution["integration_policy"])],
                  [messages["recorded"]], preview)


def _load(args, messages, operation):
    """Configuration, access decision and policy validation.

    Returns (solution-dict, journal, custodians) or an exit code with the
    error already printed."""
    try:
        config = Path(args.solution).resolve(strict=True)
        (name, journal, readers, mode, scope, operators, custodians, destinations, targets,
         limits, storage, integration_policy) = load_solution(
            config, "events", "mode", "scope", "operators", "custodians", "destinations",
            "targets", "limits", "storage", optional=("integration_policy",))
        actor = pwd.getpwuid(os.getuid()).pw_name
        if actor not in readers or (operation is not None
                                    and not (isinstance(operators, dict)
                                             and operators.get(actor) == _role(operation))):
            return _error(messages, "denied")
        if (mode != MODE or not _identifier(scope) or not _text(name)
                or not isinstance(operators, dict) or not isinstance(custodians, dict)
                or not isinstance(destinations, list) or not isinstance(targets, list)
                or not isinstance(storage, str)):
            raise ValueError("Invalid solution scope or operators")
        for user, role in operators.items():
            if user not in readers or role not in ROLES:
                raise ValueError("Invalid operator role")
        for user, credential in custodians.items():
            if user not in readers or not valid_verifier(credential):
                raise ValueError("Invalid custodian credential")
        if (not destinations or len(set(destinations)) != len(destinations)
                or not all(_destination(item) for item in destinations)):
            raise ValueError("Invalid destinations")
        if len(set(targets)) != len(targets) or not all(_target(item) for item in targets):
            raise ValueError("Invalid targets")
        _object(limits, "max_chunks", "max_chunk_bytes")
        if not (type(limits["max_chunks"]) is int and type(limits["max_chunk_bytes"]) is int
                and 1 <= limits["max_chunks"] <= MAX_CHUNKS_LIMIT
                and 1 <= limits["max_chunk_bytes"] <= MAX_CHUNK_BYTES_LIMIT):
            raise ValueError("Invalid limits")
        relative = Path(storage)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Storage path must stay in the solution directory")
        storage_path = solution_path((config.parent / relative).resolve(), config)
        if storage_path == journal:
            raise ValueError("Storage must be separate from the journal")
        if integration_policy is not None and not _text(integration_policy):
            raise ValueError("Invalid integration policy")
    except (*SOURCE_ERRORS, KeyError, AttributeError, TypeError):
        return _error(messages, "invalid_solution", 2)
    solution = {"name": name, "scope": scope, "actor": actor, "config": config,
                "destinations": destinations, "targets": targets, "limits": limits,
                "storage": storage_path, "integration_policy": integration_policy}
    return solution, journal, custodians


def _run(args, messages):
    operation = _operation(args)
    if operation == "multiple" or (operation is None) != (args.reason is None):
        return _error(messages, "invalid_change", 2)
    # Syntactic validation precedes the access decision, like the verification
    # register: invalid arguments answer exit 2 whoever asks.
    if operation is not None and (not _restricted(args, operation) or not _valid(operation, args)):
        return _error(messages, "invalid_change", 2)
    loaded = _load(args, messages, operation)
    if not isinstance(loaded, tuple):
        return loaded
    solution, journal, custodians = loaded
    config = solution["config"]
    # The configured chunk bound is policy, checked once the policy is known.
    if operation == "begin" and not _count(args.chunks, 1, solution["limits"]["max_chunks"]):
        return _error(messages, "invalid_change", 2)

    try:
        events = _events(config, journal, solution["scope"])
        state = _fold(events)
    except SOURCE_ERRORS:
        return _error(messages, "journal_unavailable")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if operation is None:
        print(messages["title"].format(name=solution["name"]))
        print(messages["boundary"])
        if not any(state):
            print(messages["empty"])
        _show(messages, solution, *state, now)
        return 0

    planned = _plan(messages, solution, operation, args, state, now)
    if planned[0] == "error":
        return _error(messages, planned[1])
    if planned[0] == "noop":
        print(planned[1])
        return 0
    _, additions, preview, lines, side, code = planned

    if preview is not None:
        credential = custodians.get(solution["actor"])
        if credential is None:
            return _error(messages, "denied")
        print(messages["title"].format(name=solution["name"]))
        print(messages["boundary"])
        print(preview)
        print(messages["reason"].format(reason=args.reason), flush=True)
        failure = confirm_and_authenticate(messages, credential)
        if failure is not None:
            return _error(messages, failure)

    artifact = None
    if side is not None and side[0] == "pre":
        # The artifact is written before the journal record; a conflict removes it again.
        try:
            side[1]()
        except SOURCE_ERRORS:
            return _error(messages, "receipt_failed" if additions[0]["action"] == COMPLETED
                          else "credential_failed")
        artifact = side[2]
    try:
        if not _record(config, journal, solution["scope"], additions, len(events)):
            if artifact is not None:
                artifact.unlink(missing_ok=True)
            return _error(messages, "conflict")
    except SOURCE_ERRORS:
        if artifact is not None:
            artifact.unlink(missing_ok=True)
        return _error(messages, "journal_unavailable")
    if side is not None and side[0] == "post":
        try:
            side[1]()
        except SOURCE_ERRORS:
            return _error(messages, "credential_failed")
    for line in lines:
        print(line, file=sys.stderr if code != 0 else sys.stdout)
    return code


def main():
    language = "nl" if os.environ.get("INGESTION_LANG") == "nl" else "en"
    messages = _json(Path(__file__).with_name("locales") / f"ingestion.{language}.json")

    class IngestionParser(argparse.ArgumentParser):
        def format_help(self):
            return messages["help"] + "\n"

        def error(self, message):
            self.exit(2, f"{messages['usage']}\n{messages['invalid_arguments']}\n")

    parser = IngestionParser(add_help=False, allow_abbrev=False)
    parser.add_argument("-h", "--help", action="help")
    parser.add_argument("solution")
    parser.add_argument("--pair", metavar="CLIENT")
    parser.add_argument("--revoke-pairing", metavar="CLIENT")
    parser.add_argument("--disconnect", metavar="CLIENT")
    parser.add_argument("--begin", metavar="UPLOAD")
    parser.add_argument("--send", metavar="UPLOAD")
    parser.add_argument("--complete", metavar="UPLOAD")
    parser.add_argument("--abort", metavar="UPLOAD")
    parser.add_argument("--release", metavar="UPLOAD")
    parser.add_argument("--dispose", metavar="UPLOAD")
    parser.add_argument("--watch-add", metavar="FOLDER")
    parser.add_argument("--watch-assign", metavar="FOLDER")
    parser.add_argument("--watch-start", metavar="FOLDER")
    parser.add_argument("--watch-pause", metavar="FOLDER")
    parser.add_argument("--watch-remove", metavar="FOLDER")
    parser.add_argument("--watch-autostart", metavar="FOLDER")
    parser.add_argument("--import", dest="import_item", metavar="ITEM")
    parser.add_argument("--enable-integration", metavar="NAME")
    parser.add_argument("--client", metavar="CLIENT")
    parser.add_argument("--destination", metavar="DEST")
    parser.add_argument("--chunks", metavar="N")
    parser.add_argument("--chunk", metavar="N")
    parser.add_argument("--file", metavar="PATH")
    parser.add_argument("--digest", metavar="HEX")
    parser.add_argument("--expires", metavar="TIMESTAMP")
    parser.add_argument("--consent", metavar="TEXT")
    parser.add_argument("--target", metavar="TARGET")
    parser.add_argument("--reason")
    return _run(parser.parse_args(), messages)


if __name__ == "__main__":
    sys.exit(main())
